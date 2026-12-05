#!/usr/bin/env bash
# board-doctor.sh -- say why the board has (or has not) rows.
#
#   sudo bash board-doctor.sh
#
# Read-only: it answers the questions that decide whether a scoreboard can show
# an official ranking, in the order the stack resolves them -
# configured source -> cached runs -> contest window -> replay -> teams ->
# scorecache -> server-rendered cells -> badges route.

set -uo pipefail

CONFIG=/etc/qojmirror/config.json
MYSQL="mysql -N -B domjudge"
NGINX_SITE=/etc/nginx/sites-available/domjudge

say()  { printf '[doc] %s\n' "$*"; }

[ "$(id -u)" = 0 ] || { echo "board-doctor.sh: run me with sudo" >&2; exit 1; }

# 1. what the user configured
say "clock: os=$(date "+%Y-%m-%d %H:%M:%S %Z") php=$(php -r 'echo ini_get("date.timezone")," ",date("H:i:s T");' 2>/dev/null) python=$(python3 -c 'import time;print(time.tzname[0], int(-time.timezone/3600))' 2>/dev/null)"
say "config: $(python3 - "$CONFIG" <<'PY'
import io, json, sys
try:
    cfg = json.load(io.open(sys.argv[1], encoding="utf-8"))
except Exception as exc:                    # noqa: BLE001
    print("unreadable (%s)" % exc); raise SystemExit
keys = ("source_kind", "xcp_cid", "official_url", "cid", "qoj_cid", "start",
        "duration_min", "replay_all", "source_disabled_reason")
print(" ".join("%s=%r" % (k, cfg.get(k)) for k in keys if k in cfg))
PY
)"

# 2. cached source rows
say "cached: $( $MYSQL -e "select coalesce(group_concat(concat(path,' runs=',runs,' teams=',teams)),'(none)') from xcp_meta" 2>/dev/null )"
say "        xcp_run=$( $MYSQL -e 'select count(*) from xcp_run' 2>/dev/null ) xcp_team=$( $MYSQL -e 'select count(*) from xcp_team' 2>/dev/null )"

# 3. contests and their windows
NOW=$(date +%s)
say "contests:"
$MYSQL -e "select concat('        cid=',cid,' enabled=',enabled,' start=',from_unixtime(cast(starttime as signed)),' end=',from_unixtime(cast(endtime as signed)),' freeze=',from_unixtime(cast(freezetime as signed)),' ',name) from contest order by cid" 2>/dev/null
$MYSQL -e "select concat('        now=',from_unixtime($NOW),' -> contest ',cid,' is ',if($NOW between cast(starttime as signed) and cast(endtime as signed),'running','outside its window')) from contest where enabled=1 order by cid desc limit 1" 2>/dev/null

# 4. rows per contest
say "rows:"
$MYSQL -e "select concat('        cid=',cid,' teams=',(select count(*) from contestteam ct where ct.cid=c.cid),' submissions=',(select count(*) from submission s where s.cid=c.cid),' xcp=',(select count(*) from submission s where s.cid=c.cid and s.externalid like 'xcp:%'),' scorecells=',(select count(*) from scorecache sc where sc.cid=c.cid)) from contest c order by cid" 2>/dev/null

# 5. replay state
say "replay: $(systemctl is-active qojreplay.timer 2>/dev/null)/$(systemctl is-active qojreplay.service 2>/dev/null) (timer/service)"
say "gate: initialized_for=$(python3 -c "import json;print(json.load(open('$CONFIG')).get('initialized_for'))" 2>/dev/null) qoj_cid=$(python3 -c "import json;print(json.load(open('$CONFIG')).get('qoj_cid'))" 2>/dev/null) (must match, or the contest must already have problems)"
say "console: $(systemctl is-active qojconsole 2>/dev/null) api/starred=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 http://127.0.0.1:8090/api/starred.json) code=$(grep -c 'api/starred.json' /opt/qojconsole/qojconsole.py 2>/dev/null)"
say "last replay log:"
journalctl -u qojreplay -n 6 --no-pager 2>/dev/null | sed 's/^/        /'

# 6. the web side
# /team/scoreboard needs a session; /public is the anonymous view of the same board.
# /public redirects to /login when the guest keeps the public board closed, so
# it is a reachability probe only - the row counts above are the real answer.
say "web: login=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 http://127.0.0.1/login) public=$(curl -s -o /dev/null -w '%{http_code}' --max-time 8 http://127.0.0.1/public) badges=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 http://127.0.0.1/qoj-json/starred.json)"
say "nginx sites: $(ls /etc/nginx/sites-enabled 2>/dev/null | tr '\n' ' ')"
say "nginx: $(grep -c 'qoj-json/' "$NGINX_SITE" 2>/dev/null) rule(s) in $NGINX_SITE, $(nginx -T 2>/dev/null | grep -c 'qoj-json/') in the running config"
say "nginx -T context:"
nginx -T 2>/dev/null | grep -A4 "qoj-json" | sed "s/^/        /" | head -20 || true
say "through nginx: $(curl -s -o /tmp/.qoj_badge -w '%{http_code}' --max-time 5 http://127.0.0.1/qoj-json/starred.json) bytes=$(wc -c </tmp/.qoj_badge 2>/dev/null) first=$(head -c 40 /tmp/.qoj_badge 2>/dev/null | tr -d '\n')"
say "twig: $(ls /opt/domjudge/domserver/webapp/var/cache/prod 2>/dev/null | wc -l) cache entries (non-zero is fine)"

say "hint: teams=0 with xcp_run>0 means the replay never inserted (check its log above);"
say "      teams>0 but submissions=0 means the replay released no run for this window;"
say "      public=302 only means the anonymous board is closed; log in to see the ranking;"
say "      submissions>0 but cells blank usually means the contest window is in the future"
say "      or frozen - compare 'now=' with the window above."
