#!/home/accuber/.qojenv/.venv/bin/python
"""Switch DOMjudge to another QOJ contest: reset the contest, sync statements, import."""
import json
import os
import subprocess
import builtins as _builtins
import time as _time
_real_print = _builtins.print


def print(*args, **kwargs):  # noqa: A001 - every line gets a timestamp
    kwargs.setdefault("flush", True)
    _real_print(_time.strftime("[%Y-%m-%d %H:%M:%S]"), *args, **kwargs)


import sys

WSROOT = "/home/accuber/icpc"
PY = "/home/accuber/.qojenv/.venv/bin/python"
BRIDGE = "/opt/qojportal"
DB_PASS = os.environ.get("DJ_DB_PASS")
if not DB_PASS:
    raise RuntimeError("DJ_DB_PASS is required in /etc/qojbridge.env")


def sh(cmd, timeout=1800):
    print("+ " + " ".join(cmd), flush=True)
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    out = (p.stdout or "") + (p.stderr or "")
    print(out[-3000:], flush=True)
    return p.returncode


def record_failure(message):
    """Release the settings lock and expose the exact failed stage."""
    try:
        cfg_path = "/etc/qojmirror/config.json"
        with open(cfg_path, encoding="utf-8") as f:
            cfg = json.load(f)
        cfg.pop("initializing_for", None)
        cfg.pop("initializing_since", None)
        # Keep the last completed contest marked usable.  When switching to a
        # different qoj_cid it no longer matches, while a retry of the same
        # contest must not hide a previously complete board.
        cfg["last_init_error"] = message
        cfg["last_init_error_at"] = int(_time.time())
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2, sort_keys=True)
    except Exception as exc:  # noqa: BLE001
        print("could not record the failure: %s" % exc)


def mark_success(target_cid, qoj_cid):
    cfg_path = "/etc/qojmirror/config.json"
    with open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)
    cfg["cid"] = target_cid
    cfg["initialized_for"] = qoj_cid
    cfg.pop("initializing_for", None)
    cfg.pop("initializing_since", None)
    cfg.pop("last_init_error", None)
    cfg.pop("last_init_error_at", None)
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2, sort_keys=True)


def main():
    if len(sys.argv) != 3:
        raise SystemExit("usage: qojswitch.py <qoj_cid> <domjudge_cid>")
    qoj_cid = int(sys.argv[1])
    target_cid = int(sys.argv[2])
    ws = os.path.join(WSROOT, "c%d" % qoj_cid)
    os.makedirs(ws, exist_ok=True)
    # Settings already clears only mirrored display rows for this exact
    # placeholder.  Do not reset the contest here: that would delete local
    # submissions together with imported data.
    rc = sh([PY, os.path.join(BRIDGE, "qojsync"), "init",
             "https://qoj.ac/contest/%d" % qoj_cid, "--dir", ws])
    if rc != 0:
        print("SYNC_FAILED rc=%d" % rc)
        # Leave a trace the console can show, and drop the "initializing" flag:
        # otherwise one failed import (typically "not logged in to qoj.ac") keeps
        # the console convinced a switch is in flight and saving again never retries.
        record_failure("qojsync init 失败（rc=%d），详见 /var/log/qojswitch.log" % rc)
        return 1
    code = (
        "import sys, os; sys.path.insert(0, %r); import djimport as D; "
        "D.WS = %r; D.STMT_DIR = os.path.join(%r, '.statement-html'); "
        "sys.argv = ['djimport']; raise SystemExit(D.main())" % (BRIDGE, ws, ws)
    )
    rc = sh([PY, "-c", code])
    print("IMPORT_RC=%d" % rc, flush=True)
    if rc != 0:
        record_failure("题面导入不完整（rc=%d），未重建工作区；详见 /var/log/qojswitch.log" % rc)
        return rc
    cid = fix_times(target_cid, qoj_cid)
    print("contest_id=%s" % cid, flush=True)
    rc = sh(["/usr/bin/python3", "/opt/qojmirror/mkws.py"], timeout=300)
    if rc != 0:
        record_failure("工作区重建失败（rc=%d）；详见 /var/log/qojswitch.log" % rc)
        return rc
    print("workspace rebuilt", flush=True)
    rc = sh(["systemctl", "restart", "qojjudge.service"], timeout=120)
    if rc != 0:
        record_failure("qojjudge 重启失败（rc=%d）；详见 /var/log/qojswitch.log" % rc)
        return rc
    mark_success(target_cid, qoj_cid)
    print("qojmirror intentionally remains disabled", flush=True)
    print("services restarted; import marked complete", flush=True)
    return 0



def fix_times(target_cid, qoj_cid):
    """Finalize exactly the Settings placeholder after a successful import.

    Historical QOJ contests are archived rather than deleted, so their data is
    recoverable and manual contests are never touched.
    """
    import time
    import pymysql
    cfg_path = "/etc/qojmirror/config.json"
    with open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)
    conn = pymysql.connect(host="localhost", user="domjudge", password=DB_PASS, database="domjudge")
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT shortname, externalid FROM contest WHERE cid=%s", (target_cid,))
            row = cur.fetchone()
            expected = "qoj%d" % qoj_cid
            if not row or row[0] != expected or row[1] != "qoj:%d" % qoj_cid:
                raise RuntimeError("target contest mismatch: expected %s at cid %d" % (expected, target_cid))
            # Hide only old auto-imported QOJ contests.  Their teams, problems,
            # submissions and scoreboard records are deliberately retained.
            cur.execute("UPDATE contest SET enabled=0, deactivatetime=UNIX_TIMESTAMP() "
                        "WHERE externalid LIKE 'qoj:%%' AND cid<>%s", (target_cid,))
            cur.execute("UPDATE contest SET enabled=1, public=0 WHERE cid=%s", (target_cid,))
            # A contest closed to all teams (open_to_all_teams=0) only shows the
            # teams listed in contestteam.  Without the bound local team /team
            # renders "no active contest", so enroll it as a starred entry.
            our_team = (cfg.get("our_team") or "accuber").strip() or "accuber"
            cur.execute("SELECT teamid FROM team WHERE externalid=%s OR name=%s "
                        "ORDER BY teamid LIMIT 1", (our_team, our_team))
            trow = cur.fetchone()
            if trow:
                teamid = int(trow[0])
            else:
                cur.execute("INSERT INTO team (externalid, name, display_name, categoryid, "
                            "affilid, enabled, penalty) VALUES (%s,%s,%s,4,NULL,1,0)",
                            (our_team, our_team, our_team))
                teamid = int(cur.lastrowid)
            cur.execute("INSERT IGNORE INTO contestteam (cid,teamid) VALUES (%s,%s)",
                        (target_cid, teamid))
            cur.execute("INSERT IGNORE INTO scorecache "
                        "(cid,teamid,probid,submissions_restricted,pending_restricted,"
                        "solvetime_restricted,is_correct_restricted,submissions_public,"
                        "pending_public,solvetime_public,is_correct_public,is_first_to_solve) "
                        "SELECT %s,%s,cp.probid,0,0,0,0,0,0,0,0,0 "
                        "FROM contestproblem cp WHERE cp.cid=%s",
                        (target_cid, teamid, target_cid))
            cur.execute("INSERT IGNORE INTO rankcache "
                        "(cid,teamid,points_restricted,totaltime_restricted,"
                        "points_public,totaltime_public) VALUES (%s,%s,0,0,0,0)",
                        (target_cid, teamid))
            start = (cfg.get("start") or "").strip()
            dur = int(cfg.get("duration_min") or 300)
            if start:
                ts = int(time.mktime(time.strptime(start, "%Y-%m-%d %H:%M")))
                cur.execute("""UPDATE contest SET starttime=%s, freezetime=%s, endtime=%s,
                               activatetime=%s, deactivatetime=%s,
                               starttime_string='', freezetime_string='', endtime_string='',
                               activatetime_string='', deactivatetime_string='',
                               starttime_enabled=1 WHERE cid=%s""",
                            (ts, ts + (dur - 60) * 60, ts + dur * 60, ts - 1800,
                             ts + dur * 60 + 120, target_cid))
            else:
                cur.execute("UPDATE contest SET activatetime=%s, deactivatetime=NULL "
                            "WHERE cid=%s", (int(time.time()) - 60, target_cid))
        conn.commit()
    finally:
        conn.close()
    cfg["cid"] = target_cid
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    print("config cid -> %s (qoj %s); old imported contests archived" % (target_cid, qoj_cid), flush=True)
    return target_cid


if __name__ == "__main__":
    sys.exit(main())
