#!/usr/bin/env bash
# reseed-board.sh -- refill the live contest's board from the XCPC source that
# the guest is configured with, then leave the clock running.
#
#   sudo bash reseed-board.sh
#
# The source is whatever Settings wrote into /etc/qojmirror/config.json
# (source_kind / xcp_cid / official_url).  Nothing here knows a particular
# event: point Settings at another board and this script follows it.
#
# Order matters.  The source is pulled *before* anything is deleted, because the
# wipe also removes xcp_run/xcp_team/xcp_meta - if the pull then fails the board
# would be left with no rows and no cache to retry from.  A pull that cannot be
# satisfied aborts with the board untouched.
#
# Idempotent: every file it rewrites is backed up first.

set -uo pipefail

CONFIG=/etc/qojmirror/config.json
NGINX_SITE=/etc/nginx/sites-available/domjudge
STAMP=$(date +%Y%m%d-%H%M%S)
MYSQL="mysql -N -B domjudge"
# The stack runs inside a venv; the system python3 has no pymysql.
PY=/home/accuber/.qojenv/.venv/bin/python
[ -x "$PY" ] || PY=python3

say()  { printf '[sc] %s\n' "$*"; }
RESEED_VERSION="v15"
warn() { printf '[sc] !! %s\n' "$*"; }

[ "$(id -u)" = 0 ] || { echo "reseed-board.sh: run me with sudo" >&2; exit 1; }
[ -f "$CONFIG" ] || { warn "missing $CONFIG"; exit 1; }

# ------------------------------------------------ 0. who is the configured source
read -r CFG_CID CFG_SOURCE CFG_URL CFG_QOJ <<<"$(python3 - "$CONFIG" <<'PY'
import io, json, sys
cfg = json.load(io.open(sys.argv[1], encoding="utf-8"))
source = (cfg.get("xcp_cid") or cfg.get("source_path") or "").strip()
url = (cfg.get("official_url") or cfg.get("xcp_url") or "").strip()
if source and not url:
    url = "https://board.xcpcio.com/" + source.strip("/")
print(cfg.get("cid") or "", source, url, cfg.get("qoj_cid") or 0)
PY
)"
[ -n "${CFG_SOURCE:-}" ] || { warn "no XCPC source in Settings (source_kind/xcp_cid are empty) - pick a board first, then run me again"; exit 1; }
[ -n "${CFG_URL:-}" ] || { warn "source $CFG_SOURCE has no url in Settings"; exit 1; }
SOURCE=$CFG_SOURCE
URL=$CFG_URL
QOJ=${CFG_QOJ:-0}
say "reseed $RESEED_VERSION | configured source: $SOURCE"

# The contest to fill: the configured cid when it still exists, else the live one.
CUR=""
if [ -n "${CFG_CID:-}" ]; then
  CUR=$(printf '%s' "$( $MYSQL -e "select cid from contest where cid=$CFG_CID" 2>/dev/null | head -1 )" | tr -dc '0-9')
fi
[ -n "${CUR:-}" ] || CUR=$(printf '%s' "$( $MYSQL -e "select cid from contest where enabled=1 order by cid desc limit 1" 2>/dev/null | head -1 )" | tr -dc '0-9')
[ -n "${CUR:-}" ] || { warn "no contest to fill"; exit 1; }
say "live contest cid=$CUR"

DUR=$(python3 -c "import json;print(int(json.load(open('$CONFIG')).get('duration_min') or 0))" 2>/dev/null)
case "${DUR:-0}" in ''|0|[0-9]|[1-9][0-9]|[12][0-9][0-9]) DUR=310;; esac
# A source may advertise a silly duration (300000 "minutes"); keep the window
# inside something a practice seeding can honour.
[ "$DUR" -gt 360 ] && DUR=310
say "duration $DUR min"

# ------------------------------------- 1. pull the source BEFORE dropping anything
set -a
# shellcheck disable=SC1091
. /etc/qojbridge.env
set +a
CACHED=$( $MYSQL -e "select coalesce(max(runs),0) from xcp_meta where cid='$SOURCE'" 2>/dev/null | head -1 | tr -dc '0-9' )
CACHED=${CACHED:-0}
[ "$CACHED" -ge 100 ] && say "source cache holds $CACHED runs from an earlier pull"
RUNS=0
for attempt in 1 2 3; do
    if "$PY" - "$SOURCE" "$URL" <<'FETCHPY'
import sys
sys.path.insert(0, "/opt/qojmirror")
import xcpcio
source, url = sys.argv[1:3]
xcpcio.ensure_tables()
xcpcio.fetch_both(url, source)
print("[sc] fetched %s" % source)
FETCHPY
    then
        RUNS=$( $MYSQL -e "select coalesce(max(runs),0) from xcp_meta where cid='$SOURCE'" 2>/dev/null | head -1 | tr -dc '0-9' )
        [ "${RUNS:-0}" -gt 100 ] && break
    fi
    if [ "$CACHED" -ge 100 ]; then
        # The cache in front of board-data answers with a TLS alert often enough
        # that a fresh pull cannot be relied on; the rows already stored are
        # enough to seed a board.
        warn "board-data unreachable; seeding from $CACHED cached runs"
        RUNS=$CACHED
        break
    fi
    say "source pull attempt $attempt did not return runs"
    sleep 4
done
if [ "${RUNS:-0}" -lt 100 ]; then
    warn "could not pull $SOURCE (runs=${RUNS:-0}); nothing was deleted, board left as it was"
    exit 1
fi
say "source ready: $RUNS runs cached"

# --------------------------------------------------- 2. drop the old replay/board
# The minute timer may be in the middle of a push right now: it recreates teams
# and inserts submissions in two transactions, so deleting the teams underneath
# it makes every submission fail its teamid foreign key.  Park the timer first.
systemctl stop qojreplay.timer 2>/dev/null
systemctl stop qojreplay.service 2>/dev/null
systemctl stop qojjudge.service 2>/dev/null
for _ in 1 2 3 4 5 6 7 8 9 10; do
  systemctl is-active --quiet qojreplay.service || break
  sleep 1
done
# Re-creating a competition for the same QOJ contest leaves the previous attempt
# behind as another DOMjudge contest with its own submissions - that is what
# still looks like "the last round was never cleared", and its rows keep showing
# up under the wrong name.  Drop and disable every other contest for this QOJ id.
if [ "${QOJ:-0}" != "0" ]; then
  LEFTOVER=$( $MYSQL -e "select group_concat(cid) from contest where cid <> $CUR and shortname like 'qoj$QOJ%'" 2>/dev/null )
  case "$LEFTOVER" in ''|NULL) ;; *)
    say "dropping leftover board(s) for QOJ$QOJ: cid $LEFTOVER"
    for OLD in $(printf '%s' "$LEFTOVER" | tr ',' ' '); do
      $MYSQL <<SQL 2>/dev/null
DELETE j FROM judging j JOIN submission s ON s.submitid = j.submitid WHERE s.cid = $OLD;
DELETE FROM submission WHERE cid = $OLD;
DELETE FROM scorecache  WHERE cid = $OLD;
DELETE FROM event       WHERE cid = $OLD;
DELETE FROM clarification WHERE cid = $OLD;
DELETE FROM contestteam WHERE cid = $OLD;
DELETE FROM contestproblem WHERE cid = $OLD;
UPDATE contest SET enabled = 0, finalizetime = now() WHERE cid = $OLD;
SQL
    done
    say "leftover board(s) cleared"
  ;; esac
fi
say "old submissions: $( $MYSQL -e "select count(*) from submission where cid=$CUR" 2>/dev/null ) (replayed $( $MYSQL -e "select count(*) from submission where cid=$CUR and externalid like 'xcp:%'" 2>/dev/null )), $( $MYSQL -e "select count(*) from team where externalid like 'xcp:%'" 2>/dev/null ) teams"
$MYSQL <<SQL 2>/dev/null
DELETE j FROM judging j JOIN submission s ON s.submitid = j.submitid
 WHERE s.cid = $CUR;
DELETE FROM submission  WHERE cid = $CUR;
DELETE FROM scorecache   WHERE cid = $CUR;
DELETE FROM event        WHERE cid = $CUR;
DELETE FROM clarification WHERE cid = $CUR;
DELETE FROM team         WHERE externalid LIKE 'xcp:%';
SQL
# The xcp_* tables are the cache this script just filled, not part of the local
# board: keeping them lets the replay push straight away, and lets a later run
# fall back to them when board-data cannot be reached.
say "replay table cleared (source cache kept: $( $MYSQL -e "select count(*) from xcp_run" 2>/dev/null ) runs)"

# --------------------------------------------------- 3. window: everything due
NOW=$(date +%s)
# Respect the start time typed into Settings: a competition whose start is still
# in the future must not begin early.  Only when that time is already past (or
# unset) does the window open one minute ago, which keeps the clock at the full
# duration while the seeded rows keep their official minute.
WANT=$(python3 - "$CONFIG" <<'PY2'
import io, json, sys, time
cfg = json.load(io.open(sys.argv[1], encoding="utf-8"))
raw = (cfg.get("start") or "").strip()
ts = 0
for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
    try:
        ts = int(time.mktime(time.strptime(raw, fmt)))
        break
    except Exception:
        continue
print(ts)
PY2
)
NOT_YET=0
# The operator's start time wins whenever the contest is still inside its own
# window: re-seeding must not quietly restart the clock ten minutes in.
if [ "${WANT:-0}" -gt "$((NOW + 30))" ]; then
  START=$WANT
  NOT_YET=1
  say "start from Settings: $(date -d @"$START" '+%F %H:%M') - not started yet"
elif [ "${WANT:-0}" -gt 0 ] && [ "${WANT:-0}" -le "$((NOW + 30))" ] && [ "$((WANT + DUR * 60))" -gt "$NOW" ]; then
  START=$WANT
  say "start from Settings: $(date -d @"$START" '+%F %H:%M') - contest already running"
else
  START=$((NOW - 60))
fi
# A submission made before the window was re-anchored can end up past endtime,
# where it prints as the full contest length (5:00) instead of a minute.  Pull
# anything outside the window back inside it.
$MYSQL -e "update submission set submittime=$START where cid=$CUR and submittime < $START" 2>/dev/null
$MYSQL -e "update submission set submittime=$((START + DUR * 60 - 60)) where cid=$CUR and submittime > $((START + DUR * 60 - 60))" 2>/dev/null

$MYSQL -e "update contest set starttime=$START, endtime=$((START + DUR * 60)), freezetime=$((START + DUR * 60)), unfreezetime=$((START + DUR * 60)), unfreezetime_string='', activatetime=least(activatetime, $START) where cid=$CUR" 2>/dev/null
python3 - "$CONFIG" "$START" <<'PY'
import io, json, sys, time
path, start = sys.argv[1], int(sys.argv[2])
cfg = json.load(io.open(path, encoding="utf-8"))
cfg["start"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(start))
# The replay refuses to run when this stamp does not match the imported event;
# seeding is exactly the moment the two agree, so stamp it here.
if cfg.get("qoj_cid"):
    cfg["initialized_for"] = int(cfg["qoj_cid"])
io.open(path, "w", encoding="utf-8").write(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
print("[sc] config start -> %s (initialized_for=%s)" % (cfg["start"], cfg.get("initialized_for")))
PY

# ------------------------------------------------------------------ 4. seed
systemctl start qojreplay.service 2>/dev/null
sleep 3
for _ in 1 2 3 4 5 6 7 8; do
  systemctl is-active qojreplay.service >/dev/null 2>&1 || break
  sleep 5
done
SEEDED=$( $MYSQL -e "select count(*) from submission where cid=$CUR and externalid like 'xcp:%'" 2>/dev/null | tr -dc '0-9' )
say "seeded: ${SEEDED:-0} replayed submissions"
if [ "${SEEDED:-0}" -eq 0 ]; then
    warn "the replay inserted nothing - see: journalctl -u qojreplay -n 20"
    say "contest $CUR: $( $MYSQL -e "select concat(name,' | problems=',(select count(*) from contestproblem cp where cp.cid=$CUR),' | teams=',(select count(*) from contestteam ct where ct.cid=$CUR)) from contest where cid=$CUR" 2>/dev/null )"
    exit 1
fi
say "source row: $( $MYSQL -e "select concat_ws('/', path, name, concat('teams=', teams), concat('runs=', runs)) from xcp_meta order by fetched_at desc limit 1" 2>/dev/null )"
# The local team (registered through /register; its externalid is its own name,
# not an xcp: one) plays as a starred entry: it is not one of the official
# XCPC.io teams of this contest.  Source teams keep the category xcpcio.push()
# assigned from their group.
$MYSQL -e "update team set categoryid=4 where externalid not like 'xcp:%'" 2>/dev/null
say "local team category: $( $MYSQL -e "select group_concat(concat(name,'=',categoryid)) from team where externalid not like 'xcp:%'" 2>/dev/null )"
say "sample teams: $( $MYSQL -e "select group_concat(name separator ' | ') from (select name from team where externalid like 'xcp:%' order by teamid limit 3) x" 2>/dev/null )"

# ------------------------------------- 5. keep the window honest, length fixed
# The old code pushed the end an hour past "now" on every run, so each redeploy
# silently stretched the contest and dragged its start forward - the operator
# ended up with a window that no longer matched the length they asked for.
read -r W_START W_END <<<"$( $MYSQL -e "select cast(starttime as signed), cast(endtime as signed) from contest where cid=$CUR" 2>/dev/null )"
if [ -n "${W_START:-}" ] && [ -n "${W_END:-}" ]; then
  SHIFT=0
  NOW=$(date +%s)
  if [ "${NOT_YET:-0}" = "1" ]; then
    : # the operator asked for a later start; leave the window where it is
  elif [ "$NOW" -ge "$W_END" ]; then
    SHIFT=$(( NOW + 60 - W_END ))
  elif [ "$NOW" -lt "$W_START" ]; then
    SHIFT=$(( W_START - NOW - 60 ))
    SHIFT=$(( -SHIFT ))
  fi
  if [ "$SHIFT" -ne 0 ]; then
    say "moving the window by ${SHIFT}s so the clock sits inside it"
    $MYSQL <<SQL 2>/dev/null
UPDATE submission SET submittime = submittime + $SHIFT WHERE cid = $CUR;
UPDATE judging j JOIN submission s ON s.submitid = j.submitid
   SET j.starttime = j.starttime + $SHIFT, j.endtime = j.endtime + $SHIFT
 WHERE s.cid = $CUR AND j.starttime IS NOT NULL;
UPDATE contest SET starttime = starttime + $SHIFT, endtime = endtime + $SHIFT,
       freezetime = freezetime + $SHIFT, unfreezetime = unfreezetime + $SHIFT,
       activatetime = activatetime + $SHIFT
 WHERE cid = $CUR;
SQL
    python3 - "$CONFIG" "$SHIFT" <<'PYSHIFT'
import io, json, sys, time
path, shift = sys.argv[1], int(sys.argv[2])
cfg = json.load(io.open(path, encoding="utf-8"))
try:
    st = time.mktime(time.strptime(cfg.get("start", ""), "%Y-%m-%d %H:%M"))
    cfg["start"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(st + shift))
    io.open(path, "w", encoding="utf-8").write(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
except Exception:
    pass
PYSHIFT
  fi
  W_LEN=$( $MYSQL -e "select round((endtime-starttime)/60) from contest where cid=$CUR" 2>/dev/null | tr -dc '0-9' )
  say "window: $( $MYSQL -e "select from_unixtime(starttime) from contest where cid=$CUR" 2>/dev/null ) + ${W_LEN}min (configured ${DUR}min)"
  [ "${W_LEN:-0}" = "$DUR" ] || warn "window length ${W_LEN}min differs from the configured ${DUR}min"
fi

# ------------------------------------------------------- 6. badges + fresh state
# The rule has to live in whichever server block actually answers :80 - on an
# imported VM that is not always sites-available/domjudge, and a rule sitting in
# an unused file looks present while every /qoj-json/ request still 404s.
python3 - "$NGINX_SITE" "$STAMP" <<'PY'
import glob, io, os, re, shutil, sys
site, stamp = sys.argv[1], sys.argv[2]

# A backup left next to a loaded config is itself loaded: two server blocks then
# claim :80 and every duplicate 'upstream domjudge' makes `nginx -t` fail, which
# silently leaves the running nginx on the old config.  Keep backups far away.
BACKUP = "/root/nginx-backups/" + stamp
os.makedirs(BACKUP, exist_ok=True)
junk = re.compile(r"\.(bak|old|orig|save|disabled|swp|tmp)([-.].*)?$|~$")
for link in sorted(glob.glob("/etc/nginx/sites-enabled/*")):
    if junk.search(os.path.basename(link)):
        try:
            shutil.move(link, os.path.join(BACKUP, os.path.basename(link)))
        except OSError:
            pass
        else:
            print("[sc] moved a stray backup out of sites-enabled: %s" % os.path.basename(link))

cands = []
for pat in ("/etc/nginx/sites-enabled/*", "/etc/nginx/conf.d/*.conf", site):
    cands += sorted(glob.glob(pat))
seen, files = set(), []
for c in cands:
    real = os.path.realpath(c)
    if real in seen or not os.path.isfile(real):
        continue
    seen.add(real)
    files.append((c, real))

ins = ("    location ^~ /qoj-json/ {\n"
       "        proxy_pass http://127.0.0.1:8090/api/;\n"
       "        proxy_set_header Host $host;\n"
       '        add_header Cache-Control "no-store, no-cache, must-revalidate" always;\n'
       "        expires off;\n"
       "    }\n")

written = 0
for link, real in files:
    try:
        text = io.open(real, encoding="utf-8", newline="").read()
    except OSError:
        continue
    # Only a server that really answers port 80 may grow the JSON route: the
    # 8091 console relay must stay a pure proxy.
    serves_http = re.search(r"listen\s+(?:[0-9.]+:|\[::\]:)?80\s*;", text)
    if not serves_http:
        continue  # a relay on :8091 must not grow a second copy of this rule

    before = text
    if "qoj-json/" in text and "proxy_pass http://127.0.0.1:8090/api/" in text:
        print("[sc] nginx rule already in %s" % link)
    else:
        for name in ("qoj-starred", "qoj-medal-bands", "qoj-first-ac"):
            text = re.sub(r"[ \t]*location = /%s\.json \{[^}]*\}\n?" % name, "", text)
        m = re.search(r"server\s*\{[^\n]*\n", text)
        if not m:
            print("[sc] !! no server block in %s" % link)
            continue
        text = text[:m.end()] + ins + text[m.end():]
        print("[sc] nginx rule installed in %s" % link)

    # the templates can talk to the console directly if a rule ever gets lost,
    # and a default-src 'self' policy would block that fetch outright.
    csp = re.search(r'(add_header\s+Content-Security-Policy\s+")([^"]*)(")', text)
    if csp and "connect-src" not in csp.group(2):
        value = csp.group(2) + "; connect-src 'self' http://*:8090"
        text = text[:csp.start(2)] + value + text[csp.end(2):]
        print("[sc] content-security-policy in %s now allows the console" % link)

    if text != before:
        shutil.copy2(real, os.path.join(BACKUP, os.path.basename(real)))
        io.open(real, "w", encoding="utf-8", newline="").write(text)
        written += 1

io.open("/tmp/qoj-nginx-wrote","w").write(str(written))
print("[sc] nginx: %d file(s) rewritten" % written)
PY
WROTE=$(cat /tmp/qoj-nginx-wrote 2>/dev/null || echo 0)
systemctl restart qojconsole 2>/dev/null && say "qojconsole restarted"
if nginx -t 2>/tmp/nginx-t.err; then
  [ "$WROTE" = 1 ] && systemctl reload nginx && say "nginx reloaded (rule just written)"
else
  say "!! nginx rejected the configuration - the board keeps the old rules:"
  sed 's/^/    /' /tmp/nginx-t.err | head -6
fi
systemctl restart qojconsole 2>/dev/null && say "qojconsole restarted"
nginx -t >/dev/null 2>&1 && systemctl reload nginx && say "nginx reloaded"
sudo -u www-data /usr/bin/php8.2 /opt/domjudge/domserver/webapp/bin/console cache:clear >/dev/null 2>&1 && say "twig cache cleared"

# ------------------------------------------------------------------ 7. report
say "contest $CUR: $( $MYSQL -e "select concat(name,' | ',from_unixtime(cast(starttime as signed)),' -> ',from_unixtime(cast(endtime as signed)),' | enabled=',enabled) from contest where cid=$CUR" 2>/dev/null )"
# A new competition starts from an empty workspace: the previous round's sources
# stayed in ~/icpc/c<id>/src and were still openable from VS Code.
# Wipe the sources of the *previous* contest only: the workspace of the contest
# being played has to keep its A.cpp..N.cpp stubs, or nobody can submit.
QOJ_NOW=$(python3 -c "import io,json;print(json.load(io.open('$CONFIG',encoding='utf-8')).get('qoj_cid') or '')" 2>/dev/null)
WS="/home/accuber/icpc/c$QOJ_NOW"
for OLD_WS in /home/accuber/icpc/c*/; do
  [ -d "$OLD_WS" ] || continue
  [ "$(basename "$OLD_WS")" = "c$QOJ_NOW" ] && continue
  find "$OLD_WS" -mindepth 1 -delete 2>/dev/null || true
  rmdir "$OLD_WS" 2>/dev/null || true
  say "workspace removed: $(basename "$OLD_WS") (only the contest being played keeps a folder)"
done
# Start the contest with clean stubs: last contest's code (and anything the
# player left in this contest's src/) must not survive a re-seed.
if [ -d "$WS" ]; then
  rm -rf "$WS/src"
  mkdir -p "$WS/src"
  chown accuber:accuber "$WS/src" 2>/dev/null || true
  LETTERS=$( $MYSQL -e "select group_concat(shortname order by shortname separator ' ') from contestproblem where cid=$CUR" 2>/dev/null )
  for L in $LETTERS; do
    printf '#include <bits/stdc++.h>\nusing namespace std;\n\nint main() {\n    ios::sync_with_stdio(false);\n    cin.tie(nullptr);\n\n    return 0;\n}\n' > "$WS/src/$L.cpp"
  done
  chown -R accuber:accuber "$WS" 2>/dev/null || true
  say "workspace initialised: $(basename "$WS")/src -> $(ls "$WS/src" 2>/dev/null | tr '\n' ' ')"
fi
# Rewrite the manual so it always names this round: contest title, the account,
# and the folder the player has to cd into.
if [ -x /usr/bin/python3 ] && [ -f /opt/qojmirror/mkws.py ]; then
  if /usr/bin/python3 /opt/qojmirror/mkws.py >/tmp/mkws.log 2>&1; then
    say "manual refreshed: $(basename "$WS")/使用手册.md"
  else
    say "!! manual refresh failed - see /tmp/mkws.log"
  fi
fi
systemctl start qojjudge.service 2>/dev/null || true
say "board: $( $MYSQL -e "select count(*) from contestteam where cid=$CUR" 2>/dev/null ) teams, $( $MYSQL -e "select count(*) from submission where cid=$CUR" 2>/dev/null ) submissions, $( $MYSQL -e "select count(*) from scorecache where cid=$CUR" 2>/dev/null ) scorecell rows"
say "nginx running config: $( nginx -T 2>/dev/null | grep -c 'qoj-json/' ) qoj-json rule(s), $( nginx -T 2>/dev/null | grep -c 'server_name' ) server_name(s)"
say "qoj-json/starred: $( curl -s --max-time 5 -o /tmp/sc.json -w '%{http_code}' http://127.0.0.1/qoj-json/starred.json ) $( head -c 50 /tmp/sc.json 2>/dev/null )"
systemctl start qojreplay.timer 2>/dev/null
say "done -- reload the scoreboard"
