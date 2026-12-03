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
DJ_CID = int(os.environ.get("DJ_CID", "2"))
DB_PASS = os.environ.get("DJ_DB_PASS")
if not DB_PASS:
    raise RuntimeError("DJ_DB_PASS is required in /etc/qojbridge.env")


def sh(cmd, timeout=1800):
    print("+ " + " ".join(cmd), flush=True)
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    out = (p.stdout or "") + (p.stderr or "")
    print(out[-3000:], flush=True)
    return p.returncode


def reset_contest(cid):
    """Drop every submission / score / problem of the contest so nothing from
    the previous contest leaks into the new one."""
    sql = """
SET FOREIGN_KEY_CHECKS=0;
DELETE jr FROM judging_run jr JOIN judging j ON jr.judgingid=j.judgingid WHERE j.cid={cid};
DELETE FROM judging WHERE cid={cid};
DELETE sf FROM submission_file sf JOIN submission s ON sf.submitid=s.submitid WHERE s.cid={cid};
DELETE FROM submission WHERE cid={cid};
DELETE FROM scorecache WHERE cid={cid};
DELETE FROM rankcache WHERE cid={cid};
DELETE FROM qojmirror_sub WHERE cid={cid};
DELETE FROM qojmirror_state;
DELETE FROM contestproblem WHERE cid={cid};
DELETE FROM problem WHERE probid NOT IN (SELECT probid FROM contestproblem);
SET FOREIGN_KEY_CHECKS=1;
""".format(cid=cid)
    print("--- resetting contest %d ---" % cid, flush=True)
    p = subprocess.run(["mysql", "domjudge", "-e", sql], capture_output=True, text=True)
    if p.returncode != 0:
        p = subprocess.run(["sudo", "-n", "mysql", "domjudge", "-e", sql],
                           capture_output=True, text=True)
    print((p.stdout or "") + (p.stderr or ""), flush=True)
    return p.returncode


def main():
    if len(sys.argv) == 2 and sys.argv[1] == "--prune-stale":
        import pymysql
        with open("/etc/qojmirror/config.json", encoding="utf-8") as f:
            cfg = json.load(f)
        keep_cid = int(cfg.get("cid") or 0)
        if keep_cid <= 0:
            raise RuntimeError("settings has no current DOMjudge contest id")
        conn = pymysql.connect(host="localhost", user="domjudge", password=DB_PASS, database="domjudge")
        try:
            removed = prune_old_qoj_contests(conn, keep_cid)
            conn.commit()
        finally:
            conn.close()
        print("removed %d stale imported QOJ contest(s); kept settings contest %d" % (removed, keep_cid))
        return 0
    qoj_cid = int(sys.argv[1])
    ws = os.path.join(WSROOT, "c%d" % qoj_cid)
    os.makedirs(ws, exist_ok=True)
    reset_contest(DJ_CID)
    rc = sh([PY, os.path.join(BRIDGE, "qojsync"), "init",
             "https://qoj.ac/contest/%d" % qoj_cid, "--dir", ws])
    if rc != 0:
        print("SYNC_FAILED rc=%d" % rc)
        return 1
    code = (
        "import sys, os; sys.path.insert(0, %r); import djimport as D; "
        "D.WS = %r; D.STMT_DIR = os.path.join(%r, 'statements'); "
        "sys.argv = ['djimport']; D.main()" % (BRIDGE, ws, ws)
    )
    rc = sh([PY, "-c", code])
    print("IMPORT_RC=%d" % rc, flush=True)
    if rc == 0:
        cid = fix_times()
        print("contest_id=%s" % cid, flush=True)
        subprocess.run(["/usr/bin/python3", "/opt/qojmirror/mkws.py"],
                       capture_output=True, text=True, timeout=300)
        print("workspace rebuilt", flush=True)
        subprocess.run(["systemctl", "restart", "qojjudge.service"])
        print("qojmirror intentionally remains disabled", flush=True)
        print("services restarted", flush=True)
    return rc


def prune_old_qoj_contests(conn, keep_cid):
    """Remove only stale automatically imported QOJ contests.

    A QOJ switch imports a new contest row. Older versions merely disabled prior
    `qoj:*` rows, which left them selectable in the team contest menu. Manual
    contests never carry that external-id prefix and are deliberately untouched.
    """
    with conn.cursor() as cur:
        cur.execute("SELECT cid FROM contest WHERE externalid LIKE 'qoj:%%' AND cid<>%s", (keep_cid,))
        stale = [int(row[0]) for row in cur.fetchall()]
        for old_cid in stale:
            print("removing stale imported QOJ contest %d" % old_cid, flush=True)
            cur.execute("SET FOREIGN_KEY_CHECKS=0")
            cur.execute("DELETE jr FROM judging_run jr JOIN judging j ON jr.judgingid=j.judgingid WHERE j.cid=%s", (old_cid,))
            cur.execute("DELETE FROM judging WHERE cid=%s", (old_cid,))
            cur.execute("DELETE sf FROM submission_file sf JOIN submission s ON sf.submitid=s.submitid WHERE s.cid=%s", (old_cid,))
            cur.execute("DELETE FROM submission WHERE cid=%s", (old_cid,))
            cur.execute("DELETE FROM scorecache WHERE cid=%s", (old_cid,))
            cur.execute("DELETE FROM rankcache WHERE cid=%s", (old_cid,))
            cur.execute("DELETE FROM qojmirror_sub WHERE cid=%s", (old_cid,))
            cur.execute("DELETE FROM contestteam WHERE cid=%s", (old_cid,))
            cur.execute("DELETE FROM contestproblem WHERE cid=%s", (old_cid,))
            cur.execute("DELETE FROM contest WHERE cid=%s", (old_cid,))
            cur.execute("SET FOREIGN_KEY_CHECKS=1")
    return len(stale)


def fix_times():
    """Apply the configured window to the freshly imported contest and repoint config."""
    import time
    import pymysql
    cfg_path = "/etc/qojmirror/config.json"
    with open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)
    conn = pymysql.connect(host="localhost", user="domjudge", password=DB_PASS, database="domjudge")
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT MAX(cid) FROM contest")
            cid = int(cur.fetchone()[0])
            # drop the placeholder created when the operator saved the id, so the
            # imported contest is the only row for this QOJ id
            try:
                cur.execute("DELETE FROM contest WHERE externalid=%s AND cid<>%s",
                            ("qoj:%d" % int(cfg.get("qoj_cid") or 0), cid))
            except Exception as exc:  # noqa: BLE001
                print("placeholder cleanup skipped:", exc, flush=True)
            cur.execute("UPDATE contest SET enabled=0 WHERE cid<>%s", (cid,))
            cur.execute("UPDATE contest SET public=0 WHERE cid=%s", (cid,))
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
                             ts + dur * 60 + 120, cid))
            else:
                cur.execute("""UPDATE contest SET activatetime=%s, deactivatetime=NULL
                               WHERE cid=%s""", (int(time.time()) - 60, cid))
        removed = prune_old_qoj_contests(conn, cid)
        conn.commit()
    finally:
        conn.close()
    print("removed %d stale imported QOJ contest(s)" % removed, flush=True)
    cfg["cid"] = cid
    cfg["initialized_for"] = cfg.get("qoj_cid")
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    print("config cid -> %s (qoj %s)" % (cid, cfg.get("qoj_cid")), flush=True)
    return cid


if __name__ == "__main__":
    sys.exit(main())
