"""Tag every mirrored team from the QOJ contest board (type 2 = starred).

Runs before the scoreboard refresh, so the categories never flip mid-render.
"""

from __future__ import annotations

import os
import subprocess
import sys

os.environ["HOME"] = "/home/accuber"  # root must read accuber cookies
sys.path.insert(0, "/opt/qojmirror")
sys.path.insert(0, "/opt/qojportal")
import qojstand  # noqa: E402

OFFICIAL, UNOFFICIAL = 3, 4


def mysql(sql: str) -> str:
    cfg = "/opt/qojjudge/.my.cnf"
    cmd = ["mysql", f"--defaults-extra-file={cfg}", "-N", "-B", "domjudge", "-e", sql]
    return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.splitlines()


def main() -> int:
    import json

    with open("/etc/qojmirror/config.json", encoding="utf-8") as f:
        cfg = json.load(f)
    qid = int(cfg["qoj_cid"])

    full, _ = qojstand.boards(qid)
    starred = {r["name"] for r in full if r["starred"]}
    official = {r["name"] for r in full if not r["starred"]}
    print(f"board: starred={len(starred)} official={len(official)}")

    rows = [r for r in mysql("SELECT externalid FROM team WHERE externalid LIKE 'qoj:%'") if r.strip()]
    names = [r.split("qoj:", 1)[1] for r in rows if "qoj:" in r]
    hit_s = sum(1 for n in names if n in starred)
    hit_o = sum(1 for n in names if n in official)
    print(f"local teams={len(names)} matched starred={hit_s} official={hit_o}")

    # argv has a size limit: feed the statements through stdin instead of -e
    sql = ["SET autocommit=1;"]
    for target, names_ in ((UNOFFICIAL, starred), (OFFICIAL, official - starred)):
        batch = [n for n in names if n in names_]
        for i in range(0, len(batch), 200):
            chunk = batch[i:i + 200]
            sql.append(
                "UPDATE team SET categoryid=%d WHERE externalid IN (%s);"
                % (target, ",".join("'qoj:%s'" % n.replace("'", "''") for n in chunk))
            )
    with open("/tmp/cats.sql", "w", encoding="utf-8") as f:
        f.write("\n".join(sql) + "\n")
    subprocess.run(["mysql", "--defaults-extra-file=/opt/qojjudge/.my.cnf", "domjudge"],
                   stdin=open("/tmp/cats.sql", "rb"), check=True)
    counts = "\n".join(mysql(
        "SELECT c.categoryid, c.name, COUNT(t.teamid) FROM team_category c "
        "LEFT JOIN team t ON t.categoryid = c.categoryid GROUP BY c.categoryid ORDER BY c.categoryid"
    ))
    print(counts.strip())
    subprocess.run(
        ["curl", "-s", "-o", "/dev/null", "-u", "admin:KcUZrQeWM5V4Izkd",
         "-H", "X-Requested-With: XMLHttpRequest", "-d", f"cid={cfg['cid']}",
         "http://localhost/jury/refresh-cache"],
        check=False,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
