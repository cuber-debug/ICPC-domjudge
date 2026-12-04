#!/usr/bin/env bash
# fix-stack2.sh -- finish the job on a guest that already ran fix-stack.sh.
#
#   sudo bash fix-stack2.sh
#
# Three things still wrong after the first pass:
#   * the board only holds the runs that were "due" since the configured start,
#     so a fresh contest shows a handful of submissions instead of the ranking;
#   * /qoj-starred.json answers with DOMjudge HTML because the nginx location
#     ended up somewhere that never matches;
#   * the navbar countdown partial was not recognised (it is patched only when
#     its shape is known).
#
# Idempotent; every file it rewrites is backed up first.

set -uo pipefail

WEBAPP=/opt/domjudge/domserver/webapp
CONFIG=/etc/qojmirror/config.json
NGINX_SITE=/etc/nginx/sites-available/domjudge
STAMP=$(date +%Y%m%d-%H%M%S)
MYSQL="mysql -N -B domjudge"

say()  { printf '[fix2] %s\n' "$*"; }
warn() { printf '[fix2] !! %s\n' "$*"; }

[ "$(id -u)" = 0 ] || { echo "fix-stack2.sh: run me with sudo" >&2; exit 1; }

CUR=$(printf '%s' "$($MYSQL -e "select cid from contest where enabled=1 order by cid desc limit 1" 2>/dev/null | head -1)" | tr -dc '0-9')
[ -n "${CUR:-}" ] || { warn "no enabled contest"; exit 1; }
say "live contest cid=$CUR"

# ---------------------------------------------------------------- 1. whole board
DUR=$(python3 -c "
import json,sys
cfg=json.load(open('$CONFIG'))
print(int(cfg.get('duration_min') or 0))
" 2>/dev/null)
if [ -z "${DUR:-}" ] || [ "$DUR" -lt 30 ]; then
  DUR=$($MYSQL -e "select round((max(endtime)-min(starttime))/60) from contest where cid=$CUR" 2>/dev/null | head -1)
fi
DUR=$(printf '%s' "${DUR:-300}" | tr -dc '0-9'); [ "${DUR:-0}" -ge 30 ] 2>/dev/null || DUR=310
NOW=$(date +%s)
END=$($MYSQL -e "select cast(max(endtime) as signed) from contest where cid=$CUR" 2>/dev/null | head -1 | tr -dc '0-9')
END=${END:-0}

if [ "$END" -lt "$NOW" ]; then
START=$((NOW - DUR * 60 - 120))

say "window: $DUR min, back-dated to $(date -d "@$START" '+%F %T')"
$MYSQL -e "update contest set starttime=$START, endtime=$((START + DUR * 60)), freezetime=$((START + DUR * 60)) where cid=$CUR" 2>/dev/null

python3 - "$CONFIG" "$START" "$STAMP" <<'PY'
import io, json, shutil, sys, time
cfg_path, start, stamp = sys.argv[1], int(sys.argv[2]), sys.argv[3]
cfg = json.load(io.open(cfg_path, encoding="utf-8"))
stamp_txt = time.strftime("%Y-%m-%d %H:%M", time.localtime(start))
if cfg.get("start") != stamp_txt:
    shutil.copy2(cfg_path, "%s.bak-fixstack2-%s" % (cfg_path, stamp))
    cfg["start"] = stamp_txt
    cfg["replay_all"] = True
    io.open(cfg_path, "w", encoding="utf-8").write(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
    print("[fix2] config start -> %s (replay_all=true)" % stamp_txt)
else:
    print("[fix2] config start already %s" % stamp_txt)
PY

systemctl start qojreplay.service 2>/dev/null
sleep 2
systemctl is-active qojreplay.service >/dev/null 2>&1 && say "replay still running, waiting…" && sleep 25
say "seeded: $( $MYSQL -e "select count(*) from submission where cid=$CUR" 2>/dev/null ) submissions | $( $MYSQL -e "select count(*) from contestteam where cid=$CUR" 2>/dev/null ) teams"

# The whole ranking is only "due" once the start is in the past; that leaves the
# clock at zero.  Slide everything an hour forward so the board is complete and
# the countdown is still running (nothing is re-seeded twice: a window that
# already ends in the future is left alone).
END=$($MYSQL -e "select cast(max(endtime) as signed) from contest where cid=$CUR" 2>/dev/null | head -1 | tr -dc '0-9')
if [ -n "${END:-}" ] && [ "$END" -lt "$NOW" ]; then
  SHIFT=$(( (NOW + 3600) - END ))
  say "sliding the finished window forward by ${SHIFT}s so the clock runs"
  $MYSQL <<SQL 2>/dev/null
UPDATE submission  SET submittime = submittime + $SHIFT WHERE cid = $CUR;
UPDATE judging j JOIN submission s ON s.submitid = j.submitid
   SET j.starttime = j.starttime + $SHIFT, j.endtime = j.endtime + $SHIFT
 WHERE s.cid = $CUR AND j.starttime IS NOT NULL;
UPDATE contest SET starttime = starttime + $SHIFT, endtime = endtime + $SHIFT,
       freezetime = freezetime + $SHIFT, activatetime = activatetime + $SHIFT
 WHERE cid = $CUR;
SQL
  python3 - "$CONFIG" "$SHIFT" <<'PY'
import io, json, sys, time
cfg_path, shift = sys.argv[1], int(sys.argv[2])
cfg = json.load(io.open(cfg_path, encoding="utf-8"))
start = time.mktime(time.strptime(cfg["start"], "%Y-%m-%d %H:%M")) + shift
cfg["start"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(start))
io.open(cfg_path, "w", encoding="utf-8").write(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
print("[fix2] config start -> %s" % cfg["start"])
PY
else
  say "window already ends in the future, not sliding"
fi
else
  say "window already ends $(date -d "@$END" '+%F %T'), keeping the seeded board"
fi

# ------------------------------------------------------------- 2. starred route
python3 - "$NGINX_SITE" "$STAMP" <<'PY'
import io, os, re, shutil, sys
site, stamp = sys.argv[1], sys.argv[2]
if not os.path.exists(site):
    print("[fix2] !! missing %s" % site); raise SystemExit
text = io.open(site, encoding="utf-8", newline="").read()
block = ("    location = /qoj-starred.json {\n"
         "        proxy_pass http://127.0.0.1:8090/api/starred.json;\n"
         "    }\n")
# drop whatever earlier passes inserted, then put one copy at the top of the
# outermost server block, where it cannot be shadowed by location / .
text = re.sub(r"[ \t]*location = /qoj-starred\.json \{[^}]*\}\n?", "", text)
m = re.search(r"server\s*\{[^\n]*\n", text)
if not m:
    print("[fix2] !! no server block in %s" % site); raise SystemExit
ins = m.end()
text = text[:ins] + block + text[ins:]
shutil.copy2(site, "%s.bak-fixstack2-%s" % (site, stamp))
io.open(site, "w", encoding="utf-8", newline="").write(text)
print("[fix2] nginx: /qoj-starred.json installed at the top of the server block")
PY
if nginx -t >/dev/null 2>&1; then
  systemctl reload nginx
  CODE=$(curl -s -o /tmp/qs.json -w '%{http_code}' --max-time 5 http://127.0.0.1/qoj-starred.json || echo 000)
  say "starred: HTTP $CODE $(head -c 70 /tmp/qs.json 2>/dev/null)"
  [ "$CODE" = "200" ] || { warn "nginx -T says:"; nginx -T 2>/dev/null | grep -n "qoj-starred" -A2; }
else
  warn "nginx -t failed, keeping the old file"
  cp -a "$NGINX_SITE.bak-fixstack2-$STAMP" "$NGINX_SITE"
fi

# ---------------------------------------------------------------- 3. countdown
PART="$WEBAPP/templates/partials/menu_countdown.html.twig"
if [ -f "$PART" ] && ! grep -q "qoj-countdown-int" "$PART"; then
  say "countdown partial still server-formatted; first 12 lines:"
  head -12 "$PART" | sed 's/^/[fix2]   /'
fi

# ------------------------------------------------------------------- 4. result
say "contest $CUR: $( $MYSQL -e "select concat(from_unixtime(starttime),' -> ',from_unixtime(endtime),' | freeze ',from_unixtime(freezetime)) from contest where cid=$CUR" 2>/dev/null )"
say "done -- reload the scoreboard page"
