#!/usr/bin/env python3
"""Assign DOMjudge team categories from the xcpcio official list.

QOJ standings stay the single source of truth for scores; xcpcio only says
which teams are in group=official.  categoryid 2 = official, 4 = unofficial.
"""
import json
import os
import subprocess
import sys

CFG = "/etc/qojmirror/config.json"
OFF = "/var/lib/qojconsole/official.json"
MYCNF = "/opt/qojjudge/.my.cnf"


def norm(s):
    s = (s or "").strip().lower()
    for ch in "()（）[]【】*_-,.· ":
        s = s.replace(ch, "")
    return s


def q(sql):
    out = subprocess.run(["mysql", "--defaults-file=" + MYCNF, "-N", "-B", "domjudge", "-e", sql],
                         capture_output=True, text=True)
    if out.returncode != 0:
        print("mysql error:", out.stderr.strip()[:200])
    return out.stdout


def main():
    cfg = json.load(open(CFG))
    cid = cfg["cid"]
    if not os.path.exists(OFF):
        print("no official.json yet")
        return 0
    data = json.load(open(OFF))
    names = set()
    pairs = set()
    for r in data.get("rows", []):
        if len(r) <= 2:
            continue
        org = (r[1] or "").split("\n")[-1].strip()
        team = (r[2] or "").strip()
        if not team:
            continue
        # QOJ 的队伍名是「学校 + 队名」拼起来的，xcpcio 里分成两列，
        # 所以把常见的拼接形式都登记一遍，再和 QOJ 的队伍名做整串比对。
        pairs.add(norm(org) + "|" + norm(team))
        for cand in (team, org + team, org + " " + team, team + org,
                     team + " " + org, org + "-" + team, org + "_" + team,
                     team + "(" + org + ")", team + "(" + org + ")"):
            n = norm(cand)
            if n:
                names.add(n)
    print("official name variants:", len(names))

    teams = [line.split("\t") for line in q(
        "SELECT teamid, name FROM team").strip().split("\n") if line]
    off_ids, unoff_ids = [], []
    for tid, name in teams:
        n = norm(name)
        hit = n in names
        if not hit:
            # qoj keeps "org - team - members"; compare the org+team part
            parts = [x.strip() for x in name.split(" - ")]
            cands = [n]
            if len(parts) >= 2:
                cands += [norm(parts[0] + parts[1]), norm(parts[0] + " " + parts[1])]
            if len(parts) >= 2:
                # exact (school, team) match: works even for one-character names
                if norm(parts[0]) + "|" + norm(parts[1]) in pairs:
                    hit = True
            for c in cands:
                if hit or not c:
                    continue
                for k in names:
                    if len(k) >= 3 and (c.startswith(k) or k.startswith(c) or k in c):
                        hit = True
                        break
        (off_ids if hit else unoff_ids).append(tid)

    def upd(ids, cat):
        if not ids:
            return
        q("UPDATE team SET categoryid=%d WHERE teamid IN (%s)" % (cat, ",".join(ids)))

    upd(off_ids, 3)
    upd(unoff_ids, 4)
    print("official:", len(off_ids), "unofficial:", len(unoff_ids))

    subprocess.run(["curl", "-s", "-o", "/dev/null",
                    "-u", "admin:KcUZrQeWM5V4Izkd",
                    "-H", "X-Requested-With: XMLHttpRequest",
                    "-d", "cid=%d" % cid,
                    "http://localhost/jury/refresh-cache"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
