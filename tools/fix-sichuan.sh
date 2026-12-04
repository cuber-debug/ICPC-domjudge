#!/usr/bin/env bash
# fix-sichuan.sh -- point an existing guest at the 2025 Sichuan provincial
# contest and refill the board from that source.
#
#   sudo bash fix-sichuan.sh
#
# The guest already had the right *contest* (title, 12 problems) but the board
# data in xcp_* was still the earlier Shanghai event, which is why the ranking
# looked wrong, had no medals and carried leftover submissions.  This script
# rewrites the source, throws away the old replay, seeds Sichuan and leaves the
# clock running.
#
# Idempotent: running it again re-seeds the same source and reports the same
# numbers.  Every file it rewrites is backed up first.

set -uo pipefail

CONFIG=/etc/qojmirror/config.json
NGINX_SITE=/etc/nginx/sites-available/domjudge
SOURCE=provincial-contest/2025/sichuan
URL=https://board.xcpcio.com/$SOURCE
STAMP=$(date +%Y%m%d-%H%M%S)
MYSQL="mysql -N -B domjudge"
# The stack runs inside a venv; the system python3 has no pymysql.
PY=/home/accuber/.qojenv/.venv/bin/python
[ -x "$PY" ] || PY=python3

say()  { printf '[sc] %s\n' "$*"; }
warn() { printf '[sc] !! %s\n' "$*"; }

[ "$(id -u)" = 0 ] || { echo "fix-sichuan.sh: run me with sudo" >&2; exit 1; }

CUR=$(printf '%s' "$($MYSQL -e "select cid from contest where enabled=1 order by cid desc limit 1" 2>/dev/null | head -1)" | tr -dc '0-9')
[ -n "${CUR:-}" ] || { warn "no enabled contest"; exit 1; }
say "live contest cid=$CUR"

DUR=$(python3 -c "import json;print(int(json.load(open('$CONFIG')).get('duration_min') or 0))" 2>/dev/null)
case "${DUR:-0}" in ''|0|[0-9]|[1-9][0-9]|[12][0-9][0-9]) DUR=310;; esac
say "duration $DUR min"

# ----------------------------------------------------------------- 1. new source
python3 - "$CONFIG" "$SOURCE" "$URL" "$STAMP" <<'PY'
import io, json, shutil, sys, time
path, source, url, stamp = sys.argv[1:5]
cfg = json.load(io.open(path, encoding="utf-8"))
if cfg.get("xcp_cid") == source and cfg.get("replay_all") and not cfg.get("source_disabled_reason"):
    print("[sc] config already points at %s" % source)
    raise SystemExit
shutil.copy2(path, "%s.bak-sichuan-%s" % (path, stamp))
cfg["source_kind"] = "xcpcio"
cfg["xcp_cid"] = source
cfg["xcp_url"] = url
cfg["source_path"] = source
cfg["official_url"] = url
cfg["replay_all"] = True
cfg["qoj_cid"] = 2152
cfg["alias"] = "QOJ2152"
cfg["initialized_for"] = 2152
cfg.pop("source_disabled_reason", None)
io.open(path, "w", encoding="utf-8").write(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
print("[sc] config -> %s (qoj 2152, replay_all)" % source)
PY

# ------------------------------------- 1b. pull the source BEFORE dropping anything
# The wipe below removes xcp_run/xcp_team/xcp_meta as well, so a fetch that only
# happens later leaves an empty board whenever board-data is unreachable: the
# replay would then have neither a source nor a cache to fall back on.  Fetch
# first, keep the rows, and abort without touching the board if the source
# cannot be reached.
set -a
# shellcheck disable=SC1091
. /etc/qojbridge.env
set +a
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
        RUNS=$( $MYSQL -e "select coalesce(max(runs),0) from xcp_meta" 2>/dev/null | head -1 | tr -dc '0-9' )
        [ "${RUNS:-0}" -gt 100 ] && break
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
# Every submission of this contest goes, not only the replayed ones: a team that
# already solved something here keeps its own rows otherwise, and "same contest,
# new source" then shows a board stitched from two events.
say "old submissions: $( $MYSQL -e "select count(*) from submission where cid=$CUR" 2>/dev/null ) (replayed $( $MYSQL -e "select count(*) from submission where cid=$CUR and externalid like 'xcp:%'" 2>/dev/null )), $( $MYSQL -e "select count(*) from team where externalid like 'xcp:%'" 2>/dev/null ) teams"
$MYSQL <<SQL 2>/dev/null
DELETE j FROM judging j JOIN submission s ON s.submitid = j.submitid
 WHERE s.cid = $CUR;
DELETE FROM submission  WHERE cid = $CUR;
DELETE FROM scorecache   WHERE cid = $CUR;
DELETE FROM event        WHERE cid = $CUR;
DELETE FROM clarification WHERE cid = $CUR;
DELETE FROM team         WHERE externalid LIKE 'xcp:%';
DELETE FROM xcp_run;
DELETE FROM xcp_team;
DELETE FROM xcp_meta;
SQL
say "replay table cleared"

# --------------------------------------------------- 3. window: everything due
NOW=$(date +%s)
START=$((NOW - DUR * 60 - 120))
$MYSQL -e "update contest set starttime=$START, endtime=$((START + DUR * 60)), freezetime=$((START + DUR * 60)), activatetime=least(activatetime, $START) where cid=$CUR" 2>/dev/null
python3 - "$CONFIG" "$START" <<'PY'
import io, json, sys, time
path, start = sys.argv[1], int(sys.argv[2])
cfg = json.load(io.open(path, encoding="utf-8"))
cfg["start"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(start))
io.open(path, "w", encoding="utf-8").write(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
print("[sc] config start -> %s" % cfg["start"])
PY

# ------------------------------------------------------------------ 4. seed
systemctl start qojreplay.service 2>/dev/null
sleep 3
for _ in 1 2 3 4 5 6 7 8; do
  systemctl is-active qojreplay.service >/dev/null 2>&1 || break
  sleep 5
done
say "seeded: $( $MYSQL -e "select count(*) from submission where cid=$CUR and externalid like 'xcp:%'" 2>/dev/null ) replayed submissions"
say "source: $( $MYSQL -e "select concat_ws('/', path, name, concat('teams=', teams), concat('runs=', runs)) from xcp_meta order by fetched_at desc limit 1" 2>/dev/null )"
# The local team (registered through /register; its externalid is its own name,
# not an xcp: one) plays as a starred entry: it is not one of the official
# XCPC.io teams of this contest.  Source teams keep the category xcpcio.push()
# assigned from their group.
$MYSQL -e "update team set categoryid=4 where externalid not like 'xcp:%'" 2>/dev/null
say "local team category: $( $MYSQL -e "select group_concat(concat(name,'=',categoryid)) from team where externalid not like 'xcp:%'" 2>/dev/null )"

say "sample teams: $( $MYSQL -e "select group_concat(name separator ' | ') from (select name from team where externalid like 'xcp:%' order by teamid limit 3) x" 2>/dev/null )"

# ------------------------------------------- 5. slide the finished window forward
END=$($MYSQL -e "select cast(max(endtime) as signed) from contest where cid=$CUR" 2>/dev/null | head -1 | tr -dc '0-9')
if [ -n "${END:-}" ] && [ "$END" -lt "$NOW" ]; then
  SHIFT=$(( (NOW + 3600) - END ))
  say "sliding the window forward by ${SHIFT}s so the clock keeps running"
  $MYSQL <<SQL 2>/dev/null
UPDATE submission SET submittime = submittime + $SHIFT WHERE cid = $CUR;
UPDATE judging j JOIN submission s ON s.submitid = j.submitid
   SET j.starttime = j.starttime + $SHIFT, j.endtime = j.endtime + $SHIFT
 WHERE s.cid = $CUR AND j.starttime IS NOT NULL;
UPDATE contest SET starttime = starttime + $SHIFT, endtime = endtime + $SHIFT,
       freezetime = freezetime + $SHIFT, activatetime = activatetime + $SHIFT
 WHERE cid = $CUR;
SQL
  python3 - "$CONFIG" "$SHIFT" <<'PY'
import io, json, sys, time
path, shift = sys.argv[1], int(sys.argv[2])
cfg = json.load(io.open(path, encoding="utf-8"))
t = time.mktime(time.strptime(cfg["start"], "%Y-%m-%d %H:%M")) + shift
cfg["start"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(t))
io.open(path, "w", encoding="utf-8").write(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
print("[sc] config start -> %s" % cfg["start"])
PY
else
  say "window already ends in the future"
fi

# ------------------------------------------------------- 6. badges + fresh state
python3 - "$NGINX_SITE" "$STAMP" <<'PY'
import io, os, re, shutil, sys
site, stamp = sys.argv[1], sys.argv[2]
if not os.path.exists(site):
    print("[sc] !! missing %s" % site); raise SystemExit
text = io.open(site, encoding="utf-8", newline="").read()
if "qoj-starred.json" in text and "proxy_pass http://127.0.0.1:8090/api/starred.json" in text:
    print("[sc] nginx starred route already present")
    raise SystemExit
text = re.sub(r"[ \t]*location = /qoj-starred\.json \{[^}]*\}\n?", "", text)
m = re.search(r"server\s*\{[^\n]*\n", text)
if not m:
    print("[sc] !! no server block"); raise SystemExit
ins = ("    location = /qoj-starred.json {\n"
       "        proxy_pass http://127.0.0.1:8090/api/starred.json;\n"
       "    }\n")
shutil.copy2(site, "%s.bak-sichuan-%s" % (site, stamp))
io.open(site, "w", encoding="utf-8", newline="").write(text[:m.end()] + ins + text[m.end():])
print("[sc] nginx starred route installed")
PY
systemctl restart qojconsole 2>/dev/null && say "qojconsole restarted"
nginx -t >/dev/null 2>&1 && systemctl reload nginx && say "nginx reloaded"
sudo -u www-data /usr/bin/php8.2 /opt/domjudge/domserver/webapp/bin/console cache:clear >/dev/null 2>&1 && say "twig cache cleared"

# ------------------------------------------------------------------ 7. report
say "contest $CUR: $( $MYSQL -e "select concat(name,' | ',from_unixtime(cast(starttime as signed)),' -> ',from_unixtime(cast(endtime as signed))) from contest where cid=$CUR" 2>/dev/null )"
say "board: $( $MYSQL -e "select count(*) from contestteam where cid=$CUR" 2>/dev/null ) teams, $( $MYSQL -e "select count(*) from submission where cid=$CUR" 2>/dev/null ) submissions"
say "starred: $( curl -s --max-time 5 -o /tmp/sc.json -w '%{http_code}' http://127.0.0.1/qoj-starred.json ) $( head -c 50 /tmp/sc.json 2>/dev/null )"
say "done -- reload the scoreboard"
