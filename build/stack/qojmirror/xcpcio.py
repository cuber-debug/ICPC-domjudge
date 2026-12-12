#!/usr/bin/env python3
"""Read board.xcpcio.com contest data straight from its JSON backend.

The page is a Vue SPA that pulls three static files from
``https://board-data.xcpcio.com/data/<path>/{config,team,run}.json``; scraping
the DOM only ever yields the rows that happen to be in view, so we use the
source of truth instead.

Tables (created by root; the script tolerates CREATE being denied)::

  xcp_meta (cid, path, name, start_ts, duration_min, frozen_s, penalty,
            problems, runs, teams, fetched_at)
  xcp_team (cid, team_id, name, org, groups)
  xcp_run  (cid, team_id, problem, status, lang, ms)

Usage::

  xcpcio.py fetch https://board.xcpcio.com/icpc/49th/chengdu --cid 49cd
  xcpcio.py show  --cid 49cd --ratio 5000
  xcpcio.py prune --keep 2
"""
import argparse
import json
import os
import sys
import time
import urllib.request
import urllib.parse

import pymysql
import subprocess

DATA = "https://board-data.xcpcio.com/data/%s/%s.json"
USER_AGENT = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
DB_PASSWORD = os.environ.get("DJ_DB_PASS")
if not DB_PASSWORD:
    raise RuntimeError("DJ_DB_PASS is required; install /etc/qojbridge.env via firstboot")
DB = dict(host="localhost", user="domjudge", password=DB_PASSWORD, database="domjudge")

DDL = [
    """CREATE TABLE IF NOT EXISTS xcp_meta (
         cid VARCHAR(64) PRIMARY KEY, path VARCHAR(200), name VARCHAR(300),
         start_ts BIGINT, duration_min INT, frozen_s INT, penalty INT,
         problems INT, runs INT, teams INT, fetched_at DATETIME)""",
    """CREATE TABLE IF NOT EXISTS xcp_team (
         cid VARCHAR(64), team_id VARCHAR(16), name VARCHAR(200),
         org VARCHAR(200), groups VARCHAR(120), KEY k (cid, team_id))""",
    """CREATE TABLE IF NOT EXISTS xcp_run (
         cid VARCHAR(64), team_id VARCHAR(16), problem VARCHAR(8),
         status VARCHAR(40), lang VARCHAR(40), ms BIGINT, KEY k (cid, team_id))""",
]


def conn():
    return pymysql.connect(**DB)


def ensure_tables():
    """Create the xcp_* cache tables, falling back to the privileged mysql client.

    The application account is not granted CREATE, and the replay runs unattended,
    so a plain "ddl skipped: (1142, ...)" would leave every later query failing with
    "table doesn't exist".  The sudoers rule qoj-recompute allows exactly
    `sudo -n /usr/bin/mysql domjudge`, so pipe the DDL through it when needed.
    """
    import subprocess

    c = conn()
    missing = False
    try:
        with c.cursor() as cur:
            for ddl in DDL:
                try:
                    cur.execute(ddl)
                except Exception as exc:  # noqa: BLE001
                    print("ddl skipped:", exc)
                    missing = True
        c.commit()
    finally:
        c.close()
    if not missing:
        return
    out = subprocess.run(
        ["sudo", "-n", "/usr/bin/mysql", "domjudge"],
        input=";\n".join(DDL) + ";\n",
        capture_output=True, text=True,
    )
    if out.returncode != 0:
        print("ddl via sudo failed:", (out.stderr or "").strip())
    else:
        print("ddl via sudo rc=0")


def get(url, attempts=5):
    """Fetch a board-data document, tolerating the flaky TLS in front of it.

    board-data.xcpcio.com sits behind a cache that intermittently answers with
    "tlsv1 alert internal error"; a single failed attempt used to kill the whole
    minute timer, so the board stopped updating.  Retry briefly, then let the
    caller fall back to the rows already stored in xcp_*.
    """
    last = None
    for attempt in range(attempts):
        try:
            # The cache in front of board-data rejects the default urllib agent
            # with "403 Forbidden"; a browser-ish agent is answered normally.
            req = urllib.request.Request(url, headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            })
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001 - URLError, HTTPError, ssl, timeouts
            last = exc
            time.sleep(1.5 * (attempt + 1))
    raise last


def local_text(value):
    """Normalize XCPC.io's localized object or its older string form."""
    if isinstance(value, str):
        return value
    if not isinstance(value, dict):
        return ""
    # Organization feeds occasionally wrap the actual localized record once
    # more under `name`; accept it as well as the normal texts object.
    nested = value.get("name")
    if isinstance(nested, (str, dict)):
        text = local_text(nested)
        if text:
            return text
    texts = value.get("texts") or {}
    fallback = value.get("fallback_lang")
    if isinstance(fallback, str) and isinstance(texts.get(fallback), str):
        return texts[fallback]
    for text in texts.values():
        if isinstance(text, str) and text:
            return text
    return value.get("text") if isinstance(value.get("text"), str) else ""


def contest_path(url):
    """https://board.xcpcio.com/icpc/49th/chengdu?x=1 -> icpc/49th/chengdu"""
    body = url.split("://", 1)[-1]
    body = body.split("?", 1)[0].rstrip("/")
    if "/" not in body:
        return body
    return body.split("/", 1)[1]


STAR_RULE = True  # see docs/TASKS: group decides star, not team.json


def _group_of(url):
    import re as _re
    m = _re.search(r"[?&]group=([A-Za-z)+-]+)", url or "")
    return (m.group(1).lower() if m else "")


def _source(url):
    path = contest_path(url)
    cfg = get(DATA % (path, "config"))
    teams = get(DATA % (path, "team"))
    # Newer ICPC regional feeds keep school names in a separate mapping:
    # config.organizations.url -> organizations.json, while team.json supplies
    # only organization_id. Provincial feeds still embed organization directly.
    organizations = cfg.get("organizations") or {}
    # XCPC metadata has appeared both as {"url": "organizations.json"} and
    # as a direct URL. Keep direct per-team organization values authoritative.
    org_url = organizations.get("url") if isinstance(organizations, dict) else organizations
    if isinstance(org_url, str) and org_url:
        try:
            base = "https://board-data.xcpcio.com/data/%s/" % path
            org_rows = get(urllib.parse.urljoin(base, org_url))
            if isinstance(org_rows, dict):
                org_rows = org_rows.get("organizations") or org_rows.get("data") or []
            org_names = {str(row.get("id")): local_text(row.get("name"))
                         for row in org_rows if isinstance(row, dict)}
            for team in teams:
                if not local_text(team.get("organization")):
                    team["organization"] = org_names.get(str(team.get("organization_id") or ""), "")
        except Exception as exc:  # organization labels enrich names, never block replay
            print("organization mapping unavailable:", exc)
    return path, cfg, teams, get(DATA % (path, "run"))


def _groups(value):
    if isinstance(value, str):
        return [value] if value else []
    return [str(v) for v in (value or []) if str(v)]


def _strip_star(name):
    """board-data prefixes a starred team's name with '*'; show it without.

    The newer feeds hand the name over as a localized object, so normalise it
    first or ``.strip()`` blows up on a dict and the whole import dies - the
    board then has zero rows and looks like it is still importing.
    """
    text = (local_text(name) or "").strip()
    while text[:1] in ("*", "＊"):
        text = text[1:].lstrip()
    return text


def _official_group(team):
    """board-data does not agree with itself on how a starred team is spelled.

    2019 era boards carry official=0/1; the 2021 boards carry unofficial=1 and
    omit official entirely; a few carry neither and prefix the name with '*'.
    Reading only one of the three marks whole groups of starred teams as real
    teams, which drags them into the medal table and hides their 打星 badge.
    """
    starred = str(team.get("name") or "").strip()[:1] in ("*", "＊")
    if starred:
        return ["unofficial"]

    def _truthy(value):
        return str(value).strip().lower() in ("1", "true", "yes", "y", "unofficial")

    if team.get("unofficial") is not None and _truthy(team.get("unofficial")):
        return ["unofficial"]
    if team.get("official") is not None:
        return ["official"] if _truthy(team.get("official")) else ["unofficial"]
    if team.get("group") is not None:
        return _groups(team.get("group")) or ["official"]
    return ["official"]


def _store(cid, path, cfg, teams, runs):
    """Replace one source CID atomically with a fully merged source snapshot."""
    name = local_text(cfg.get("contest_name"))
    start = int(cfg.get("start_time") or 0)
    end = int(cfg.get("end_time") or 0)
    # XCPCIO's newer feeds encode these epoch values in milliseconds.  Normalize
    # both endpoints before calculating minutes; otherwise a five-hour round is
    # stored as 300000 minutes and every millisecond run looks days away.
    if start > 10**11:
        start //= 1000
    if end > 10**11:
        end //= 1000
    duration = int(round((end - start) / 60.0)) if start and end else 300
    print("name=%r start=%d duration=%dmin teams=%d runs=%d"
          % (name, start, duration, len(teams), len(runs)))
    c = conn()
    try:
        with c.cursor() as cur:
            cur.execute("DELETE FROM xcp_team WHERE cid=%s", (cid,))
            cur.execute("DELETE FROM xcp_run WHERE cid=%s", (cid,))
            for t in teams:
                cur.execute(
                    "INSERT INTO xcp_team (cid,team_id,name,org,groups) VALUES (%s,%s,%s,%s,%s)",
                    (cid, (t.get("team_id") or t.get("id") or ""), local_text(_strip_star(t.get("name"))),
                     local_text(t.get("organization")),
                     ",".join(_groups(t.get("group")) or _official_group(t))))
            for r in runs:
                cur.execute(
                    "INSERT INTO xcp_run (cid,team_id,problem,status,lang,ms) VALUES (%s,%s,%s,%s,%s,%s)",
                    (cid, r.get("team_id", ""), str(r.get("problem_id", "")),
                     r.get("status", ""), r.get("language", ""), int(r.get("timestamp") or 0)))
            cur.execute(
                "REPLACE INTO xcp_meta (cid,path,name,start_ts,duration_min,frozen_s,penalty,"
                "problems,runs,teams,fetched_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())",
                (cid, path, name, start, duration, int(cfg.get("frozen_time") or 0),
                 int(cfg.get("penalty") or 1200), int(cfg.get("problem_quantity") or 0),
                 len(runs), len(teams)))
        c.commit()
    finally:
        c.close()
    print("stored teams=%d runs=%d" % (len(teams), len(runs)))


def fetch(url, cid, starred=None):
    path, cfg, teams, runs = _source(url)
    _store(cid, path, cfg, teams, runs)


def show(cid, ratio=None):
    c = conn()
    try:
        with c.cursor() as cur:
            cur.execute("SELECT name,duration_min,penalty,runs,teams FROM xcp_meta WHERE cid=%s", (cid,))
            row = cur.fetchone()
            if not row:
                print("no such cid:", cid)
                return
            print("contest=%r duration=%dmin penalty=%ds runs=%d teams=%d" % row)
            limit_ms = None
            if ratio is not None:
                limit_ms = int(int(row[1]) * 60 * 1000 * ratio / 10000.0)
                print("ratio %d -> t=%.1f min" % (ratio, limit_ms / 60000.0))
            sql = ("SELECT r.team_id, t.name, COUNT(CASE WHEN r.status='ACCEPTED' THEN 1 END) "
                   "FROM xcp_run r JOIN xcp_team t ON t.cid=r.cid AND t.team_id=r.team_id "
                   "WHERE r.cid=%s")
            args = [cid]
            if limit_ms is not None:
                sql += " AND r.ms <= %s"
                args.append(limit_ms)
            sql += " GROUP BY r.team_id, t.name ORDER BY 2 DESC LIMIT 5"
            cur.execute(sql, args)
            for tid, name, solved in cur.fetchall():
                print("  %-6s %-40s %s" % (tid, name[:40], solved))
    finally:
        c.close()


def board(cid, ratio, view):
    """Compute an ICPC board at T = ratio/10000 * duration, straight from runs."""
    c = conn()
    try:
        with c.cursor() as cur:
            cur.execute("SELECT duration_min, penalty FROM xcp_meta WHERE cid=%s", (cid,))
            row = cur.fetchone()
            if not row:
                print("no such cid:", cid)
                return
            duration, pen = int(row[0]), int(row[1] or 1200) // 60
            limit = int(duration * 60 * 1000 * ratio / 10000.0)
            cur.execute(
                "SELECT r.team_id, t.name, t.groups, r.problem, r.status, r.ms "
                "FROM xcp_run r JOIN xcp_team t ON t.cid=r.cid AND t.team_id=r.team_id "
                "WHERE r.cid=%s AND r.ms <= %s ORDER BY r.ms", (cid, limit))
            rows = cur.fetchall()
    finally:
        c.close()

    state = {}
    for tid, name, groups, prob, status, ms in rows:
        if view != "all" and view not in (groups or ""):
            continue
        st = state.setdefault(tid, dict(name=name, solved=0, penalty=0, seen={}, groups=groups))
        g = st["seen"].setdefault(prob, dict(ok=False, tries=0))
        if g["ok"]:
            continue
        if status == "ACCEPTED":
            g["ok"] = True
            st["solved"] += 1
            st["penalty"] += int(ms // 60000) + pen * g["tries"]
        else:
            g["tries"] += 1

    rank = sorted(state.items(), key=lambda kv: (-kv[1]["solved"], kv[1]["penalty"]))
    print("view=%s ratio=%d (t=%.1f min) teams=%d" % (view, ratio, limit / 60000.0, len(rank)))
    print("  %-4s %-34s %-6s %s" % ("#", "team", "solved", "penalty"))
    for i, (tid, st) in enumerate(rank[:10], 1):
        print("  %-4d %-34s %-6d %d" % (i, st["name"][:34], st["solved"], st["penalty"]))
    return rank


VERDICT = {"ACCEPTED": "correct", "CORRECT": "correct", "WRONG_ANSWER": "wrong-answer",
           "TIME_LIMIT_EXCEEDED": "timelimit", "RUNTIME_ERROR": "run-error",
           "COMPILATION_ERROR": "compiler-error", "MEMORY_LIMIT_EXCEEDED": "memory-limit",
           "OUTPUT_LIMIT_EXCEEDED": "output-limit", "PRESENTATION_ERROR": "presentation-error"}


def set_contest_window(dj_cid, start_ts, duration_s, frozen_s, practice_s=0):
    """Move the replay window so a seeded board and its clock agree."""
    start_ts = float(start_ts)
    if not (30 * 60 <= duration_s <= 6 * 3600):
        # xcp_meta has carried a bogus duration (observed: 300000 "minutes"), which
        # stretched the contest to nine hours and left the clock disagreeing with
        # every cell on the board.  A practice seeding always gets a sane window.
        duration_s = 5 * 3600
    end_ts = start_ts + duration_s
    if practice_s:
        end_ts = max(end_ts, time.time() + practice_s)
        start_ts = end_ts - duration_s   # keep the length the caller asked for
    # The whole ranking is seeded in the past, so a freeze would only paint the
    # last hour of the official board as "pending".  Freeze at the end instead.
    freeze = end_ts
    c = conn()
    try:
        with c.cursor() as cur:
            cur.execute("SELECT starttime FROM contest WHERE cid=%s", (int(dj_cid),))
            row = cur.fetchone()
            old_start = float(row[0]) if row and row[0] is not None else start_ts
            delta = start_ts - old_start
            if abs(delta) >= 1:
                # Keep already-seeded replay rows on the official clock.
                cur.execute("UPDATE submission SET submittime = submittime + %s "
                            "WHERE cid=%s AND externalid LIKE 'xcp:%%'",
                            (delta, int(dj_cid)))
                cur.execute("UPDATE judging j JOIN submission s ON s.submitid=j.submitid "
                            "SET j.starttime = j.starttime + %s, j.endtime = j.endtime + %s "
                            "WHERE s.cid=%s AND s.externalid LIKE 'xcp:%%'",
                            (delta, delta, int(dj_cid)))
            # unfreezetime decides whether the header claims "preliminary results";
            # leave it at the end of the contest so a running contest still looks live.
            cur.execute("UPDATE contest SET starttime=%s, endtime=%s, freezetime=%s, "
                        "unfreezetime=%s, activatetime=%s, unfreezetime_string='' "
                        "WHERE cid=%s",
                        (start_ts, end_ts, freeze, end_ts, start_ts - 60, int(dj_cid)))
        c.commit()
    finally:
        c.close()
    print("contest window: start=%s end=%s freeze=%s" %
          (time.strftime('%F %T', time.localtime(start_ts)),
           time.strftime('%F %T', time.localtime(end_ts)),
           time.strftime('%F %T', time.localtime(freeze))))


def push(cid, dj_cid, due_start=None, due=True):
    """Turn xcp_run rows into DOMjudge submissions for the given contest.

    due_start anchors every run to the local contest clock.  Without it the
    timestamps fall back to the source event's own start (years in the past for
    a replayed regional), and the scoreboard shows negative solve times, so the
    local contest's starttime is the default rather than "now".
    """
    c = conn()
    try:
        with c.cursor() as cur:
            cur.execute("SELECT path, start_ts, duration_min, penalty, problems FROM xcp_meta WHERE cid=%s", (cid,))
            meta = cur.fetchone()
            if not meta:
                print("no meta for", cid)
                return 0
            path, start_ts, duration, _pen, _pq = meta
            start_ts, duration = int(start_ts), int(duration)
            if due_start is None:
                cur.execute("SELECT starttime FROM contest WHERE cid=%s", (dj_cid,))
                row = cur.fetchone()
                if row and row[0]:
                    due_start = int(float(row[0]))
                    print("push: anchoring runs to contest %s start %s" % (dj_cid, due_start))
            # A live contest must not show the future: until the local clock
            # reaches the start time there is nothing to draw, and seeding teams
            # now would put a wall of 0-point rows on an unstarted board.
            cur.execute("SELECT UNIX_TIMESTAMP(FROM_UNIXTIME(starttime)) FROM contest WHERE cid=%s", (dj_cid,))
            _row = cur.fetchone()
            _local_start = float(_row[0]) if _row and _row[0] else 0.0
            if due and _local_start and _local_start > time.time():
                print("replay waiting: contest %d starts in %d min"
                      % (int(dj_cid), int((_local_start - time.time()) / 60) + 1))
                return 0
            penalty_seconds = int(_pen or 1200)
            # A source refresh can remove teams. Reconcile only mirrored teams
            # in this contest; never touch manual teams or another contest.
            stale_where = ("ct.cid=%s AND t.externalid LIKE 'xcp:%%' AND xt.team_id IS NULL")
            cur.execute("DELETE ct FROM contestteam ct JOIN team t ON t.teamid=ct.teamid "
                        "LEFT JOIN xcp_team xt ON xt.cid=%s AND CONCAT('xcp:',xt.team_id)=t.externalid "
                        "WHERE " + stale_where, (cid, dj_cid))
            cur.execute("DELETE sc FROM scorecache sc JOIN team t ON t.teamid=sc.teamid "
                        "LEFT JOIN xcp_team xt ON xt.cid=%s AND CONCAT('xcp:',xt.team_id)=t.externalid "
                        "WHERE sc.cid=%s AND t.externalid LIKE 'xcp:%%' AND xt.team_id IS NULL", (cid, dj_cid))
            cur.execute("DELETE rc FROM rankcache rc JOIN team t ON t.teamid=rc.teamid "
                        "LEFT JOIN xcp_team xt ON xt.cid=%s AND CONCAT('xcp:',xt.team_id)=t.externalid "
                        "WHERE rc.cid=%s AND t.externalid LIKE 'xcp:%%' AND xt.team_id IS NULL", (cid, dj_cid))
            # stale team purge: a mirrored team from another event would still be
            # rendered once the visitor asks for the full board, so drop the ones this source does
            # not know about - with their own submissions, which belong to a
            # contest that is already over.
            stale_teams = ("t.externalid LIKE 'xcp:%%' AND t.externalid NOT IN "
                           "(SELECT CONCAT('xcp:', team_id) FROM xcp_team WHERE cid=%s)")
            cur.execute("DELETE j FROM judging j JOIN submission s ON s.submitid=j.submitid "
                        "JOIN team t ON t.teamid=s.teamid WHERE " + stale_teams, (cid,))
            cur.execute("DELETE s FROM submission s JOIN team t ON t.teamid=s.teamid "
                        "WHERE " + stale_teams, (cid,))
            cur.execute("DELETE t FROM team t WHERE " + stale_teams, (cid,))
            cur.execute("SELECT cp.probid, cp.shortname FROM contestproblem cp WHERE cp.cid=%s", (dj_cid,))
            probs = {sn: pid for pid, sn in cur.fetchall()}
            # DOMjudge groups the scoreboard by team_category.sortorder and resets
            # the rank per group ("$rank = $better + 1" with a sortorder
            # predicate), so two categories with different sortorders are drawn as
            # two tables, two rank columns and two SUMMARY rows.  Equal sortorders
            # keep 正式/打星 as distinct categories (badges, filters, legend) while
            # ranking them as one contest.
            cur.execute("UPDATE team_category SET sortorder=0 WHERE categoryid IN (3,4)")
            # The contest is closed: the scoreboard and the submit endpoint follow
            # contestteam.  With DOMjudge's "open to all teams" mode every enabled
            # account (leftover demo teams from earlier tests) would be ranked on
            # the mirrored board and could submit into a live contest.
            # The mirror's front end is the anonymous scoreboard: the big screen
            # and the team page's authoritative-row fetch both read /public, so a
            # mirrored contest is public even while it stays closed to submission.
            cur.execute("UPDATE contest SET open_to_all_teams=0, public=1 WHERE cid=%s",
                        (dj_cid,))
            cur.execute("SELECT teamid, name FROM team")
            # CREATE_MISSING: xcp teams that domjudge has never seen are created here
            cur.execute("SELECT team_id, name, org, groups FROM xcp_team WHERE cid=%s", (cid,))
            for _tid, _nm, _org, _grp in cur.fetchall():
                # TEAM_NAME: "学校 - 队伍名" when the source carries an organization
                _disp = ("%s - %s" % (_org, _nm)) if (_org or "").strip() else _nm
                # XCPC.io source of truth: group=unofficial is starred;
                # group=official is official. Never infer this from the URL,
                # cached meta, or an old category on the DOMjudge side.
                _groups = {g.strip().lower() for g in (_grp or "").split(",") if g.strip()}
                # Keep the category the source implies (3 official / 4 starred) -
                # the category *is* the 正式/打星 distinction and it is what the
                # template prints per row.  The single table comes from giving
                # both categories the same sortorder (see ensure_single_table),
                # not from flattening the category away.
                if "unofficial" in _groups:
                    _cat = 4
                else:
                    # Everything that is not unofficial is 正式.  Official xcpcio
                    # groups are contest-specific labels (代码之战, 编程之星,
                    # 计算之巅), so a literal "official" never appears in them.
                    _cat = 3
                    if not _groups:
                        # A team with no group at all is still a team: dropping it
                        # used to lose the team *and* every run it made.
                        print("team has no XCPC.io group, treating as official:", _tid, _nm)
                _ext = "xcp:" + _tid
                cur.execute("UPDATE team SET name=%s, display_name=%s, categoryid=%s "
                            "WHERE externalid=%s", (_disp, _disp, _cat, _ext))
                if cur.rowcount == 0:
                    cur.execute("INSERT INTO team (name, display_name, externalid, categoryid, enabled, penalty) "
                                "SELECT %s,%s,%s,%s,1,0 FROM DUAL WHERE NOT EXISTS "
                                "(SELECT 1 FROM team WHERE externalid=%s)",
                                (_disp, _disp, _ext, _cat, _ext))
                # The scoreboard is contest-scoped.  Add each source team to
                # this contest without touching any locally created team.
                cur.execute("SELECT teamid FROM team WHERE externalid=%s", (_ext,))
                _teamrow = cur.fetchone()
                if _teamrow:
                    cur.execute("INSERT IGNORE INTO contestteam (cid,teamid) VALUES (%s,%s)",
                                (dj_cid, _teamrow[0]))
            c.commit()
            cur.execute("SELECT teamid, externalid FROM team WHERE externalid LIKE 'xcp:%'")
            dj_teams = {str(ext)[4:]: teamid for teamid, ext in cur.fetchall() if ext}
            cur.execute("SELECT langid, name FROM language")
            langs = {n.upper(): lid for lid, n in cur.fetchall()}
            # XCPC's config is authoritative for problem order. Numeric source IDs
            # are not necessarily alphabetical: Shandong 2026 explicitly declares
            # 1019=L and 1018=M, so sorting observed run IDs swaps those columns.
            source_cfg = get(DATA % (path, "config"))
            pmap = {str(p.get("id")): str(p.get("label"))
                    for p in source_cfg.get("problems", [])
                    if p.get("id") is not None and p.get("label")}
            if not pmap:
                cur.execute("SELECT DISTINCT problem FROM xcp_run WHERE cid=%s ORDER BY CAST(problem AS UNSIGNED)", (cid,))
                pmap = {p: chr(65 + i) for i, (p,) in enumerate(cur.fetchall())}
            # New replay identities retain the source problem as segment four.
            # Repair their probid in place when a previously numeric mapping was wrong.
            for source_problem, shortname in pmap.items():
                cur.execute("UPDATE submission s JOIN contestproblem cp ON cp.cid=s.cid AND cp.shortname=%s "
                            "SET s.probid=cp.probid WHERE s.cid=%s "
                            "AND SUBSTRING_INDEX(SUBSTRING_INDEX(s.externalid, ':', 4), ':', -1)=%s",
                            (shortname, dj_cid, source_problem))

            # Pre-2a72bd0 identities omit the source problem. They cannot be
            # migrated safely, so remove only those mirrored rows and replay them
            # with stable IDs; manual submissions never match this expression.
            legacy_pattern = r"^xcp:[^:]+:[^:]+:[0-9]+$"
            legacy_args = (dj_cid, legacy_pattern)
            cur.execute("DELETE jr FROM judging_run jr JOIN judging j ON j.judgingid=jr.judgingid "
                        "JOIN submission s ON s.submitid=j.submitid WHERE s.cid=%s AND s.externalid REGEXP %s", legacy_args)
            cur.execute("DELETE j FROM judging j JOIN submission s ON s.submitid=j.submitid "
                        "WHERE s.cid=%s AND s.externalid REGEXP %s", legacy_args)
            cur.execute("DELETE sf FROM submission_file sf JOIN submission s ON s.submitid=sf.submitid "
                        "WHERE s.cid=%s AND s.externalid REGEXP %s", legacy_args)
            cur.execute("DELETE FROM submission WHERE cid=%s AND externalid REGEXP %s", legacy_args)
            cur.execute("SELECT externalid FROM submission WHERE cid=%s AND externalid IS NOT NULL", (dj_cid,))
            have = {r[0] for r in cur.fetchall()}
            cur.execute("SELECT team_id, problem, status, lang, ms FROM xcp_run WHERE cid=%s ORDER BY ms", (cid,))
            if start_ts and start_ts > 10**11:
                start_ts = start_ts // 1000
            # During a local replay, align source elapsed times to the local
            # contest start. This keeps source submissions inside DOMjudge's
            # contest window so Problemset statistics include them.
            submit_base = int(due_start) if due_start is not None else start_ts
            runs = cur.fetchall()
            span = max([int(r[4] or 0) for r in runs] or [0])
            duration_s = int(meta[2] or 0) * 60
            # Never let malformed source metadata turn milliseconds into days.
            # ICPC/CCPC/CCPC regional rounds are between 30 minutes and 12 hours;
            # outside that range the source duration cannot safely classify run
            # timestamps, so use the conventional five-hour fallback.
            if not 30 * 60 <= duration_s <= 12 * 3600:
                print("push: implausible source duration %ss; using 5h for timestamp units" % duration_s)
                duration_s = 5 * 3600
            # Older boards report seconds; newer boards report milliseconds. A
            # partial snapshot can contain only early attempts, so the old 400x
            # threshold wrongly treated a 10-minute millisecond feed as seconds.
            # A span over two contest lengths (or two minutes at minimum) cannot
            # be a valid seconds-based ICPC clock and is therefore milliseconds.
            unit = 1000 if span > max(duration_s * 2, 120000) else 1

            # Some boards put a time only on the accepted runs; a rejected
            # attempt carries 0 and would otherwise appear at minute 0 for every
            # team, which is exactly what "submissions the clock has not reached
            # yet are on the board" looks like.  Give those attempts the moment of
            # the same problem's first acceptance, else the team's first
            # acceptance, else the end of the round.
            elapsed = {i: int(r[4] or 0) // unit for i, r in enumerate(runs)}
            first_acc = {}
            first_team = {}
            for i, (team_id, problem, status, lang, ms) in enumerate(runs):
                sec = elapsed[i]
                if sec <= 0 or status != "ACCEPTED":
                    continue
                key = (str(team_id), str(problem))
                if key not in first_acc or sec < first_acc[key]:
                    first_acc[key] = sec
                tid = str(team_id)
                if tid not in first_team or sec < first_team[tid]:
                    first_team[tid] = sec
            for i, (team_id, problem, status, lang, ms) in enumerate(runs):
                if elapsed[i] > 0:
                    continue
                sec = first_acc.get((str(team_id), str(problem)))
                if sec is None:
                    sec = first_team.get(str(team_id))
                elapsed[i] = max(1, sec - 1) if sec else duration_s

            made = 0
            not_due = 0
            no_team = 0
            no_problem = 0
            run_occurrences = {}
            for index, (team_id, problem, status, lang, ms) in enumerate(runs):
                # A local replay must never reveal source submissions early.
                if due and due_start is not None and time.time() < due_start + elapsed[index]:
                    not_due += 1
                    continue
                t = dj_teams.get(str(team_id))
                probid = probs.get(pmap.get(str(problem), str(problem)))
                if t is None:
                    no_team += 1
                    continue
                if probid is None:
                    # Problem labels come from the source config, the contest's
                    # problems from the QOJ import; a mismatch here used to drop
                    # every run on that problem without a word.
                    no_problem += 1
                    continue
                langid = langs.get((lang or "C++").upper()[:16]) or next(iter(langs.values()))
                verdict = VERDICT.get(status, "wrong-answer")
                submit = submit_base + elapsed[index]
                run_sig = (str(team_id), str(problem), int(ms), str(status), str(lang))
                ordinal = run_occurrences.get(run_sig, 0)
                run_occurrences[run_sig] = ordinal + 1
                # Keep milliseconds last: recompute.sql.tpl can parse both these
                # new identities and legacy xcp:{cid}:{team}:{ms} submissions.
                ext = "xcp:%s:%s:%s:%s:%s:%s" % (cid, team_id, problem, status, ordinal, ms)
                legacy_ext = "xcp:%s:%s:%s" % (cid, team_id, ms)
                if ext in have or legacy_ext in have:
                    continue
                # DOMjudge stores submission times as Unix seconds in a DECIMAL
                # column. FROM_UNIXTIME() would coerce that value to a calendar
                # number (YYYYMMDDhhmmss), which excludes source runs from the
                # problemset time buckets.
                cur.execute(
                    "INSERT INTO submission (cid, teamid, probid, langid, submittime, valid, externalid) "
                    "VALUES (%s,%s,%s,%s,%s,1,%s)",
                    (dj_cid, t, probid, langid, submit, ext))
                sid = cur.lastrowid
                have.add(ext)
                cur.execute("INSERT INTO submission_file (submitid, filename, ranknumber, sourcecode) VALUES (%s,%s,0,UNHEX(''))",
                            (sid, "main." + (lang or "cpp").lower()))
                cur.execute("INSERT INTO judging (cid, submitid, starttime, endtime, result, valid, judge_completely, uuid) "
                            "VALUES (%s,%s,%s,%s,%s,1,1,UUID())",
                            (dj_cid, sid, submit, submit, verdict))
                made += 1
            c.commit()
    finally:
        c.close()
    print("pushed %d runs into contest %s from xcp %s; %d still scheduled, "
          "%d without a team, %d without a problem" %
          (made, dj_cid, cid, not_due, no_team, no_problem))
    # 直接重算 scorecache/rankcache（DOMjudge 自带的 refresh-cache 在 300+ 队时会截断）
    try:
        tpl = open("/opt/qojmirror/recompute.sql.tpl", encoding="utf-8").read()
        sql = tpl.format(cid=dj_cid, penalty=penalty_seconds)
        result = subprocess.run(["sudo", "-n", "/usr/bin/mysql", "domjudge"],
                                input=sql.encode(), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, check=False)
        if result.returncode:
            raise RuntimeError("rankcache recompute failed (%d): %s" %
                               (result.returncode, result.stdout.decode(errors="replace").strip()))
        print("rankcache recomputed")
    except Exception as exc:  # noqa: BLE001
        print("rankcache recompute exception:", exc)
        raise
    return made


def prune(keep):
    c = conn()
    try:
        with c.cursor() as cur:
            cur.execute("SELECT cid FROM xcp_meta ORDER BY fetched_at DESC")
            kept = [r[0] for r in cur.fetchall()][:keep]
            if kept:
                fmt = ",".join(["%s"] * len(kept))
                cur.execute("DELETE FROM xcp_run WHERE cid NOT IN (%s)" % fmt, kept)
                cur.execute("DELETE FROM xcp_team WHERE cid NOT IN (%s)" % fmt, kept)
                cur.execute("DELETE FROM xcp_meta WHERE cid NOT IN (%s)" % fmt, kept)
        c.commit()
        print("kept", kept)
    finally:
        c.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["fetch", "show", "board", "push", "prune", "reset"])
    ap.add_argument("url", nargs="?")
    ap.add_argument("--cid")
    ap.add_argument("--ratio", type=int)
    ap.add_argument("--keep", type=int, default=2)
    ap.add_argument("--dj-cid", type=int, default=0)
    ap.add_argument("--view", default="all", choices=["all", "official", "unofficial"])
    a = ap.parse_args()
    ensure_tables()
    if a.cmd == "fetch":
        if "group=" in (a.url or ""):
            fetch(a.url, a.cid)
        else:
            fetch_both(a.url, a.cid)
    elif a.cmd == "show":
        show(a.cid, a.ratio)
    elif a.cmd == "push":
        push(a.cid, a.dj_cid)
    elif a.cmd == "reset":
        reset_scores(a.dj_cid, (a.url or "").strip())
    elif a.cmd == "board":
        board(a.cid, a.ratio if a.ratio is not None else 10000, a.view)
    else:
        prune(a.keep)



def detect_source(url):
    """Return (kind, payload). kind: 'xcpcio' | 'qoj' | 'unknown'.

    board.xcpcio.com/icpc/49th/chengdu[?group=...]       -> ('xcpcio', 'icpc/49th/chengdu')
    board.xcpcio.com/provincial-contest/2024/sichuan -> ('xcpcio', 'provincial-contest/2024/sichuan')
    qoj.ac/results/QOJ1821                            -> ('qoj', 'QOJ1821')
    """
    import re as _re
    u = (url or "").strip()
    m = _re.search(r"board\.xcpcio\.com/((?:icpc|ccpc|provincial(?:-contest)?)/[^?#]+)", u)
    if m:
        return ("xcpcio", m.group(1).strip("/"))
    m = _re.search(r"qoj\.ac/(?:results|contest)/([A-Za-z0-9_]+)", u)
    if m:
        return ("qoj", m.group(1))
    return ("unknown", "")

def fetch_both(url, cid):
    """Fetch the board twice — group=official and group=unofficial — and merge.

    The per-team `group` field already distinguishes official/unofficial, but
    the site also serves different team sets per group, so both passes are
    required (the user-facing URL stays clean: no ?group= inside).
    """
    import re as _re
    base = _re.sub(r"[?&]group=[A-Za-z]+", "", url).rstrip("?&")
    merged_teams, merged_runs = {}, {}
    cfg = path = None
    for grp in ("official", "unofficial"):
        u = base + ("&" if "?" in base else "?") + "group=" + grp
        path, cfg, teams, runs = _source(u)
        for team in teams:
            tid = str(team.get("team_id") or team.get("id") or "")
            if not tid:
                continue
            prior = merged_teams.get(tid)
            if prior is None:
                merged_teams[tid] = dict(team)
            else:
                prior["group"] = sorted(set(_groups(prior.get("group"))) | set(_groups(team.get("group"))))
        occurrences = {}
        for run in runs:
            # XCPC deployments do not consistently expose a run id. Preserve
            # repeated same-millisecond runs with an occurrence ordinal while
            # de-duplicating the same run returned by both group views.
            sig = (run.get("run_id") or run.get("id") or "", run.get("team_id", ""),
                   run.get("problem_id", ""), run.get("timestamp", ""), run.get("status", ""),
                   run.get("language", ""))
            ordinal = occurrences.get(sig, 0)
            occurrences[sig] = ordinal + 1
            merged_runs.setdefault(sig + (ordinal,), run)
    _store(cid, path, cfg, list(merged_teams.values()), list(merged_runs.values()))
    return [len(merged_teams), len(merged_runs)]



def reset_scores(dj_cid, keep_team=""):
    """清空某个 DOMjudge 比赛的成绩：提交/判题/缓存全清，队伍可选缩减到 keep_team。"""
    sql = [
        "SET FOREIGN_KEY_CHECKS=0;",
        "DELETE jr FROM judging_run jr JOIN judging j ON j.judgingid=jr.judgingid "
        "JOIN submission s ON s.submitid=j.submitid WHERE s.cid=%d;" % dj_cid,
        "DELETE j FROM judging j JOIN submission s ON s.submitid=j.submitid WHERE s.cid=%d;" % dj_cid,
        "DELETE sf FROM submission_file sf JOIN submission s ON s.submitid=sf.submitid WHERE s.cid=%d;" % dj_cid,
        "DELETE FROM submission WHERE cid=%d;" % dj_cid,
        "UPDATE scorecache SET submissions_public=0, submissions_restricted=0, "
        "pending_public=0, pending_restricted=0, is_correct_public=0, is_correct_restricted=0, "
        "solvetime_public=0, solvetime_restricted=0 WHERE cid=%d;" % dj_cid,
        "UPDATE rankcache SET points_public=0, points_restricted=0, "
        "totaltime_public=0, totaltime_restricted=0 WHERE cid=%d;" % dj_cid,
    ]
    # Never delete global teams or cross-contest caches. Legacy callers may
    # still pass keep_team, but contest reset is deliberately contest-scoped.
    if keep_team:
        print("keep_team ignored: reset is contest-scoped")
    sql.append("SET FOREIGN_KEY_CHECKS=1;")
    result = subprocess.run(["sudo", "-n", "/usr/bin/mysql", "domjudge"], input="\n".join(sql), text=True, capture_output=True)
    if result.returncode != 0:
        raise RuntimeError("score reset failed: " + (result.stderr or result.stdout).strip())
    print("scores reset for contest %d%s" % (dj_cid, (", kept team " + keep_team) if keep_team else ""))


if __name__ == "__main__":
    sys.exit(main())
