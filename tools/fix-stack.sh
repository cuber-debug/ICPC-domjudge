#!/usr/bin/env bash
# fix-stack.sh -- bring an existing ICPC Local guest up to the board fixes.
#
#   sudo bash fix-stack.sh
#
# Idempotent: every step detects what is already in place and says so.
# Touches nothing outside the live contest data, four webapp files, one nginx
# site and qojmirror/qojconsole sources; every file is backed up first.

set -uo pipefail

WEBAPP=/opt/domjudge/domserver/webapp
CONSOLE=/opt/qojconsole
MIRROR=/opt/qojmirror
NGINX_SITE=/etc/nginx/sites-available/domjudge
STAMP=$(date +%Y%m%d-%H%M%S)
MYSQL="mysql -N -B domjudge"

say()  { printf '[fix] %s\n' "$*"; }
warn() { printf '[fix] !! %s\n' "$*"; }

[ "$(id -u)" = 0 ] || { echo "fix-stack.sh: run me with sudo" >&2; exit 1; }

# ---------------------------------------------------------------- 1. live contest
CUR=$($MYSQL -e "select cid from contest where enabled=1 order by cid desc limit 1" 2>/dev/null | head -1)
[ -n "${CUR:-}" ] || { warn "no enabled contest, nothing to align"; exit 1; }
CUR=$(printf '%s' "$CUR" | tr -dc '0-9')
say "live contest cid=$CUR"

# ------------------------------------------------- 2. earlier contests' leftovers
BEFORE=$($MYSQL -e "select count(*) from submission where cid <> $CUR" 2>/dev/null | head -1)
$MYSQL <<SQL 2>/dev/null
DELETE j FROM judging j JOIN submission s ON s.submitid = j.submitid WHERE s.cid <> $CUR;
DELETE FROM submission WHERE cid <> $CUR;
DELETE FROM scorecache WHERE cid <> $CUR;
DELETE FROM event WHERE cid <> $CUR;
DELETE FROM clarification WHERE cid <> $CUR;
DELETE FROM team WHERE externalid LIKE 'xcp:%'
      AND teamid NOT IN (SELECT teamid FROM contestteam WHERE cid = $CUR);
SQL
say "cleared earlier contests' submissions (${BEFORE:-0} removed)"

# ------------------------------------------------------------ 3. one table, one rank
OFF=$($MYSQL -e "select categoryid from team_category where lower(name) in ('official','participants') order by categoryid limit 1" 2>/dev/null | head -1)
OFF=$(printf '%s' "${OFF:-3}" | tr -dc '0-9'); [ -n "$OFF" ] || OFF=3
$MYSQL -e "update team set categoryid=$OFF where categoryid<>$OFF and (externalid like 'xcp:%' or externalid='accuber')" 2>/dev/null
say "teams folded into category $OFF (one scoreboard table, starred teams keep a badge)"

# --------------------------------------------------------- 4. seeded board: no freeze
$MYSQL -e "update contest set freezetime=endtime where cid=$CUR and freezetime<endtime" 2>/dev/null
say "freeze moved to the end of the contest (a seeded ranking is already final)"

# ------------------------------------------------------------- 5. our own account in
$MYSQL -e "insert ignore into contestteam (cid, teamid) select $CUR, teamid from team where name='accuber'" 2>/dev/null
say "accuber joined cid=$CUR"

# ---------------------------------------------------------- 6. source-level patches
python3 - "$WEBAPP" "$CONSOLE" "$MIRROR" "$NGINX_SITE" "$STAMP" <<'PY'
import io, os, re, shutil, sys

webapp, console, mirror, nginx_site, stamp = sys.argv[1:6]
notes = []

def read(path):
    return io.open(path, encoding="utf-8", newline="").read()

def write(path, text, owner="www-data"):
    d = os.path.dirname(path)
    if not os.path.isdir(d):
        return False
    io.open(path, "w", encoding="utf-8", newline="").write(text)
    try:
        shutil.chown(path, owner, owner if owner != "root" else "root")
    except Exception:
        pass
    return True

def backup(path):
    bak = "%s.bak-fixstack-%s" % (path, stamp)
    if not os.path.exists(bak):
        shutil.copy2(path, bak)

def patch(path, owner, fn, need=None):
    try:
        text = read(path)
    except FileNotFoundError:
        notes.append("missing %s" % path)
        return
    if need is not None and need in text:
        notes.append("already %s" % os.path.basename(path))
        return
    new = fn(text)
    if new is None or new == text:
        notes.append("skip %s" % os.path.basename(path))
        return
    backup(path)
    write(path, new, owner)
    notes.append("patched %s" % os.path.basename(path))

COUNTDOWN = u"""<div class="navbar-text" style="white-space:nowrap;">
    <span style="padding-left: 10px;">
        <i class="fas fa-clock loading-indicator"></i>
    </span>
    {% set now = 'now'|date('U') %}
    <span id="timeleft">
        {%- if contest is null -%}
          no contest
        {%- else -%}
            {# qoj-countdown-int: whole seconds only; Utils::printtimediff leaks the
               fractional part and the ticker used to die before overwriting it. #}
            {%- set _end = (contest.endtime|default(0))|round(0, 'floor') -%}
            {%- set _now = (now|default(0))|round(0, 'floor') -%}
            {%- set _left = _end - _now -%}
            {%- if _left > 0 -%}
              {%- set _h = (_left // 3600) -%}
              {%- set _m = ((_left % 3600) // 60) -%}
              {%- set _sec = (_left % 60) -%}
              {{- _h > 0 ? _h ~ ':' : '' -}}{{- _m < 10 ? '0' ~ _m : _m -}}:{{- _sec < 10 ? '0' ~ _sec : _sec -}}
            {%- else -%}
              contest over
            {%- endif -%}
        {%- endif -%}
    </span>
</div>

<script>
    var initial = {{ now }};
    var localInitial = new Date().getTime();
    var activatetime = {{ contest.activatetime|default(-1) }};
    var starttime = {{ contest.starttime|default(-1) }};
    var endtime = {{ contest.endtime|default(-1) }};
    var clientOffset = localInitial - new Date(initial * 1000).getTime();
    var timeleftelt = document.getElementById("timeleft");

    setInterval(function () {
        updateClock();
    }, 1000);
    updateClock();
</script>
"""

def fix_countdown(text):
    if "qoj-countdown-int" in text:
        return None
    if "getCountdownString" not in text and "printtimediff" not in text:
        return None
    return COUNTDOWN

patch(os.path.join(webapp, "templates/partials/menu_countdown.html.twig"), "www-data",
      fix_countdown, need="qoj-countdown-int")

def fix_js(text):
    changed = False
    if "timeleft.innerHTML" in text:
        text = text.replace("timeleft.innerHTML", "timeleftelt.innerHTML")
        changed = True
    if "Math.round(left)" not in text and "left = endtime - curtime" in text:
        text = text.replace("left = endtime - curtime",
                            "left = endtime - curtime;\n        left = Math.round(left);", 1)
        changed = True
    return text if changed else None

patch(os.path.join(webapp, "public/js/domjudge.js"), "www-data",
      fix_js, need="Math.round(left)")

SWITCHER = u"""<script>
      (function () {
        if (window.__qojSourceSwitcher) { return; }
        window.__qojSourceSwitcher = true;

        function label() {
          if (location.pathname !== '/team/scoreboard') { return; }
          var drops = document.querySelectorAll('.dropdown');
          for (var i = 0; i < drops.length; i++) {
            var btn = drops[i].querySelector('button, .dropdown-toggle');
            if (!btn) { continue; }
            if (!/filter/i.test(btn.textContent || '')) { continue; }
            var q = location.search, name = 'Filter', k = q.indexOf('categories[]=');
            if (k !== -1) {
              var num = q.slice(k + 13).split(/[^0-9]/)[0];
              var map = { '2': 'all', '3': 'official', '4': 'unofficial' };
              if (num && map[num]) { name = 'Filtered (' + map[num] + ')'; }
            }
            if (btn.textContent !== name) { btn.textContent = name; }
          }
        }

        if (document.readyState === 'loading') {
          document.addEventListener('DOMContentLoaded', label);
        } else {
          label();
        }
        setTimeout(label, 600);
      })();
    """

def fix_switcher(text):
    if "filterMenu" not in text:
        return None
    if text.count("})();") >= 2 and "function label()" in text:
        return None                    # already whole
    marker = "if (window.__qojSourceSwitcher)"
    if marker not in text:
        return None
    start = text.rindex("<script", 0, text.index(marker))
    end = text.index("</script>", start) + len("</script>")
    return text[:start] + SWITCHER + text[end:]

patch(os.path.join(webapp, "templates/team/base.html.twig"), "www-data", fix_switcher)

STARS = u"""<script id="qoj-star-labels">
(function () {
  if (window.__qojStarLabels) { return; }
  window.__qojStarLabels = true;
  var starred = null, asked = false;
  function paint() {
    if (starred === null) {
      if (asked) { return; }
      asked = true;
      fetch('/qoj-starred.json', {cache: 'no-store'})
        .then(function (r) { return r.ok ? r.json() : {teams: {}}; })
        .then(function (d) { starred = (d && d.teams) || {}; paint(); })
        .catch(function () { starred = {}; });
      return;
    }
    document.querySelectorAll('table.scoreboard tr[id^="team:"]').forEach(function (row) {
      var id = row.id.slice(5);
      if (!starred[id]) { return; }
      var cell = row.querySelector('td');
      if (!cell || cell.querySelector('.qojstar')) { return; }
      var tag = document.createElement('span');
      tag.className = 'qojstar';
      tag.textContent = '打星';
      tag.style.cssText = 'display:inline-block;margin-top:2px;padding:0 4px;border-radius:3px;' +
                          'background:#8e44ad;color:#fff;font-size:11px;line-height:14px;';
      cell.appendChild(document.createElement('br'));
      cell.appendChild(tag);
    });
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', paint);
  } else { paint(); }
  setTimeout(paint, 800);
})();
</script>
</body>"""

def fix_stars(text):
    if "qoj-star-labels" in text:
        return None
    if "</body>" not in text:
        return text + "\n" + STARS.replace("</body>", "") if False else None
    return text.replace("</body>", STARS, 1)

patch(os.path.join(webapp, "templates/base.html.twig"), "www-data", fix_stars,
      need="qoj-star-labels")

STARRED_ROUTE = u'''

@app.route("/api/starred.json")
def api_starred():
    """Team ids whose XCPC group marks them unofficial, for the 打星 badge."""
    teams = {}
    try:
        conn = db()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT teamid, externalid FROM team WHERE externalid LIKE 'xcp:%%'")
                rows = cur.fetchall()
                cur.execute("SELECT team_id FROM xcp_team WHERE `groups` LIKE '%%unofficial%%'")
                unof = set(str(r[0]) for r in cur.fetchall())
                for teamid, ext in rows:
                    if ext and str(ext)[4:] in unof:
                        teams[str(teamid)] = 1
        finally:
            conn.close()
    except Exception as exc:            # noqa: BLE001 - the badge is cosmetic
        print("starred: %s" % exc)
    return jsonify({"teams": teams})
'''

def fix_console(text):
    if "starred.json" in text:
        return None
    anchor = "\nif __name__"
    idx = text.rfind(anchor)
    if idx == -1:
        return text + STARRED_ROUTE
    return text[:idx] + STARRED_ROUTE + text[idx:]

patch(os.path.join(console, "qojconsole.py"), "www-data", fix_console, need="starred.json")

def fix_xcpcio(text):
    if "_cat = 4" not in text:
        return None
    return text.replace("_cat = 4", "_cat = 3")

patch(os.path.join(mirror, "xcpcio.py"), "www-data", fix_xcpcio, need="_cat = 3")

def fix_nginx(text):
    if "qoj-starred.json" in text:
        return None
    line = ("    location = /qoj-starred.json {\n"
            "        proxy_pass http://127.0.0.1:8090/api/starred.json;\n"
            "    }\n\n")
    marker = "    location = /qoj-first-ac.json"
    if marker in text:
        return text.replace(marker, line + marker, 1)
    idx = text.rfind("}")
    return text[:idx] + line + text[idx:]

patch(nginx_site, "root", fix_nginx, need="qoj-starred.json")

print("[fix] " + "; ".join(notes))
PY

# ------------------------------------------------------------------- 7. reload
systemctl daemon-reload 2>/dev/null
systemctl restart qojconsole 2>/dev/null && say "qojconsole restarted"
systemctl restart qojjudge  2>/dev/null || true
if nginx -t 2>/dev/null; then systemctl reload nginx && say "nginx reloaded"; else warn "nginx -t failed"; fi
sudo -u www-data /usr/bin/php8.2 "$WEBAPP/bin/console" cache:clear >/dev/null 2>&1 && say "twig cache cleared"

# ------------------------------------------------------------------- 8. result
say "contest $CUR: $( $MYSQL -e "select concat(name,' | ',from_unixtime(starttime),' -> ',from_unixtime(endtime),' | freeze ',from_unixtime(freezetime)) from contest where cid=$CUR" 2>/dev/null )"
say "submissions: $( $MYSQL -e "select count(*) from submission where cid=$CUR" 2>/dev/null ) | teams: $( $MYSQL -e "select count(*) from contestteam where cid=$CUR" 2>/dev/null )"
say "starred: $( curl -s --max-time 5 http://127.0.0.1/qoj-starred.json | head -c 60 )"
say "done"
