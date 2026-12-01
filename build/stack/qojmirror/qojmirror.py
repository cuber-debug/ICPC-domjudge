#!/home/accuber/.qojenv/.venv/bin/python
"""qojmirror - mirror QOJ standings into a local DOMjudge contest.

Modes:
  sync        one pass: ensure teams, insert synthetic submissions (progressively
              according to the local contest clock), refresh scoreboard cache
  loop        run sync every <interval> seconds
  status      print current state
  set-start   configure contest start time (and DOMjudge contest timestamps)
"""
import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import time
import uuid

import pymysql
import requests

sys.path.insert(0, "/opt/qojportal")
import qojapi as Q

CFG_PATH = "/etc/qojmirror/config.json"
DEFAULT_CFG = {
    "cid": 2,
    "qoj_cid": 4694,
    "alias": "QOJ4694",
    "our_team": "qoj:accubers",
    "interval": 60,
    "lang": "cpp",
    "auto_register": False,
    "registered": False,
    "register_url": "https://qoj.ac/contest/{qoj_cid}/virtual/register",
}
DB = dict(host="127.0.0.1", user="domjudge",
          password=os.environ.get("DJ_DB_PASS", "swMQPlRu8gA0afLD"),
          database="domjudge", autocommit=True, charset="utf8mb4")
ADMIN = ("admin", os.environ.get("DJ_ADMIN_PASS", "KcUZrQeWM5V4Izkd"))
BASE = "http://localhost"

SOLVED_RE = re.compile(r"^\+\s*(\d*)\s+(\d+):(\d{2})$")
FAILED_RE = re.compile(r"^-(\d*)\s*(\d+):(\d{2})$")
FAILED_ONLY_RE = re.compile(r"^-(\d*)$")


def log(msg):
    print("%s %s" % (datetime.datetime.now().strftime("%H:%M:%S"), msg), flush=True)


# ----------------------------------------------------------------- config
def load_cfg():
    cfg = dict(DEFAULT_CFG)
    try:
        with open(CFG_PATH) as f:
            cfg.update(json.load(f))
    except FileNotFoundError:
        pass
    return cfg


def save_cfg(cfg):
    os.makedirs(os.path.dirname(CFG_PATH), exist_ok=True)
    tmp = CFG_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    os.replace(tmp, CFG_PATH)


def db():
    return pymysql.connect(**DB)


# ----------------------------------------------------------------- parsing
def parse_cell(text):
    t = (text or "").strip()
    if not t or t == "-":
        return None
    t = t.replace("*", "").strip()
    m = SOLVED_RE.match(t)
    if m:
        return {"solved": True, "wrong": int(m.group(1) or 0),
                "min": int(m.group(2)) * 60 + int(m.group(3))}
    m = FAILED_RE.match(t)
    if m:
        return {"solved": False, "wrong": int(m.group(1) or 0),
                "min": int(m.group(2)) * 60 + int(m.group(3))}
    m = FAILED_ONLY_RE.match(t)
    if m:
        return {"solved": False, "wrong": int(m.group(1) or 0), "min": None}
    return None


def fetch_standings(cfg):
    s = Q.session()
    html = Q.standings_table(s, cfg["alias"])
    if Q.is_challenge(html):
        raise RuntimeError("cloudflare challenge on standings page")
    header, rows = Q.standings_rows(html)
    if not rows:
        raise RuntimeError("no standings rows parsed")
    letters = []
    for cell in header[2:]:
        tok = cell.split()[0] if cell.split() else ""
        if len(tok) == 1 and tok.isalpha():
            letters.append(tok)
    teams = []
    for row in rows:
        # two board layouts are supported:
        #   UOJ   : rank | name            | A..M | solved | penalty | dirt
        #   PC2   : rank | "<place>\n<org>" | team | A..M | solved | penalty | dirt
        name_i, cell_i = 1, 2
        if len(row) >= 3 and re.match(r"^\d+\s*\n", (row[1] or "").strip() + "\n"):
            name_i, cell_i = 2, 3
        if len(row) < cell_i + len(letters):
            continue
        raw_name = (row[name_i] or "").strip().split("\n")[0].strip()
        if not raw_name:
            continue
        name = raw_name
        if name_i == 2:
            _org = (row[1] or "").split("\n")
            org = _org[-1].strip() if len(_org) > 1 else ""
            if org and not raw_name.startswith(org):
                name = (org + " " + raw_name).strip()
        cells = {}
        for i, letter in enumerate(letters):
            cell = parse_cell(row[cell_i + i])
            if cell:
                cells[letter] = cell
        if not cells:
            continue
        teams.append({"name": name, "rank": row[0], "cells": cells,
                      "solved": row[-3] if len(row) >= 3 else "",
                      "penalty": row[-2] if len(row) >= 2 else ""})
    return letters, teams


# ----------------------------------------------------------------- database
def ensure_tables(conn):
    """Best effort: the domjudge user has no CREATE privilege, tables are
    created by install_mirror.sh as root."""
    try:
        _ensure_tables(conn)
    except Exception:  # noqa: BLE001
        pass


def _ensure_tables(conn):
    with conn.cursor() as cur:
        cur.execute("""CREATE TABLE IF NOT EXISTS qojmirror_sub (
            cid INT NOT NULL, teamid INT NOT NULL, probid INT NOT NULL,
            idx INT NOT NULL, submitid INT NULL,
            PRIMARY KEY (cid, teamid, probid, idx)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""")
        cur.execute("""CREATE TABLE IF NOT EXISTS qojmirror_state (
            k VARCHAR(64) PRIMARY KEY, v TEXT
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""")


def contest_row(conn, cid):
    with conn.cursor() as cur:
        cur.execute("""SELECT starttime, freezetime, endtime, shortname, name
                       FROM contest WHERE cid=%s""", (cid,))
        return cur.fetchone()


def problem_map(conn, cid):
    with conn.cursor() as cur:
        cur.execute("SELECT probid, shortname FROM contestproblem WHERE cid=%s", (cid,))
        return {sn: pid for pid, sn in cur.fetchall() if sn}


def ensure_team(conn, ext, name):
    with conn.cursor() as cur:
        cur.execute("SELECT teamid FROM team WHERE externalid=%s", (ext,))
        row = cur.fetchone()
        if row:
            cur.execute("""UPDATE team SET name=%s, display_name=%s, categoryid=4,
                           enabled=1 WHERE teamid=%s""", (name, name, row[0]))
            return row[0]
        cur.execute("""INSERT INTO team (externalid, name, display_name, categoryid,
                       affilid, enabled, penalty) VALUES (%s,%s,%s,4,NULL,1,20)""",
                    (ext, name, name))
        return cur.lastrowid


def ensure_problem_stat_row(conn, cid, teamid, probid):
    with conn.cursor() as cur:
        cur.execute("""INSERT IGNORE INTO scorecache
                       (cid, teamid, probid, submissions_restricted, pending_restricted,
                        solvetime_restricted, is_correct_restricted, submissions_public,
                        pending_public, solvetime_public, is_correct_public, is_first_to_solve)
                       VALUES (%s,%s,%s,0,0,0,0,0,0,0,0,0)""", (cid, teamid, probid))


def insert_submission(conn, cid, teamid, probid, letter, lang, ts, result, tag):
    with conn.cursor() as cur:
        cur.execute("""INSERT IGNORE INTO submission
                       (cid, teamid, userid, probid, langid, submittime, valid, externalid)
                       VALUES (%s,%s,NULL,%s,%s,%s,1,%s)""",
                    (cid, teamid, probid, lang, ts, tag))
        if cur.rowcount == 0:      # already mirrored by an earlier pass
            cur.execute("SELECT submitid FROM submission WHERE cid=%s AND externalid=%s",
                        (cid, tag))
            row = cur.fetchone()
            return row[0] if row else None
        sid = cur.lastrowid
        cur.execute("""INSERT INTO submission_file (submitid, sourcecode, filename, ranknumber)
                       VALUES (%s,%s,%s,1)""",
                    (sid, b"/* mirrored from qoj.ac - source not available */",
                     "%s.cpp" % letter))
        cur.execute("""INSERT INTO judging
                       (cid, submitid, starttime, endtime, result, verified, valid,
                        judge_completely, uuid)
                       VALUES (%s,%s,%s,%s,%s,0,1,1,%s)""",
                    (cid, sid, ts, ts, result, str(uuid.uuid4())))
        return sid


def cell_events(cell, duration_min):
    """Return list of (minute, result) for one standings cell."""
    events = []
    if cell["solved"]:
        t = cell["min"] or 1
        k = cell["wrong"]
        for i in range(k):
            minute = max(1, t - 4 * (k - i))
            events.append((minute, "wrong-answer"))
        events.append((t, "correct"))
    else:
        k = cell["wrong"]
        t = cell["min"]
        if t is None or t <= 0:
            t = min(duration_min, 60 * max(1, k))
        for i in range(k):
            minute = int(round((i + 1) * t / max(1, k)))
            events.append((max(1, min(duration_min, minute)), "wrong-answer"))
    return events


# ------------------------------------------------------------- scoreboard
def refresh_cache(cid):
    s = requests.Session()
    r = s.get(BASE + "/login", timeout=20)
    m = re.search(r'name="_csrf_token"[^>]*value="([^"]+)"', r.text)
    if not m:
        raise RuntimeError("cannot get login csrf token")
    s.post(BASE + "/login",
           data={"_csrf_token": m.group(1), "_username": ADMIN[0], "_password": ADMIN[1]},
           timeout=20)
    t0 = time.time()
    r = s.post(BASE + "/jury/refresh-cache", data={"cid": str(cid)},
               headers={"X-Requested-With": "XMLHttpRequest"}, timeout=600)
    if r.status_code != 200 or "completed" not in r.text:
        raise RuntimeError("refresh failed: %s %s" % (r.status_code, r.text[:200]))
    return time.time() - t0


# -------------------------------------------------------------------- sync
def our_teamid(conn, cfg):
    """Resolve OUR team without ever creating a duplicate."""
    name = cfg["our_team"].split(":")[-1]
    with conn.cursor() as cur:
        cur.execute("SELECT teamid FROM team WHERE externalid=%s OR name=%s ORDER BY teamid LIMIT 1",
                    (cfg["our_team"], name))
        row = cur.fetchone()
    return row[0] if row else None


UNFREEZE_ON_END = True


def unfreeze_if_over(conn, cid):
    """Once endtime has passed, drop the freeze so the board shows the final result."""
    if not UNFREEZE_ON_END:
        return 0
    with conn.cursor() as cur:
        cur.execute("SELECT endtime, unfreezetime FROM contest WHERE cid=%s", (cid,))
        row = cur.fetchone()
        if not row or row[0] is None:
            return 0
        end = int(float(row[0]))
        un = int(float(row[1])) if row[1] else 0
        if int(time.time()) > end and un < end:
            cur.execute("UPDATE contest SET unfreezetime=%s, unfreezetime_string='' WHERE cid=%s",
                        (end, cid))
            conn.commit()
            return 1
    return 0


def prune_foreign_teams(conn, cid, keep_teamids):
    """Drop teams that belong to some earlier contest so the scoreboard only
    lists the teams of the contest currently mirrored."""
    if not keep_teamids:
        return 0
    with conn.cursor() as cur:
        cur.execute("SET FOREIGN_KEY_CHECKS=0")
        cur.execute("""DELETE rc FROM rankcache rc
                       WHERE rc.cid=%s AND rc.teamid NOT IN %s""",
                    (cid, tuple(keep_teamids)))
        cur.execute("""DELETE sc FROM scorecache sc
                       WHERE sc.cid=%s AND sc.teamid NOT IN %s""",
                    (cid, tuple(keep_teamids)))
        cur.execute("""DELETE u FROM user u
                       WHERE u.teamid IS NOT NULL AND u.teamid NOT IN %s
                         AND u.username NOT IN ('admin','judgehost','demo','accuber')""",
                    (tuple(keep_teamids),))
        cur.execute("""DELETE t FROM team t
                       WHERE t.teamid NOT IN %s
                         AND t.teamid NOT IN
                             (SELECT DISTINCT teamid FROM submission WHERE cid=%s)""",
                    (tuple(keep_teamids), cid))
        n = cur.rowcount
        cur.execute("SET FOREIGN_KEY_CHECKS=1")
    conn.commit()
    return n


def sync(cfg, verbose=True):
    conn = db()
    try:
        ensure_tables(conn)
        row = contest_row(conn, cfg["cid"])
        if not row:
            raise RuntimeError("contest %s not found" % cfg["cid"])
        start, freeze, end = int(row[0]), int(row[1]), int(row[2])
        duration_min = max(1, (end - start) // 60)
        now_min = (time.time() - start) / 60.0

        letters, teams = fetch_standings(cfg)
        pmap = problem_map(conn, cfg["cid"])
        missing = [l for l in letters if l not in pmap]
        if missing:
            raise RuntimeError("no local problem for letters %s" % missing)

        _now = [t["name"] for t in teams if not t["name"].startswith("$DEFAULT_")]
        with conn.cursor() as _c:
            if _now:
                _c.execute(
                    "DELETE q FROM qojmirror_sub q JOIN team t ON t.teamid=q.teamid "
                    "WHERE t.name NOT IN (%s)" % ",".join(["%s"] * len(_now)), _now)

        inserted = 0
        skipped = 0
        with conn.cursor() as cur:
            cur.execute("SELECT teamid, probid, idx FROM qojmirror_sub WHERE cid=%s",
                        (cfg["cid"],))
            seen = set(cur.fetchall())

        # SANE_BOARD: the mirror uses the contest board as the only truth.
        import qojstand as _qs
        _off = set()
        try:
            _off = {r["name"] for r in _qs.rows(int(cfg["qoj_cid"])) if not r["starred"]}
        except Exception as _exc:
            print("official set unavailable:", _exc)

        for t in teams:
            if t["name"].startswith("$DEFAULT_"):
                continue
            ext = "qoj:" + t["name"]
            if ext == cfg["our_team"]:
                continue
            teamid = ensure_team(conn, ext, t["name"])
            _hit = t["name"] in _off
            _cat = 3 if _hit else 4
            with conn.cursor() as _c:
                _c.execute("UPDATE team SET categoryid=%s WHERE teamid=%s", (_cat, teamid))
            t["teamid"] = teamid
            for letter, cell in t["cells"].items():
                probid = pmap[letter]
                events = cell_events(cell, duration_min)
                for idx, (minute, result) in enumerate(events):
                    if minute > now_min:
                        skipped += 1
                        continue
                    key = (teamid, probid, idx)
                    if key in seen:
                        continue
                    ensure_problem_stat_row(conn, cfg["cid"], teamid, probid)
                    ts = start + minute * 60 + idx
                    sid = insert_submission(conn, cfg["cid"], teamid, probid,
                                            letter, cfg["lang"], ts, result,
                                            "qojm:%d:%d:%d" % (teamid, probid, idx))
                    with conn.cursor() as cur:
                        cur.execute("""INSERT IGNORE INTO qojmirror_sub
                                       (cid, teamid, probid, idx, submitid)
                                       VALUES (%s,%s,%s,%s,%s)""",
                                    (cfg["cid"], teamid, probid, idx, sid))
                    inserted += 1
        keep = {t["teamid"] for t in teams if t.get("teamid")}
        ours = our_teamid(conn, cfg)
        if ours:
            keep.add(ours)
        _ours = our_teamid(conn, cfg)
        if _ours:
            keep = set(keep) | {_ours}

        # SAFETY: never prune when the parsed board looks broken/empty

        if len(keep) < 5:

            pruned = 0

        else:

            unfreeze_if_over(conn, cfg["cid"])
            pruned = prune_foreign_teams(conn, cfg["cid"], keep)
        # tag BEFORE recomputing the scoreboard, otherwise every refresh shows
        # the intermediate "all unofficial" board for a few seconds.
        try:
                pass
        except Exception as exc:  # noqa: BLE001
            log("apply_cats (pre-refresh) failed: %r" % (exc,))
        took = refresh_cache(cfg["cid"])
#         # 每轮同步后立刻重新打 official/unofficial 标签，避免刷新时
        # 先看到 unofficial、几分钟后才翻成 official。
        try:
            pass  # apply_cats disabled
        except Exception as exc:  # noqa: BLE001
            log("apply_cats failed: %r" % (exc,))
        if verbose:
            log("sync: %d teams, %d submissions inserted, %d not yet due, "
                "%d stale teams pruned, refresh %.2fs"
                % (len(teams), inserted, skipped, pruned, took))
        return inserted
    finally:
        conn.close()


def cmd_status(cfg):
    conn = db()
    try:
        row = contest_row(conn, cfg["cid"])
        start, freeze, end = int(row[0]), int(row[1]), int(row[2])
        fmt = lambda x: datetime.datetime.fromtimestamp(x).strftime("%Y-%m-%d %H:%M:%S")
        now_min = (time.time() - start) / 60.0
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM qojmirror_sub WHERE cid=%s", (cfg["cid"],))
            nsub = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM team WHERE externalid LIKE 'qoj:%%'")
            nteam = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*), SUM(points_restricted) FROM rankcache WHERE cid=%s",
                        (cfg["cid"],))
            nrc, pts = cur.fetchone()
        print("contest   cid=%s %s" % (cfg["cid"], row[4]))
        print("start     %s" % fmt(start))
        print("freeze    %s  (+%d min)" % (fmt(freeze), (freeze - start) // 60))
        print("end       %s" % fmt(end))
        print("now       contest minute %.1f" % now_min)
        print("mirror    %d teams, %d synthetic submissions" % (nteam, nsub))
        print("rankcache %d rows, %s points total" % (nrc, pts))
        print("registered=%s auto_register=%s" % (cfg["registered"], cfg["auto_register"]))
    finally:
        conn.close()


def cmd_set_start(cfg, when, duration_min, auto_register):
    ts = int(time.mktime(time.strptime(when, "%Y-%m-%d %H:%M")))
    freeze = ts + (duration_min - 60) * 60
    end = ts + duration_min * 60
    conn = db()
    try:
        with conn.cursor() as cur:
            cur.execute("""UPDATE contest SET starttime=%s, freezetime=%s, endtime=%s,
                           activatetime=%s, deactivatetime=NULL,
                           starttime_string='', freezetime_string='',
                           endtime_string='', activatetime_string='',
                           starttime_enabled=1 WHERE cid=%s""",
                        (ts, freeze, end, ts - 1800, cfg["cid"]))
        cfg["start"] = when
        cfg["duration_min"] = duration_min
        cfg["auto_register"] = auto_register
        cfg["registered"] = False
        save_cfg(cfg)
        print("start    %s" % when)
        print("freeze   %s" % datetime.datetime.fromtimestamp(freeze).strftime("%Y-%m-%d %H:%M"))
        print("end      %s" % datetime.datetime.fromtimestamp(end).strftime("%Y-%m-%d %H:%M"))
        print("auto_register=%s" % auto_register)
    finally:
        conn.close()


def rebuild_ws(tag):
    """(Re)build ~/icpc/<contest> + 使用手册 as soon as the contest really starts."""
    try:
        r = subprocess.run(["/usr/bin/python3", "/opt/qojmirror/mkws.py"],
                           capture_output=True, text=True, timeout=300)
        out = (r.stdout or "").strip().replace("\n", " | ")
        log("workspace %s: rc=%s %s" % (tag, r.returncode, out[:400]))
        if r.returncode != 0:
            log("workspace error: %s" % (r.stderr or "")[-400:])
    except Exception as exc:  # noqa: BLE001
        log("workspace rebuild failed: %s" % exc)


def cmd_register(cfg, dry_run=False):
    s = Q.session()
    url = cfg["register_url"].format(qoj_cid=cfg["qoj_cid"])
    r = Q.get(s, url)
    if r.status_code != 200:
        raise RuntimeError("register page %s" % r.status_code)
    m = re.search(r'name="_token"\s+value="([^"]+)"', r.text)
    if not m:
        raise RuntimeError("no _token on register page")
    if dry_run:
        log("register dry-run: page ok, token found, NOT posting")
        return False
    r = s.post(url, data={"_token": m.group(1), "submit-register_vp": "register_vp"},
               allow_redirects=True, timeout=60)
    ok = r.status_code == 200 and "virtual" in r.text.lower()
    log("register: HTTP %s, url=%s, ok=%s" % (r.status_code, r.url, ok))
    if ok:
        cfg["registered"] = True
        save_cfg(cfg)
        rebuild_ws("after-register")
    return ok


def cmd_reset(cfg):
    conn = db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT submitid FROM qojmirror_sub WHERE cid=%s", (cfg["cid"],))
            ids = [r[0] for r in cur.fetchall()]
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                ph = ",".join(["%s"] * len(chunk))
                cur.execute("DELETE FROM judging WHERE submitid IN (%s)" % ph, chunk)
                cur.execute("DELETE FROM submission_file WHERE submitid IN (%s)" % ph, chunk)
                cur.execute("DELETE FROM submission WHERE submitid IN (%s)" % ph, chunk)
            cur.execute("DELETE FROM qojmirror_sub WHERE cid=%s", (cfg["cid"],))
            cur.execute("DELETE FROM scorecache WHERE cid=%s", (cfg["cid"],))
            cur.execute("DELETE FROM rankcache WHERE cid=%s", (cfg["cid"],))
            cur.execute("DELETE FROM team WHERE externalid LIKE 'qoj:%%' AND externalid <> %s",
                        (cfg["our_team"],))
        log("reset: removed %d synthetic submissions" % len(ids))
        refresh_cache(cfg["cid"])
        cfg["registered"] = False
        save_cfg(cfg)
    finally:
        conn.close()


def should_register(cfg, now=None):
    """True when the virtual registration is due: start <= now < start+1h."""
    if not cfg.get("auto_register") or cfg.get("registered"):
        return False
    start = cfg.get("start")
    if not start:
        return False
    now = time.time() if now is None else now
    try:
        ts = int(time.mktime(time.strptime(start, "%Y-%m-%d %H:%M")))
    except ValueError:
        return False
    return ts <= now < ts + 3600


def loop(cfg):
    while True:
        try:
            if should_register(cfg):
                log("registering virtual participation on qoj.ac ...")
                try:
                    cmd_register(cfg)
                except Exception as exc:  # noqa: BLE001
                    log("register failed: %s" % exc)
            sync(cfg)
        except Exception as exc:  # noqa: BLE001
            log("sync error: %s" % exc)
        time.sleep(cfg["interval"])


def main():
    ap = argparse.ArgumentParser(prog="qojmirror")
    ap.add_argument("cmd", nargs="?", default="status",
                    choices=["sync", "loop", "status", "set-start", "register", "reset"])
    ap.add_argument("rest", nargs="*", help="set-start: 'YYYY-MM-DD HH:MM'")
    ap.add_argument("--start", help="local start time, e.g. '2026-11-29 13:40'")
    ap.add_argument("--duration", type=int, default=300, help="minutes, default 300")
    ap.add_argument("--auto-register", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    cfg = load_cfg()
    if args.cmd == "sync":
        sync(cfg)
    elif args.cmd == "loop":
        loop(cfg)
    elif args.cmd == "status":
        cmd_status(cfg)
    elif args.cmd == "set-start":
        when = args.start or " ".join(args.rest).strip()
        if not when:
            ap.error("--start is required")
        cmd_set_start(cfg, when, args.duration, args.auto_register)
    elif args.cmd == "register":
        cmd_register(cfg, dry_run=args.dry_run)
    elif args.cmd == "reset":
        cmd_reset(cfg)


if __name__ == "__main__":
    main()
