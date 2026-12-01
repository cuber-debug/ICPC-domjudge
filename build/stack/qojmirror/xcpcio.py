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
import sys
import time
import urllib.request

import pymysql

DATA = "https://board-data.xcpcio.com/data/%s/%s.json"
DB = dict(host="localhost", user="domjudge", password="swMQPlRu8gA0afLD", database="domjudge")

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
    c = conn()
    try:
        with c.cursor() as cur:
            for ddl in DDL:
                try:
                    cur.execute(ddl)
                except Exception as exc:  # noqa: BLE001
                    print("ddl skipped:", exc)
        c.commit()
    finally:
        c.close()


def get(url):
    with urllib.request.urlopen(url, timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def contest_path(url):
    """https://board.xcpcio.com/icpc/49th/chengdu?x=1 -> icpc/49th/chengdu"""
    body = url.split("://", 1)[-1]
    body = body.split("?", 1)[0].rstrip("/")
    if "/" not in body:
        return body
    return body.split("/", 1)[1]


def fetch(url, cid):
    path = contest_path(url)
    cfg = get(DATA % (path, "config"))
    teams = get(DATA % (path, "team"))
    runs = get(DATA % (path, "run"))

    name = ""
    cn = cfg.get("contest_name") or {}
    texts = cn.get("texts") or {}
    name = texts.get(cn.get("fallback_lang") or "en") or next(iter(texts.values()), "")

    start = int(cfg.get("start_time") or 0)
    end = int(cfg.get("end_time") or 0)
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
                    (cid, t.get("team_id", ""), t.get("name", ""), t.get("organization", ""),
                     ",".join(t.get("group") or [])))
            for r in runs:
                cur.execute(
                    "INSERT INTO xcp_run (cid,team_id,problem,status,lang,ms) "
                    "VALUES (%s,%s,%s,%s,%s,%s)",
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
    ap.add_argument("cmd", choices=["fetch", "show", "board", "prune"])
    ap.add_argument("url", nargs="?")
    ap.add_argument("--cid")
    ap.add_argument("--ratio", type=int)
    ap.add_argument("--keep", type=int, default=2)
    ap.add_argument("--view", default="all", choices=["all", "official", "unofficial"])
    a = ap.parse_args()
    ensure_tables()
    if a.cmd == "fetch":
        fetch(a.url, a.cid)
    elif a.cmd == "show":
        show(a.cid, a.ratio)
    elif a.cmd == "board":
        board(a.cid, a.ratio if a.ratio is not None else 10000, a.view)
    else:
        prune(a.keep)


if __name__ == "__main__":
    sys.exit(main())
