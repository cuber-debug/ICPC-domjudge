#!/home/accuber/.qojenv/.venv/bin/python
"""Local ICPC console: contest settings (QOJ id / start / interval / register url),
local accounts bound to our DOMjudge team, and help."""
import html
import json
import os
import sqlite3
import subprocess
import sys
import time
import re
from datetime import datetime

import pymysql
import requests
from flask import Flask, jsonify, redirect, request, url_for

CFG_PATH = "/etc/qojmirror/config.json"
ACC_DB = "/var/lib/qojconsole/accounts.db"
SWITCH_LOG = "/var/log/qojswitch.log"
TEAM_ID = int(os.environ.get("DJ_TEAM_ID", "3"))
# Browser-visible DOMjudge URL depends on which side opened the console.  The
# host reaches the relay at :18090 and must use the paired :18080 forward; the
# guest reaches it directly on :8090/:8091 and must use its own web server :80.
# Keep DJ's localhost API endpoint below: it runs inside the guest.
HOST_DOMJUDGE_URL = os.environ.get("PUBLIC_DOMJUDGE_URL", "http://127.0.0.1:18080")
GUEST_DOMJUDGE_URL = os.environ.get("GUEST_DOMJUDGE_URL", "http://127.0.0.1")
PY = "/home/accuber/.qojenv/.venv/bin/python"
def _load_root_env(path="/etc/qojbridge.env"):
    """Load root-only bridge settings; add-on archives never carry secrets."""
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                key, sep, value = line.strip().partition("=")
                if sep and key and key not in os.environ:
                    os.environ[key] = value
    except FileNotFoundError:
        pass


def _read_root_secret(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip().splitlines()[-1].strip()
    except (FileNotFoundError, IndexError):
        return ""


_load_root_env()
DB_PASSWORD = os.environ.get("DJ_DB_PASS", "")
if not DB_PASSWORD:
    raise RuntimeError("DJ_DB_PASS is required in /etc/qojbridge.env")
DJ_API_PASSWORD = os.environ.get("DJ_API_PASS") or _read_root_secret(
    "/opt/domjudge/domserver/etc/initial_admin_password.secret")
if not DJ_API_PASSWORD:
    raise RuntimeError("DOMjudge admin API secret is unavailable")
DB = dict(host="127.0.0.1", user="domjudge", password=DB_PASSWORD,
          database="domjudge", autocommit=True, charset="utf8mb4")
DJ = dict(base="http://localhost/api/v4",
          auth=(os.environ.get("DJ_API_USER", "admin"), DJ_API_PASSWORD))
DEFAULT_CFG = {
    "cid": 0, "qoj_cid": 0, "alias": "QOJ0", "our_team": "",
    "interval": 60, "lang": "cpp", "auto_register": False, "registered": False,
    "register_url": "", "duration_min": 300, "source_kind": "disabled",
}
app = Flask(__name__)

CSS = """
<style>
@media (max-width:820px){header{padding:10px 12px;flex-wrap:wrap;gap:8px}header .nav{width:100%;justify-content:flex-start}header .nav a{padding:0 10px}main{max-width:100%;padding:0 10px;margin:14px auto}.card{padding:14px}table{font-size:13px}th,td{padding:5px 4px}pre{font-size:11px;max-height:260px}button,a.btn{width:100%;text-align:center;box-sizing:border-box}}
body{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;margin:0;background:#f5f6f8;color:#222}
header{background:#2b2d42;color:#fff;padding:14px 22px;font-size:18px;display:flex;align-items:center;justify-content:space-between}
header .brand{font-weight:700;white-space:nowrap}
header .nav{display:flex;align-items:center;justify-content:flex-end;flex-wrap:wrap}
header .nav a{color:#fff;text-decoration:none;padding:0 12px;font-size:15px;opacity:.85}
header .nav a:hover{opacity:1}
header .nav .sep{opacity:.45;font-size:13px;padding:0}
main{max-width:820px;margin:24px auto;padding:0 18px}
.card{background:#fff;border:1px solid #e1e3e8;border-radius:8px;padding:18px 20px;margin-bottom:18px}
label{display:block;margin:12px 0 4px;font-size:13px;color:#555}
input[type=text],input[type=password],input[type=datetime-local],input[type=number],input[type=url]{width:100%;padding:8px;border:1px solid #ccd;border-radius:5px;font-size:14px;box-sizing:border-box}
button{margin-top:16px;background:#2f7d32;color:#fff;border:0;padding:9px 20px;border-radius:5px;font-size:14px;cursor:pointer}
button.gray,.btn.gray{background:#6b7280}button.red{background:#b3261e}button.red.small{padding:3px 10px;font-size:12px;border-radius:4px}
a.btn{display:inline-block;margin-top:16px;background:#2f7d32;color:#fff;border:0;padding:9px 20px;border-radius:5px;font-size:14px;text-decoration:none;cursor:pointer}
a.btn.gray{background:#6b7280}
table{width:100%;border-collapse:collapse;font-size:14px}
th,td{text-align:left;padding:7px 6px;border-bottom:1px solid #eceef2}
.ok{color:#2f7d32;font-weight:600}.err{color:#b3261e;font-weight:600}
code{background:#eef0f4;padding:1px 5px;border-radius:3px}
pre{background:#0f172a;color:#d1e0ff;padding:10px;border-radius:6px;overflow:auto;font-size:12px;max-height:320px}
.hint{color:#666;font-size:13px}
.qojspin{display:inline-block;width:15px;height:15px;border:2px solid #cbd5e1;border-top-color:#2b2d42;border-radius:50%;animation:qojspin .75s linear infinite;vertical-align:-3px;margin-right:8px}
@keyframes qojspin{to{transform:rotate(360deg)}}
#qojmask{position:fixed;inset:0;background:rgba(255,255,255,.86);z-index:9999;display:none;align-items:center;justify-content:center}
#qojmask.show{display:flex}
.qojmask-box{background:#fff;border-radius:10px;padding:22px 28px;font-size:15px;box-shadow:0 8px 30px rgba(0,0,0,.18);color:#2b2d42}
body.qojbusy{overflow:hidden;cursor:progress}
body.qojbusy #qojmask{pointer-events:all}
</style>
"""


def public_domjudge_url():
    """Pick a usable DOMjudge origin for the browser that opened this page."""
    # nginx preserves the original Host in this header.  Direct guest requests
    # have no such header and therefore intentionally use guest port 80.
    forwarded = (request.headers.get("X-Forwarded-Host") or "").lower()
    return HOST_DOMJUDGE_URL if forwarded.endswith(":18090") else GUEST_DOMJUDGE_URL


def product_version():
    """The release this image was built from, so a bug report names its build."""
    try:
        with open("/etc/icpc-version", encoding="utf-8") as _fh:
            return _fh.read().strip() or "dev"
    except OSError:
        return "dev"


def page(title, body):
    # Replace public-link tokens in both the page chrome and route-specific body.
    html = ("<!doctype html><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>%s</title>%s"
            "<header><a class='brand' href='%s'>ICPC 本地控制台</a><span class='ver'>v%s</span>"
            "<span class='nav'>"
            "<a class='navlink' href='__PUBLIC_DOMJUDGE__/team' target='_blank'>回到比赛</a>"
            "</span><style>.nav a.btn{margin-left:16px;margin-top:0;text-decoration:none;display:inline-block}.nav a.navlink{color:#fff;text-decoration:none;font-weight:600;font-size:15px;margin-left:24px}.nav a.btn.green{background:#28a745;color:#fff}.nav a.btn.yellow{background:#e0a800;color:#1a1a1a}a.brand,a.brand:visited{color:#fff;text-decoration:none;font-weight:700;font-size:17px}.ver{color:#c9d1d9;font-size:13px;margin-left:8px;opacity:.85}</style></header>"
            "<main>%s</main>" % (title, CSS, url_for("settings"), product_version(), body))
    return html.replace("__PUBLIC_DOMJUDGE__", public_domjudge_url())



def _ck_state_raw():
    """Return (label, username) describing the saved QOJ cookie."""
    path = "/home/accuber/.qoj/cookies.json"
    if not os.path.exists(path):
        return ("无效（未登录，切换到该账号需重新登录）", None)
    try:
        os.environ["HOME"] = "/home/accuber"
        sys.path.insert(0, "/opt/qojportal")
        import qojapi as Q  # noqa: PLC0415
        import importlib
        importlib.reload(Q)
        s = Q.session()
        r = Q.get(s, "https://qoj.ac/")
        body = getattr(r, "text", "") or ""
        if "/logout" not in body:
            return ("无效（会话已过期，请切换账号重新登录）", None)
        import re as _re
        names = _re.findall(r"/user/profile/([A-Za-z0-9_.\-]+)", body)
        who = names[0] if names else None
        if who:
            return ("有效（当前登录：%s）" % who, who)
        return ("有效", None)
    except Exception:  # noqa: BLE001
        return ("无效（读取 cookie 失败，请切换账号重新登录）", None)



def _team_id():
    """Resolve our DOMjudge team id from config (our_team), creating it if needed."""
    try:
        cfg = load_cfg()
    except Exception:  # noqa: BLE001
        cfg = {}
    name = (cfg.get("our_team") or "accuber").strip() or "accuber"
    conn = db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT teamid FROM team WHERE externalid=%s OR name=%s "
                        "ORDER BY teamid LIMIT 1", (name, name))
            row = cur.fetchone()
            if row:
                return int(row[0])
            cur.execute("INSERT INTO team (externalid, name, display_name, categoryid, "
                        "affilid, enabled, penalty) VALUES (%s, %s, %s, 4, NULL, 1, 0)",
                        (name, name, name))
            conn.commit()
            return int(cur.lastrowid)
    finally:
        conn.close()


def activate_contest(cid):
    """Make `cid` the only contest a team can see.

    DOMjudge resolves "the current contest" as the first enabled contest whose
    window contains now, so a running demo contest shadows the imported one and
    the submit page lists the wrong problem set.  A single-contest machine keeps
    exactly one enabled contest.
    """
    try:
        cid = int(cid)
    except (TypeError, ValueError):
        return 0
    if cid <= 0:
        return 0
    conn = db()
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE contest SET enabled=0 WHERE cid<>%s", (cid,))
            cur.execute("UPDATE contest SET enabled=1 WHERE cid=%s", (cid,))
            disabled = cur.rowcount
        conn.commit()
    finally:
        conn.close()
    try:
        enroll_team_in_current_contest(_team_id(), cid)
    except Exception as exc:  # noqa: BLE001
        print("activate_contest: enroll local team failed: %s" % exc)
    print("activate_contest: enabled cid=%d (touched %d rows)" % (cid, disabled))
    return cid


def enroll_team_in_current_contest(teamid, cid=None):
    """Ensure the bound local team is visible and scored in the current contest."""
    if cid is None:
        try:
            cid = int(load_cfg().get("cid") or 0)
        except Exception:  # noqa: BLE001
            cid = 0
    if not cid:
        return
    conn = db()
    try:
        with conn.cursor() as cur:
            cur.execute("INSERT IGNORE INTO contestteam (cid,teamid) VALUES (%s,%s)",
                        (int(cid), int(teamid)))
            cur.execute("INSERT IGNORE INTO scorecache "
                        "(cid,teamid,probid,submissions_restricted,pending_restricted,solvetime_restricted,"
                        "is_correct_restricted,submissions_public,pending_public,solvetime_public,"
                        "is_correct_public,is_first_to_solve) "
                        "SELECT %s,%s,cp.probid,0,0,0,0,0,0,0,0,0 "
                        "FROM contestproblem cp WHERE cp.cid=%s",
                        (int(cid), int(teamid), int(cid)))
            cur.execute("INSERT IGNORE INTO rankcache "
                        "(cid,teamid,points_restricted,totaltime_restricted,points_public,totaltime_public) "
                        "VALUES (%s,%s,0,0,0,0)", (int(cid), int(teamid)))
        conn.commit()
    finally:
        conn.close()


LEGACY_CFG_KEYS = ("xcp_url",)  # the pre-xcpcio mirror stored its board URL here


def load_cfg():
    cfg = dict(DEFAULT_CFG)
    try:
        with open(CFG_PATH, encoding="utf-8") as f:
            cfg.update(json.load(f) or {})
    except Exception:
        pass
    # Drop keys that no longer mean anything so the next save rewrites a clean
    # file instead of carrying a stale board URL from an earlier contest.
    for _k in LEGACY_CFG_KEYS:
        cfg.pop(_k, None)
    return cfg


def save_cfg(cfg):
    os.makedirs(os.path.dirname(CFG_PATH), exist_ok=True)
    with open(CFG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    # This console runs as root, but qojreplay runs as the desktop user.  A config
    # file left root-owned is unreadable there: the replay then dies with
    # "PermissionError: /etc/qojmirror/config.json" and the board stays empty
    # while the operator sees "队伍名单正在导入中".
    if os.geteuid() == 0:
        try:
            import pwd as _pwd
            _pw = _pwd.getpwnam("accuber")
            os.chown(CFG_PATH, _pw.pw_uid, _pw.pw_gid)
            os.chmod(CFG_PATH, 0o600)
        except Exception:  # noqa: BLE001 - never fail a save over cosmetics
            pass


def db():
    return pymysql.connect(**DB)


def contest_times(cid):
    conn = db()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT starttime, freezetime, endtime FROM contest WHERE cid=%s", (cid,))
            row = cur.fetchone()
    finally:
        conn.close()
    return tuple(datetime.fromtimestamp(int(x)) for x in row if x) if row else None


def recompute_cache(cid):
    """Rebuild scorecache/rankcache after moving times around."""
    try:
        with open("/opt/qojmirror/recompute.sql.tpl", encoding="utf-8") as fh:
            tpl = fh.read()
    except OSError:
        return False
    penalty = 1200
    try:
        conn = db()
        with conn.cursor() as cur:
            cur.execute("SELECT penalty FROM xcp_meta ORDER BY fetched_at DESC LIMIT 1")
            row = cur.fetchone()
        conn.close()
        if row and row[0]:
            penalty = int(row[0])
    except Exception:                                  # noqa: BLE001
        pass
    done = subprocess.run(["sudo", "-n", "/usr/bin/mysql", "domjudge"],
                          input=tpl.format(cid=int(cid), penalty=penalty).encode(),
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
    return done.returncode == 0



def _reset_workspace():
    """Wipe the current round's src and let mkws.py lay the skeletons back down."""
    import shutil

    cfg = load_cfg()
    qoj_cid = cfg.get("qoj_cid")
    if not qoj_cid:
        return
    ws = "/home/accuber/icpc/c%s" % qoj_cid
    src = os.path.join(ws, "src")
    if os.path.isdir(src):
        shutil.rmtree(src, ignore_errors=True)
    subprocess.run([PY, "/opt/qojmirror/mkws.py"], capture_output=True, timeout=600)
    subprocess.run(["chown", "-R", "accuber:accuber", ws], capture_output=True, timeout=120)
    print("workspace reset: %s (skeletons restored)" % src)


def apply_times(cid, when, duration_min):
    ts = int(time.mktime(time.strptime(when, "%Y-%m-%dT%H:%M")))
    freeze = ts + (duration_min - 60) * 60
    end = ts + duration_min * 60
    # `when` is the operator's wall clock, interpreted in the guest's own zone.
    # Activation must never sit in the future: a contest saved while it should
    # already be running would otherwise be reported as "not started yet".
    activate = min(ts - 1800, int(time.time()) - 60)
    conn = db()
    try:
        with conn.cursor() as cur:
            # A seeded board stores absolute submission times, so moving the window
            # without moving them leaves every cell showing the old minute (or the
            # whole length, once a run lands past endtime).
            cur.execute("SELECT starttime FROM contest WHERE cid=%s", (cid,))
            row = cur.fetchone()
            old_start = float(row[0]) if row and row[0] is not None else ts
            delta = ts - old_start
            # unfreezetime moves with the end: a leftover value from an earlier
            # 'end' kept the board showing 'preliminary results - not final'
            # while the contest had been reopened by this very save.
            cur.execute("""UPDATE contest SET starttime=%s, freezetime=%s, endtime=%s,
                           unfreezetime=%s, activatetime=%s, deactivatetime=%s,
                           starttime_string='', freezetime_string='',
                           endtime_string='', unfreezetime_string='',
                           activatetime_string='', deactivatetime_string='',
                           starttime_enabled=1 WHERE cid=%s""",
                        (ts, freeze, end, end, activate, end + 120, cid))
            # The operator's start time wins: the operator's start rebuilds the rows,
            # the rows never drag the window.  Shifting keeps every contest minute
            # intact; rows that would sit in the future are dropped so the replay
            # can release them when their minute arrives.
            # Shifting keeps every contest minute intact, and rows that would now
            # sit in the future are dropped so the replay can release them when
            # their minute actually arrives.
            restarting = False
            if abs(delta) >= 60:
                cur.execute("UPDATE submission SET submittime = submittime + %s "
                            "WHERE cid=%s AND externalid LIKE 'xcp:%%'", (delta, cid))
                cur.execute("UPDATE judging j JOIN submission s ON s.submitid=j.submitid "
                            "SET j.starttime=j.starttime+%s, j.endtime=j.endtime+%s "
                            "WHERE s.cid=%s AND s.externalid LIKE 'xcp:%%'",
                            (delta, delta, cid))
                cur.execute("DELETE j FROM judging j JOIN submission s ON s.submitid=j.submitid "
                            "WHERE s.cid=%s AND s.externalid LIKE 'xcp:%%' "
                            "AND s.submittime > UNIX_TIMESTAMP()", (cid,))
                cur.execute("DELETE FROM submission WHERE cid=%s AND externalid LIKE 'xcp:%%' "
                            "AND submittime > UNIX_TIMESTAMP()", (cid,))
                # A restart is a new round: the mirrored rows above only cover the
                # replayed board, so the team's own attempts have to go too, or the
                # ranking still carries code from the round that just ended.
                cur.execute("DELETE j FROM judging j JOIN submission s "
                            "ON s.submitid=j.submitid WHERE s.cid=%s", (cid,))
                cur.execute("DELETE FROM submission WHERE cid=%s", (cid,))
                cur.execute("DELETE FROM scorecache WHERE cid=%s", (cid,))
                cur.execute("DELETE FROM rankcache WHERE cid=%s", (cid,))
                restarting = True
            elif abs(delta) >= 1:
                cur.execute("UPDATE submission SET submittime=submittime+%s "
                            "WHERE cid=%s AND externalid LIKE 'xcp:%%'", (delta, cid))
                cur.execute("UPDATE judging j JOIN submission s ON s.submitid=j.submitid "
                            "SET j.starttime=j.starttime+%s, j.endtime=j.endtime+%s "
                            "WHERE s.cid=%s AND s.externalid LIKE 'xcp:%%'",
                            (delta, delta, cid))
            # a team's own attempt can never sit before the start line
            cur.execute("UPDATE submission SET submittime=%s WHERE cid=%s AND submittime<%s",
                        (ts, cid, ts))
    finally:
        conn.close()
    if restarting:
        # the operator asked for a fresh round: the code in ~/icpc/c<N>/src belongs
        # to the round that ended, so put the skeletons back
        try:
            _reset_workspace()
        except Exception as exc:  # noqa: BLE001 - a restart must not fail on this
            print("workspace reset failed: %s" % exc)
    if abs(delta) >= 1:
        recompute_cache(cid)
    return (datetime.fromtimestamp(ts), datetime.fromtimestamp(freeze),
            datetime.fromtimestamp(end))


def clear_display(cid):
    """Remove XCPC.io/QOJ mirrored submissions and the scoreboard cache for a contest."""
    conn = db()
    n = 0
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT submitid FROM submission WHERE cid=%s AND "
                        "(externalid LIKE 'qojm:%%' OR externalid LIKE 'xcp:%%')", (cid,))
            ids = [r[0] for r in cur.fetchall()]
            n = len(ids)
            if ids:
                fmt = ",".join(["%s"] * len(ids))
                cur.execute("DELETE FROM judging_run WHERE judgingid IN "
                            "(SELECT judgingid FROM judging WHERE submitid IN (%s))" % fmt, ids)
                cur.execute("DELETE FROM judging WHERE submitid IN (%s)" % fmt, ids)
                cur.execute("DELETE FROM submission_file WHERE submitid IN (%s)" % fmt, ids)
                cur.execute("DELETE FROM submission WHERE submitid IN (%s)" % fmt, ids)
            cur.execute("DELETE FROM scorecache WHERE cid=%s", (cid,))
            cur.execute("DELETE FROM rankcache WHERE cid=%s", (cid,))
            try:
                cur.execute("DELETE FROM qojmirror_sub WHERE cid=%s", (cid,))
                cur.execute("DELETE FROM qojmirror_state")
            except Exception:
                pass
    finally:
        conn.close()
    requests.post("http://localhost/jury/refresh-cache", data={"cid": str(cid)},
                  headers={"X-Requested-With": "XMLHttpRequest"}, timeout=600)
    return n


def submit_log_tail(lines=40):
    """Last lines of the qojjudge bridge log, formatted like switch_log_tail."""
    import re as _re, subprocess as _sp
    try:
        out = _sp.run(["journalctl", "-u", "qojjudge", "--no-pager", "-n", "400",
                       "-o", "short-iso"], capture_output=True, text=True, timeout=15).stdout
    except Exception:
        return ""
    rows = []
    for ln in out.splitlines():
        m = _re.match(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})", ln)
        if not m:
            continue
        msg = ln.split("]: ", 1)[-1] if "]: " in ln else ln[27:].strip()
        msg = _re.sub(r"^\d{2}:\d{2}:\d{2}\s+", "", msg)
        if not msg or msg.startswith("-- "):
            continue
        if not any(k in msg for k in ("submission", "judged", "->", "qoj #")):
            continue
        rows.append("[%s-%s-%s %s:%s:%s] %s" % (m.group(1), m.group(2), m.group(3),
                                                m.group(4), m.group(5), m.group(6), msg))
    return "\n".join(rows[-lines:])


def switch_log_tail(lines=40):
    try:
        stamp = time.strftime("[%Y-%m-%d %H:%M:%S] ", time.localtime(os.stat(SWITCH_LOG).st_mtime))
        with open(SWITCH_LOG, encoding="utf-8", errors="ignore") as f:
            tail = f.readlines()[-lines:]
        return "".join(ln if ln.lstrip().startswith("[") else stamp + ln for ln in tail)
    except Exception:
        return ""


def qoj_user_exists(username):
    """Ask qoj.ac whether this username exists (1=yes, 0=no, None=unknown)."""
    import sys
    os.environ["HOME"] = "/home/accuber"      # qojapi reads ~/.qoj/cookies.json
    sys.path.insert(0, "/opt/qojportal")
    try:
        import qojapi as Q
        s = Q.session()
        r = Q.get(s, "https://qoj.ac/user/profile/%s" % username)
        if "No Such User" in r.text:
            return 0
        if r.status_code == 200:
            return 1
        return None
    except Exception:
        return None


def qoj_session_user():
    """Which QOJ account is the browser session currently logged in as?"""
    import sys
    os.environ["HOME"] = "/home/accuber"
    sys.path.insert(0, "/opt/qojportal")
    try:
        import re
        import qojapi as Q
        s = Q.session()
        r = Q.get(s, "https://qoj.ac/")
        html = r.text
        out_i = html.find("/logout")
        head = html[:out_i] if out_i > 0 else html
        names = re.findall(r'/user/profile/([^"/]+)', head)
        if names:
            return names[-1]
        m = re.search(r'uoj_username\s*=\s*"([^"]+)"', html)
        return m.group(1) if m else None
    except Exception:
        return None


WEAK = {"test12345", "12345678", "123456789", "password", "passw0rd",
        "qwerty123", "abc123456", "111111111", "admin12345", "accuber"}


def strong_pw_error(p, username):
    if len(p) < 10:
        return "密码至少 10 位。"
    if not any(c.isalpha() for c in p):
        return "密码需要包含字母。"
    if not any(c.isdigit() for c in p):
        return "密码需要包含数字。"
    if p.lower() in WEAK or p.lower() == username.lower():
        return "这个密码太弱，换一个。"
    return None


def switch_reset(old_user, new_user, teamid):
    """A new QOJ account takes over the contest: drop the old account's
    submissions for our team and rename the team to the new account."""
    c = db()
    cur = c.cursor()
    try:
        cur.execute("SET FOREIGN_KEY_CHECKS=0")
        for sql in (
            "DELETE jr FROM judging_run jr JOIN judging j ON j.judgingid=jr.judgingid"
            " JOIN submission s ON s.submitid=j.submitid WHERE s.teamid=%s",
            "DELETE j FROM judging j JOIN submission s ON s.submitid=j.submitid WHERE s.teamid=%s",
            "DELETE sf FROM submission_file sf JOIN submission s ON s.submitid=sf.submitid WHERE s.teamid=%s",
            "DELETE FROM submission WHERE teamid=%s",
            "DELETE FROM scorecache WHERE teamid=%s",
            "DELETE FROM rankcache WHERE teamid=%s",
        ):
            cur.execute(sql, (teamid,))
        cur.execute("UPDATE team SET name=%s, display_name=%s WHERE teamid=%s",
                    (new_user, new_user, teamid))
        cur.execute("SET FOREIGN_KEY_CHECKS=1")
        c.commit()
    finally:
        c.close()
    try:
        c = db()
        cur = c.cursor()
        cur.execute("DELETE FROM user WHERE teamid=%s AND username<>%s", (teamid, new_user))
        c.commit()
        c.close()
    except Exception:  # noqa: BLE001
        pass
    try:
        cid = str(load_cfg().get("cid") or "")
        if cid:
            requests.post("http://localhost/jury/refresh-cache", data={"cid": cid},
                          headers={"X-Requested-With": "XMLHttpRequest"},
                          auth=DJ["auth"], timeout=300)
    except Exception:  # noqa: BLE001
        pass


def dj_delete_user(username):
    """Remove a DOMjudge user (API DELETE is unsupported -> SQL)."""
    import subprocess
    sql = "DELETE FROM user WHERE username=%s;" % json.dumps(username)
    r = subprocess.run(["mysql", "domjudge", "-e", sql], capture_output=True, text=True)
    if r.returncode != 0:
        r = subprocess.run(["sudo", "-n", "mysql", "domjudge", "-e", sql],
                           capture_output=True, text=True)
    return r.returncode == 0, (r.stderr or "").strip()[:200]


def dj_create_user(username, name, password):
    teamid = _team_id()
    enroll_team_in_current_contest(teamid)
    body = {"username": username, "name": name or username,
            "password": password, "roles": ["team"], "team_id": str(teamid)}
    r = requests.post(DJ["base"] + "/users", json=body, auth=DJ["auth"], timeout=30)
    if r.status_code < 300:
        return True, r.json().get("id")
    try:
        msg = r.json().get("message", r.text[:200])
    except Exception:
        msg = r.text[:200]
    if "already exists" in msg:
        # DOMjudge has no API to change a password: recreate the account instead
        dj_delete_user(username)
        r2 = requests.post(DJ["base"] + "/users", json=body, auth=DJ["auth"], timeout=30)
        if r2.status_code < 300:
            return True, r2.json().get("id")
        try:
            return False, r2.json().get("message", r2.text[:200])
        except Exception:
            return False, r2.text[:200]
    return False, msg


def acc_conn():
    os.makedirs(os.path.dirname(ACC_DB), exist_ok=True)
    c = sqlite3.connect(ACC_DB)
    c.execute("""CREATE TABLE IF NOT EXISTS accounts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        teamname TEXT NOT NULL,
        pw_hash TEXT NOT NULL,
        dj_userid TEXT,
        created TEXT NOT NULL)""")
    cols = [r[1] for r in c.execute("PRAGMA table_info(accounts)").fetchall()]
    if "dj_userid" not in cols:
        c.execute("ALTER TABLE accounts ADD COLUMN dj_userid TEXT")
        c.commit()
    return c


@app.route("/")
def index():
    return redirect(url_for("settings"))


@app.route("/login")
def public_login():
    """Compatibility for users who open the console's old /login path."""
    return redirect(public_domjudge_url() + "/login")


def register_banner(cfg):
    # banner removed on purpose: virtual registration is handled outside
    return ""

def cached_event_name():
    """Event name already stored by the XCPC.io mirror, if there is one.

    A guest without QOJ cookies cannot read qoj.ac, but the board cache it just
    seeded still carries the official title; using it keeps 'QOJ 1236' out of the
    scoreboard header."""
    try:
        cfg = load_cfg()
        src = (cfg.get("xcp_cid") or cfg.get("source_path") or "").strip()
        if not src:
            return ""
        conn = pymysql.connect(**DB)
        try:
            with conn.cursor() as c:
                c.execute("SELECT name FROM xcp_meta WHERE cid=%s LIMIT 1", (src,))
                row = c.fetchone()
        finally:
            conn.close()
        return (row[0] or "").strip() if row else ""
    except Exception:  # noqa: BLE001
        return ""


def contest_title(qoj_cid):
    """Best-effort real contest name: qoj.ac, then the board cache, then 'QOJ <id>'."""
    name = ""
    try:
        sys.path.insert(0, "/opt/qojportal")
        import qojapi as _q
        _q.COOKIE_FILE = "/home/accuber/.qoj/cookies.json"
        sess = _q.session()
        html = _q.fetch_contest(sess, int(qoj_cid))
        name = (_q.contest_name(html) or "").strip()
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write("contest_title failed: %s\n" % exc)
    if not name:
        name = cached_event_name()
    return name or ("QOJ %d" % int(qoj_cid))


def ensure_placeholder(qoj_cid, name):
    """Create (or reuse) the DOMjudge contest row for a freshly chosen QOJ id."""
    ext = "qoj:%d" % int(qoj_cid)
    conn = pymysql.connect(**DB)
    try:
        with conn.cursor() as c:
            c.execute("SELECT cid FROM contest WHERE externalid=%s LIMIT 1", (ext,))
            row = c.fetchone()
            if not row:
                # A contest seeded by hand (or by an older build) carries the same
                # shortname without the externalid; adopting it keeps "save the same
                # event again" working instead of failing on a duplicate shortname.
                c.execute("SELECT cid FROM contest WHERE shortname=%s LIMIT 1",
                          ("qoj%d" % int(qoj_cid),))
                row = c.fetchone()
                if row:
                    c.execute("UPDATE contest SET externalid=%s WHERE cid=%s", (ext, row[0]))
            if row:
                c.execute("UPDATE contest SET name=%s, shortname=%s, enabled=1, "
                           "open_to_all_teams=0, public=1, "
                          "activatetime=UNIX_TIMESTAMP()-3600, "
                          "deactivatetime=UNIX_TIMESTAMP()+7*86400 WHERE cid=%s",
                          (name, "qoj%d" % int(qoj_cid), row[0]))
                conn.commit()
                return int(row[0])
            c.execute("INSERT INTO contest (externalid, name, shortname, activatetime, "
                      "starttime, freezetime, endtime, deactivatetime, enabled, "
                      "open_to_all_teams, "
                      "starttime_enabled, process_balloons, public, activatetime_string, "
                      "starttime_string, freezetime_string, endtime_string, "
                      "deactivatetime_string, unfreezetime_string) VALUES "
                      "(%s,%s,%s,UNIX_TIMESTAMP()-3600,UNIX_TIMESTAMP()+60,"
                      "UNIX_TIMESTAMP()+3600,UNIX_TIMESTAMP()+7200,"
                      "UNIX_TIMESTAMP()+7*86400,1,0,0,0,1,'','','','','','')",
                      (ext, name, "qoj%d" % int(qoj_cid)))
            cid = c.lastrowid
        conn.commit()
        return int(cid)
    finally:
        conn.close()


def switch_log_card():
    path = "/var/log/qojswitch.log"
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            tail = fh.read()[-4000:]
    except FileNotFoundError:
        tail = ""
    except Exception as exc:  # noqa: BLE001
        tail = "读取日志失败: %s" % exc
    if not tail.strip():
        body = "<p class='hint'>还没有初始化记录。</p>"
    else:
        body = "<pre style='max-height:260px;overflow:auto;font-size:12px'>%s</pre>" % (
            tail.replace("&", "&amp;").replace("<", "&lt;"))
    return "<div class='card'><h3>初始化日志</h3>%s</div>" % body

def _fmt_ts(ts):
    """Local clock for a contest window field, '-' when unset."""
    try:
        ts = int(ts)
    except (TypeError, ValueError):
        return "-"
    if ts <= 0:
        return "-"
    return time.strftime("%m-%d %H:%M", time.localtime(ts))


def _switch_alive():
    """True while a qojswitch.py worker is still importing."""
    try:
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                with open("/proc/%s/cmdline" % pid, "rb") as fh:
                    cmd = fh.read().replace(b"\0", b" ").decode("utf-8", "replace")
            except OSError:
                continue
            if "qojswitch.py" in cmd:
                return True
    except OSError:
        pass
    return False


@app.route("/settings", methods=["GET", "POST"])
def settings():
    cfg = load_cfg()

    def contest_state(cid):
        conn = db()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT starttime, endtime, freezetime FROM contest WHERE cid=%s", (cid,))
                row = cur.fetchone()
        finally:
            conn.close()
        now = time.time()
        if not row:
            return "ended", None
        # End time wins: "结束该比赛" on a contest that has not started yet must
        # still leave it ended, otherwise its start time could never be changed.
        if now >= float(row[1]):
            return "ended", row
        if now < float(row[0]):
            return "upcoming", row
        return "running", row

    if request.method == "POST":
        action = request.form.get("action", "save")
        try:
            phase, _row = contest_state(cfg["cid"])
            if action == "end":
                if phase == "ended":
                    raise ValueError("当前比赛已经结束，可以保存并应用下一场配置。")
                conn = db()
                try:
                    with conn.cursor() as cur:
                        cur.execute("UPDATE contest SET "
                                    "starttime=LEAST(starttime, UNIX_TIMESTAMP()-60), "
                                    "endtime=UNIX_TIMESTAMP(), freezetime=UNIX_TIMESTAMP(), "
                                    "unfreezetime=UNIX_TIMESTAMP(), "
                                    "endtime_string='', freezetime_string='', "
                                    "unfreezetime_string='' WHERE cid=%s", (cfg["cid"],))
                finally:
                    conn.close()
                notice = "当前比赛已结束。现在可以填写下一场的开始时间，并点击保存并应用。"
            elif action == "revive":
                if phase != "ended":
                    raise ValueError("比赛尚未结束，不能开启补题模式。")
                conn = db()
                try:
                    with conn.cursor() as cur:
                        cur.execute("SELECT starttime, endtime FROM contest WHERE cid=%s", (cfg["cid"],))
                        row = cur.fetchone()
                        cur.execute("UPDATE contest SET deactivatetime=UNIX_TIMESTAMP()+7*86400, "
                                    "deactivatetime_string='' WHERE cid=%s", (cfg["cid"],))
                finally:
                    conn.close()
                notice = ("补题模式已开启：比赛时间保持 %s ~ %s 不变；之后提交只出现在 Submissions，不计入榜单。"
                          % (time.strftime("%F %H:%M", time.localtime(int(row[0]))),
                             time.strftime("%F %H:%M", time.localtime(int(row[1])))))
            elif action == "reopen":
                # One misclick on 结束该比赛 must not cost a live round: put the
                # window back exactly as the operator saved it, as long as that
                # window still has time left and no next round started importing.
                if phase != "ended":
                    raise ValueError("比赛尚未结束，不需要恢复计时。")
                if cfg.get("initializing_for") or cfg.get("initialized_for") != cfg.get("qoj_cid"):
                    raise ValueError("下一场已经开始导入，无法撤销结束。")
                start_text = (cfg.get("start") or "").strip()
                if not start_text:
                    raise ValueError("缺少保存过的开始时间，无法恢复计时。")
                dur = int(cfg.get("duration_min") or 300)
                _ts = int(time.mktime(time.strptime(start_text, "%Y-%m-%d %H:%M")))
                _end = _ts + dur * 60
                if _end <= time.time():
                    raise ValueError("按保存的时长，这场比赛已经自然结束，无法恢复计时。")
                _freeze = _ts + (dur - 60) * 60
                _activate = min(_ts - 1800, int(time.time()) - 60)
                conn = db()
                try:
                    with conn.cursor() as cur:
                        cur.execute("UPDATE contest SET starttime=%s, freezetime=%s, endtime=%s, "
                                    "unfreezetime=%s, activatetime=%s, deactivatetime=%s, "
                                    "starttime_string='', freezetime_string='', endtime_string='', "
                                    "unfreezetime_string='', activatetime_string='', "
                                    "deactivatetime_string='' WHERE cid=%s",
                                    (_ts, _freeze, _end, _end, _activate, _end + 120, cfg["cid"]))
                finally:
                    conn.close()
                recompute_cache(cfg["cid"])
                activate_contest(cfg["cid"])
                notice = ("已恢复比赛计时：%s → %s（封榜 %s）。"
                          % (time.strftime("%F %H:%M", time.localtime(_ts)),
                             time.strftime("%F %H:%M", time.localtime(_end)),
                             time.strftime("%F %H:%M", time.localtime(_freeze))))
            elif action == "clear":
                n = clear_display(cfg["cid"])
                notice = "已清空 %d 条镜像提交，榜单与方块已重置。" % n
            else:
                if phase != "ended":
                    raise ValueError("当前比赛尚未结束。请先点击“结束该比赛”，再保存并应用下一场配置。")
                new_cid = int(request.form.get("qoj_cid") or cfg["qoj_cid"])
                cfg["interval"] = min(120, max(30, int(request.form.get("interval") or cfg["interval"])))
                cfg["duration_min"] = int(request.form.get("duration_min") or cfg["duration_min"])
                cfg["register_url"] = (request.form.get("register_url") or cfg["register_url"]).strip()
                _ou = (request.form.get("official_url") or "").strip()
                try:
                    sys.path.insert(0, "/opt/qojmirror")
                    import xcpcio as _x
                    _kind, _path = _x.detect_source(_ou)
                except Exception:
                    _kind, _path = "unknown", ""
                if _kind == "xcpcio" and "group=" not in _ou:
                    cfg["source_group"] = "official"
                else:
                    cfg["source_group"] = ""
                if _kind == "unknown":
                    raise ValueError("榜单链接无法识别：请用 board.xcpcio.com/... 或 qoj.ac/results/QOJxxxx。")
                start_text = (request.form.get("start") or "").strip()
                if not start_text:
                    raise ValueError("请填写下一场比赛的开始时间。")
                st_ts = int(time.mktime(time.strptime(start_text.replace("T", " "), "%Y-%m-%d %H:%M")))
                if st_ts < time.time() + 60:
                    raise ValueError("下一场开始时间必须晚于当前时间 1 分钟以上。")
                cfg["qoj_cid"] = new_cid
                cfg["alias"] = "QOJ%d" % new_cid
                cfg["register_url"] = cfg["register_url"].replace("{qoj_cid}", str(new_cid))
                cfg["official_url"] = _ou
                cfg["source_kind"] = _kind
                cfg["source_path"] = _path
                # XCPC replay cache must never reuse the previous event's key.
                # source_path is the stable contest identity from the XCPC URL.
                cfg["xcp_cid"] = _path if _kind == "xcpcio" else ""
                # A new contest always begins as a live simulation. Carrying the
                # previous event's one-shot reference-board mode across this
                # boundary reveals its final result before the new clock starts.
                cfg["replay_all"] = False
                # Always initialize a distinct placeholder first.  Applying the new
                # window to the old active cid made the old scoreboard 'delayed'.
                # The selected cid is published before the worker starts, so the
                # DOMjudge router cannot choose an old contest during import.
                _ph = ensure_placeholder(new_cid, contest_title(new_cid))
                cfg["cid"] = _ph
                st, fr, en = apply_times(_ph, start_text, cfg["duration_min"])
                cfg["start"] = start_text.replace("T", " ")
                cfg["registered"] = False
                # Starting an import without a QOJ session fails 40 seconds later
                # deep inside qojsync, leaving the operator with an empty board and
                # no obvious cause.  Refuse early, with the one action that fixes it.
                if not os.path.exists("/home/accuber/.qoj/cookies.json"):
                    raise ValueError("还没有绑定 QOJ 账号：请先在上方“先绑定账号”里登录一次 QOJ，"
                                     "再保存比赛配置。")
                cfg["initialized_for"] = 0
                cfg["initializing_for"] = new_cid
                cfg["initializing_since"] = int(time.time())
                cfg.pop("last_init_error", None)
                save_cfg(cfg)
                # Only mirrored rows/caches are cleared. Local submissions stay
                # intact; never run xcpcio reset here because it deletes every
                # submission in the contest.
                n = clear_display(_ph)
                activate_contest(_ph)
                with open(SWITCH_LOG, "w", encoding="utf-8") as f:
                    f.write("initializing QOJ contest %d in DOMjudge contest %d (cleared %d mirrored submissions)\n"
                            % (new_cid, _ph, n))
                subprocess.Popen([PY, "/opt/qojconsole/qojswitch.py", str(new_cid), str(_ph)],
                                 stdout=open(SWITCH_LOG, "a"), stderr=subprocess.STDOUT,
                                 start_new_session=True)
                # qojjudge reads the contest id once, at import time.  Without a
                # restart it keeps judging the previous round (cid 0 on a fresh
                # install), so a brand new submission answers "No testcases set".
                try:
                    subprocess.Popen(["/bin/systemctl", "restart", "qojjudge.service"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     start_new_session=True)
                except Exception as exc:  # noqa: BLE001
                    log("qojjudge restart failed: %s" % exc)
                notice = ("已保存：开始 %s / 封榜 %s / 结束 %s。正在导入 QOJ%d 的题面与 PDF；导入完成前榜单不会混入上一场数据。"
                          % (st, fr, en, new_cid))
        except Exception as exc:  # noqa: BLE001
            notice = "操作失败：%s" % exc
        return redirect(url_for("settings", notice=notice))

    notice = request.args.get("notice", "")
    # An import that died (no qoj.ac cookie, killed worker, reboot) used to leave
    # initializing_for set forever: the console then believes a switch is in
    # flight, refuses to retry, and the operator sees an empty board with no way
    # out.  Clear it once the worker is gone and the switch is clearly stale.
    if cfg.get("initializing_for"):
        _since = int(cfg.get("initializing_since") or 0)
        if not _switch_alive() and (_since and _since + 300 < time.time()):
            cfg.pop("initializing_for", None)
            cfg.pop("initializing_since", None)
            cfg["last_init_error"] = cfg.get("last_init_error") or (
                "上次导入没有留下结果（超过 5 分钟无进展），已解除初始化锁；请检查 qoj.ac 登录后重新保存。")
            cfg["last_init_error_at"] = int(time.time())
            save_cfg(cfg)
    phase, state_row = contest_state(cfg["cid"])
    times = contest_times(cfg["cid"])
    # Read the window straight from the contest row on every render: the operator
    # has to see that a round is still live, not a cached "started" label.
    _now = int(time.time())
    _st = int(float(state_row[0])) if state_row and state_row[0] else 0
    _en = int(float(state_row[1])) if state_row and state_row[1] else 0
    if phase == "upcoming":
        state_text = "比赛即将进行"
        state_hint = "当前比赛尚未开始。若要改为下一场，请先点击“结束该比赛”。"
        _tint, _edge = "#e8f4fd", "#17a2b8"
    elif phase == "running":
        _left = max(0, _en - _now)
        state_text = "比赛正在进行（剩余 %d 分钟）" % (_left // 60)
        state_hint = ("本场还没结束：保存下一场被锁定。要结束本场请点下面的“结束该比赛”；"
                      "误点后可用“撤销结束（恢复计时）”还原。")
        _tint, _edge = "#fff4d6", "#e0a800"
    else:
        state_text = "比赛已结束"
        state_hint = "可以撤销结束、开启补题，或填写下一场配置并保存应用。"
        _tint, _edge = "#fdecea", "#dc3545"
    state_card = (
        "<div class='card' style='background:%s;border-left:8px solid %s;padding:14px 16px'>"
        "<div style='font-size:22px;font-weight:700;margin-bottom:6px'>%s</div>"
        "<div class='hint' style='margin-bottom:6px'>DOMjudge 场次 cid=%s · 开始 %s · 封榜 %s · 结束 %s</div>"
        "<div class='hint'>%s</div></div>"
        % (_tint, _edge, state_text, cfg.get("cid"), _fmt_ts(_st), _fmt_ts(_st + (int(cfg.get("duration_min") or 300) - 60) * 60),
           _fmt_ts(_en), state_hint))
    if cfg.get("last_init_error"):
        state_card += ("<div class='card' style='background:#fdecea;border-left:8px solid #dc3545;"
                       "padding:10px 14px;margin-top:8px'><div class='hint'>上次导入失败：%s</div></div>"
                       % html.escape(cfg["last_init_error"]))
    start_val = "" if phase == "ended" else (cfg.get("start") or "").replace(" ", "T")
    _f = request.form if request.method == "POST" else {}
    _v_cid = _f.get("qoj_cid") or cfg["qoj_cid"]
    _v_start = _f.get("start") if _f else start_val
    _v_off = _f.get("official_url") if _f else cfg.get("official_url", "")
    _v_dur = _f.get("duration_min") or cfg.get("duration_min", 300)
    _init_tail = switch_log_tail()
    def _red(text):
        """Paint the lines that say something failed, so they are not read as noise."""
        marks = ("失败", "错误", "不能", "异常", "超时", "failed", "error", "Error",
                 "Traceback", "Timeout", "refused", "unreachable")
        out = []
        for line in (text or "").splitlines():
            if any(m in line for m in marks):
                out.append("<span style='color:#dc3545;font-weight:600'>%s</span>"
                           % html.escape(line))
            else:
                out.append(html.escape(line))
        return "\n".join(out)

    def _replay_status():
        """Last few replay lines, so a dead replay is visible without journalctl."""
        try:
            out = _sp.run(["journalctl", "-u", "qojreplay", "--no-pager", "-n", "6",
                           "--output", "cat"], capture_output=True, text=True, timeout=10)
            return (out.stdout or "").strip()
        except Exception:  # noqa: BLE001
            return ""

    _replay_tail = _replay_status()
    try:
        _judge_tail = (_sp.run(["journalctl", "-u", "qojjudge", "--no-pager", "-n", "5",
                                "--output", "cat"], capture_output=True, text=True,
                               timeout=10).stdout or "").strip()
    except Exception:  # noqa: BLE001
        _judge_tail = ""
    _init_log_card = ("<div class='card'><h3>初始化日志</h3><pre>%s</pre>%s</div>"
                      % (_red(_init_tail),
                         ("<h4 style='margin-top:1rem'>榜单回放（最近 6 行）</h4><pre>%s</pre>"
                          % _red(_replay_tail)) if _replay_tail else "")
                      + (("<h4 style='margin-top:1rem'>判题（最近 5 行）</h4><pre>%s</pre>"
                          % _red(_judge_tail)) if _judge_tail else "")
                      if _init_tail else
                      "<div class='card'><h3>初始化日志</h3><p class='hint'>还没有初始化记录。</p></div>")
    save_button = ("<button type='submit' name='action' value='save'>保存并应用</button>"
                   if phase == "ended" else
                   "<button type='button' class='gray' aria-disabled='true' "
                   "onclick=\"alert('当前比赛尚未结束，请先点击“结束该比赛”，再保存下一场配置。')\">保存并应用（已锁定）</button>")
    end_button = ("<button type='submit' name='action' value='end' formnovalidate class='red' "
                  "onclick=\"return confirm('结束当前比赛？榜单将停止计时，之后才可保存下一场配置。')\">结束该比赛</button>"
                  if phase != "ended" else "")
    revive_button = ("<button type='submit' name='action' value='revive' class='gray' "
                     "onclick=\"return confirm('开启补题？比赛时间与最终榜单保持不变。')\">比赛已结束？我要补题！</button>"
                     if phase == "ended" else "")
    reopen_button = ("<button type='submit' name='action' value='reopen' formnovalidate class='gray' "
                     "onclick=\"return confirm('恢复比赛计时？仅用于误点了“结束该比赛”、且比赛时长还没走完的情况。')\">撤销结束（恢复计时）</button>"
                     if phase == "ended" else "")
    body = register_banner(cfg) + """<h2>比赛设置</h2>
<div class="card">
%s
<p class="hint">当前 DOMjudge 比赛时间：%s</p>
<form method="post">
<label>QOJ 比赛编号（网址 <code>/contest/4694</code> 里的数字）</label>
<input type="number" name="qoj_cid" value="%s" required>
<label>下一场开始时间（本地时间）</label>
<input type="datetime-local" name="start" value="%s" required>
<label>正式比赛排名链接</label>
<input type="url" name="official_url" value="%s" required placeholder="https://board.xcpcio.com/... 或 https://qoj.ac/results/...">
<label>比赛时长（分钟，封榜提前 60 分钟；结束时间 = 开始时间 + 时长）</label>
<input type="number" name="duration_min" min="60" max="720" step="10" value="%s" required>
%s%s%s%s
</form>
<p class="hint">换比赛时会导入新题面并清空旧回显。</p>
</div>""" % (state_card,
               ("%s → %s（封榜 %s）" % (times[0], times[2], times[1])) if times else "未设置",
               _v_cid, _v_start, _v_off, _v_dur, save_button, end_button, revive_button, reopen_button)
    body += _init_log_card
    _slog = submit_log_tail()
    if _slog:
        body += "<div class='card'><h3>队伍提交情况</h3><pre>%s</pre></div>" % _slog
    _ckl, _ckw = _ck_state()
    _our = (cfg.get("our_team") or "").strip()
    _bound = bool(_ckw) and _ckw == _our
    _expired = (not _bound) and any(k in (_ckl or "") for k in ("过期", "失效", "无效"))
    _mark = ("<b style='color:#28a745;font-size:17px'>✓ 已绑定</b>" if _bound
             else "<b style='color:#dc3545;font-size:17px'>× 未绑定</b>")
    _who = ("当前绑定账号：<b>%s</b>（本次校验：%s）" % (_ckw, html.escape(_ckl or "有效")) if _bound
            else ("<b style='color:#dc3545'>%s</b>。请重新绑定：在打开的窗口里登录 QOJ，登录完成后窗口会自动关掉。"
                  % html.escape(_ckl or "未绑定")
                  if _expired else
                  "先绑定账号：在打开的窗口里登录 QOJ，登录完成后关掉窗口。"))
    _btn = ("<a class='btn' style='background:#f5e6a8;color:#1a1a1a' href='/register'>切换账号</a>"
            if _bound else
            ("<a class='btn red' href='/register'>绑定已过期，重新绑定</a>" if _expired
             else "<a class='btn green' href='/register'>绑定账号</a>"))
    body = ("<div class='card'><h3>绑定账号</h3><p>%s &nbsp; %s</p><p>%s</p></div>" % (_mark, _who, _btn)) + body
    if notice:
        safe_notice = json.dumps(notice, ensure_ascii=False).replace("</", "<\\/")
        body += "<script>window.addEventListener('DOMContentLoaded',function(){alert(%s);history.replaceState(null,'',location.pathname);});</script>" % safe_notice
    return page("比赛设置", body)


@app.route("/api/cookie.json")
def api_cookie():
    """Tell anyone who asks whether the saved QOJ cookie still works."""
    label, who = _ck_state()
    expired = ("过期" in (label or "")) or ("失效" in (label or "")) or ("无效" in (label or ""))
    return jsonify({"ok": bool(who) and not expired, "user": who, "label": label,
                    "checked_at": time.strftime("%Y-%m-%d %H:%M:%S")})


@app.route("/api/first-ac.json")
def api_first_ac():
    """Return authoritative first-AC seconds from the active score cache."""
    try:
        cid = int(load_cfg().get("cid") or 0)
    except (TypeError, ValueError):
        cid = 0
    times = {}
    if cid > 0:
        conn = db()
        try:
            with conn.cursor() as cur:
                cur.execute("""SELECT probid, MIN(solvetime_public)
                               FROM scorecache
                               WHERE cid=%s AND is_correct_public=1
                                 AND solvetime_public>0
                               GROUP BY probid""", (cid,))
                times = {str(probid): int(seconds) for probid, seconds in cur.fetchall()}
        finally:
            conn.close()
    response = jsonify({"cid": cid, "first_ac_seconds": times})
    response.headers["Cache-Control"] = "no-store"
    return response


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
                cur.execute("SELECT team_id FROM xcp_team WHERE groups LIKE '%%unofficial%%'")
                unof = set(str(r[0]) for r in cur.fetchall())
                for teamid, ext in rows:
                    if ext and str(ext)[4:] in unof:
                        teams[str(teamid)] = 1
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001
        print("starred: %s" % exc)
    return jsonify({"teams": teams})


@app.route("/api/pulse.json")
def api_pulse():
    """A cheap token that changes whenever the standings for a contest can move."""
    cid = request.args.get("cid", type=int)
    token = "0-0-0"
    try:
        conn = db()
        try:
            with conn.cursor() as cur:
                if not cid:
                    cur.execute("SELECT cid FROM contest WHERE enabled=1 ORDER BY cid DESC LIMIT 1")
                    got = cur.fetchone()
                    cid = int(got[0]) if got else 0
                if cid:
                    cur.execute("SELECT COUNT(*), COALESCE(MAX(submittime),0) FROM submission WHERE cid=%s", (cid,))
                    n, last = cur.fetchone()
                    cur.execute("SELECT COUNT(*) FROM judging j JOIN submission s ON s.submitid=j.submitid "
                                "WHERE s.cid=%s AND j.result IS NOT NULL", (cid,))
                    judged = cur.fetchone()[0]
                    # A standings digest: a judged transition alone (re-judge,
                    # judge-failed, a verdict that does not move the ranking)
                    # must not reload every open board.  The token only moves
                    # when the mirrored ranking itself changed.
                    cur.execute("SELECT COUNT(*), COALESCE(SUM(points_public),0), "
                                "COALESCE(SUM(totaltime_public),0) "
                                "FROM rankcache WHERE cid=%s", (cid,))
                    teams, points, totaltime = cur.fetchone()
                    token = "%s-%s-%s-%s-%s-%s" % (cid, n, int(last or 0), judged,
                                                   int(teams or 0), int(points or 0))
                    if totaltime is None:
                        totaltime = 0
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001
        print("pulse: %s" % exc)
    return jsonify({"cid": cid, "token": token})


@app.route("/api/medal-bands.json")
def api_medal_bands():
    """Return dynamic official medal bands from current contestteam/rankcache."""
    try:
        cid = int(load_cfg().get("cid") or 0)
    except (TypeError, ValueError):
        cid = 0
    rows = []
    if cid > 0:
        conn = db()
        try:
            with conn.cursor() as cur:
                # Only the official teams that actually submitted something take
                # part; a team that never sent code can neither win nor dilute
                # the 10/20/30% bands.
                cur.execute("""SELECT ct.teamid, COALESCE(rc.points_public, 0),
                                      COALESCE(rc.totaltime_public, 0)
                               FROM contestteam ct
                               JOIN team t ON t.teamid=ct.teamid
                               JOIN team_category tc ON tc.categoryid=t.categoryid
                               LEFT JOIN rankcache rc ON rc.cid=ct.cid AND rc.teamid=ct.teamid
                               WHERE ct.cid=%s
                                 AND (t.categoryid=3 OR tc.name IN ('official','Participants'))
                                 AND EXISTS (SELECT 1 FROM submission s
                                             WHERE s.cid=ct.cid AND s.teamid=ct.teamid
                                               AND s.valid=1)
                               ORDER BY rc.points_public DESC, rc.totaltime_public ASC, ct.teamid ASC""", (cid,))
                rows = [(int(teamid), int(points), int(total))
                        for teamid, points, total in cur.fetchall()]
        finally:
            conn.close()
    total = len(rows)
    gold = -(-total // 10)
    silver = -(-(total * 3) // 10)
    bronze = -(-(total * 6) // 10)
    medals = {}
    # Strict positional bands over the teams that submitted: row 1..ceil(10%) is
    # gold, ..ceil(30%) silver, ..ceil(60%) bronze.  Ties are cut by the printed
    # order, which is what the operator asked for.
    for position, (teamid, _points, _penalty) in enumerate(rows, start=1):
        if position <= gold:
            medals[str(teamid)] = "gold"
        elif position <= silver:
            medals[str(teamid)] = "silver"
        elif position <= bronze:
            medals[str(teamid)] = "bronze"
    response = jsonify({"cid": cid, "official_count": total, "cutoffs": {
        "gold": gold, "silver": silver, "bronze": bronze}, "medals": medals})
    response.headers["Cache-Control"] = "no-store"
    return response


@app.route("/api/official.js")
def official_js():
    cfg = load_cfg()
    url = (cfg.get("official_url") or "").strip()
    payload = json.dumps({"configured": bool(url), "url": url})
    return ("window.__qojOfficial = %s;" % payload), 200, {
        "Content-Type": "application/javascript; charset=utf-8",
        "Cache-Control": "no-store",
    }




@app.route("/api/official.json.js")
def official_board_js():
    try:
        data = json.load(open("/var/lib/qojconsole/official.json", encoding="utf-8"))
    except Exception:
        data = {"head": [], "rows": [], "fetched": 0, "url": ""}
    js = "window.__qojBoard = %s;" % json.dumps(data, ensure_ascii=False)
    return js, 200, {"Content-Type": "application/javascript; charset=utf-8",
                     "Cache-Control": "no-store"}



@app.route("/official")
def official_board():
    cfg = load_cfg()
    url = (cfg.get("official_url") or "").strip()
    if not url:
        body = ("<h2>official 榜单</h2><div class='card'><p class='hint'>"
                "还没有配置正式榜单链接。到 <a href='/settings'>比赛设置</a> 里填一个再回来。</p></div>")
        return page("official 榜单", body)
    try:
        data = json.load(open("/var/lib/qojconsole/official.json", encoding="utf-8"))
    except Exception:
        data = None
    if not data:
        body = ("<h2>official 榜单</h2><div class='card'><p class='hint'>"
                "还没有抓取到数据，后台每 5 分钟抓一次，稍候刷新。</p>"
                "<p class='hint'>来源：%s</p></div>" % url)
        return page("official 榜单", body)
    head = data.get("head") or []
    rows = data.get("rows") or []
    th = "".join("<th>%s</th>" % h.replace("\n", " ") for h in head)
    trs = []
    for r in rows[:800]:
        tds = "".join("<td>%s</td>" % (c or "").replace("\n", " ") for c in r)
        trs.append("<tr>%s</tr>" % tds)
    body = ("<link rel=\"stylesheet\" href=\"__PUBLIC_DOMJUDGE__/css/bootstrap.min.css?v=8.2.3\">"
            "<link rel=\"stylesheet\" href=\"__PUBLIC_DOMJUDGE__/css/fontawesome-all.min.css?v=8.2.3\">"
            "<link rel=\"stylesheet\" href=\"__PUBLIC_DOMJUDGE__/style_domjudge.css?v=8.2.3\">"
            "<div class=\"container-fluid\"><h2>official</h2>"
            "<p class='hint'>来源 <a href='%s' target='_blank'>%s</a>　抓取于 %s　共 %d 队　"
            "<a href='__PUBLIC_DOMJUDGE__/team/scoreboard'>&larr; 回到 QOJ 外榜</a></p>"
            "<div class='card' style='overflow:auto;max-height:78vh'><table class='table table-sm table-striped scoreboard'><thead><tr>%s</tr></thead>"
            "<tbody>%s</tbody></table></div>") % (
        data.get("url"), data.get("url"),
        time.strftime("%F %H:%M", time.localtime(int(data.get("fetched") or 0))),
        len(rows), th, "".join(trs))
    return page("official 榜单", body)



JS_CAPTURE = """
<div id="capstatus" class="hint" style="margin-top:10px">点『切换账号』会打开一个 QOJ 登录窗口：在窗口里登录，登录完成后关掉窗口即可完成绑定。</div>
<div id="qojmask"><div class="qojmask-box"><span class="qojspin"></span><span id="qojmasktext">正在写入账号数据，请稍候…</span><div style="margin-top:14px"><button class="red small" onclick="abortCap()">终止</button></div></div></div>
<div id="capwin" class="hint" style="margin-top:4px;display:none">
<button class="red small" onclick="closeWin()">关闭窗口</button></div>
<script>
var LONG_TIP = '登录完成后会自动完成绑定，窗口会被自动关掉（不用手动关，也不用再点按钮）；窗口可能在当前浏览器背后。';
var FAIL_TIP = '没有完成绑定：窗口被关掉前没捕获到登录，请再点一次按钮重试。';
async function startSwitch(){
  var st = document.getElementById('capstatus');
  try { sessionStorage.removeItem('qojbindmsg'); } catch(e){}
  st.textContent = '正在打开登录窗口…';
  try{
    var r = await fetch('/qojstart');
    var j = await r.json();
    if(!j.ok){ st.innerHTML = j.msg; return; }
    window.__capRid = j.rid;
    countdown(j.rid);
  }catch(e){ st.textContent = '启动失败：' + e; }
}
function maskOn(text){
  document.body.classList.add('qojbusy');
  document.getElementById('qojmasktext').textContent = text || '正在写入账号数据，请稍候…';
  document.getElementById('qojmask').classList.add('show');
}
function maskOff(){
  document.body.classList.remove('qojbusy');
  document.getElementById('qojmask').classList.remove('show');
}
async function abortCap(){
  window.__capAbort = true;
  var st = document.getElementById('capstatus');
  maskOn('正在终止…');
  try{
    await fetch('/qojabort', {method:'POST'});
  }catch(e){}
  maskOff();
  st.textContent = '已终止这次写入。可以重新点『切换账号』再试一次。';
  try { sessionStorage.setItem('qojbindmsg', st.textContent); } catch(e){}
}
async function closeWin(){
  var st = document.getElementById('capstatus');
  maskOn('正在关闭窗口并写入账号数据，请稍候…');
  try{
    var r = await fetch('/qojclose', {method:'POST'});
    var j = await r.json();
    if(j.ok){
      document.getElementById('qojmasktext').textContent = '账号数据写入中，请稍候…';
      if (window.__capRid) { pollCap(window.__capRid); }
      else { maskOff(); st.textContent = j.msg; }
    } else {
      maskOff(); st.textContent = j.msg;
    }
  }catch(e){ maskOff(); st.textContent = '关闭失败：' + e; }
}
async function countdown(rid){
  var st = document.getElementById('capstatus');
  st.innerHTML = '<b>窗口已打开，请在窗口里登录。</b><br>'
    + '输入 QOJ 账号密码并点 Submit 后会自动完成绑定（窗口会被自动关掉，不用手动关、也不用再点按钮）；<br>'
    + '窗口可能在当前浏览器背后。';
  document.getElementById('capwin').style.display = 'block';
  pollCap(rid);
}
async function pollCap(rid){
  var st = document.getElementById('capstatus');
  try{
    var r = await fetch('/api/capture/' + rid);
    var j = await r.json();
    if(j.done){
      maskOff();
      var _m;
      if(j.ok){
        _m = '窗口已关闭，绑定成功：' + j.username;
        st.innerHTML = '窗口已关闭，绑定成功：<b>' + j.username + '</b>';
        try { sessionStorage.setItem('qojbindmsg', _m); } catch(e){}
        setTimeout(function(){ location.reload(); }, 1800);
      } else {
        _m = j.error || FAIL_TIP;
        st.textContent = _m;
        try { sessionStorage.setItem('qojbindmsg', _m); } catch(e){}
        document.getElementById('capwin').style.display = 'none';
      }
      return;
    }
  }catch(e){}
  /* while the window is open, keep the merged tip exactly as rendered */
  if (window.__capAbort) { return; }
  setTimeout(function(){ pollCap(rid); }, 1000);
}
</script>
"""


@app.route("/register", methods=["GET", "POST"])
def register():
    msg = ""
    if request.method == "POST":
        action = request.form.get("action", "add")
        u = (request.form.get("username") or "").strip()
        if action == "delete":
            ok, err = dj_delete_user(u)
            try:
                c = acc_conn()
                c.execute("DELETE FROM accounts WHERE username=?", (u,))
                c.commit()
                c.close()
            except Exception as e:  # noqa: BLE001
                err = err or str(e)
            try:
                if os.path.exists(COOKIE_FILE):
                    os.remove(COOKIE_FILE)
            except Exception:  # noqa: BLE001
                pass
            msg = ("<p class='ok'>已删除账号 <b>%s</b>（DOMjudge 账号与登录 cookie 同步清理）。</p>" % u
                   if ok else "<p class='err'>删除失败：%s</p>" % err)
        else:
            p = request.form.get("password") or ""
            t = (request.form.get("teamname") or "").strip() or u
            if not u or not p:
                msg = "<p class='err'>QOJ 账号和密码都要填。</p>"
            else:
                ok, info = dj_create_user(u, t, p)
                if not ok:
                    msg = "<p class='err'>创建比赛账号失败：%s</p>" % info
                else:
                    import hashlib
                    h = hashlib.sha256((u + ":" + p).encode()).hexdigest()
                    try:
                        c = acc_conn()
                        for row in c.execute("SELECT username FROM accounts").fetchall():
                            if row[0] and row[0] != u:
                                dj_delete_user(row[0])
                        c.execute("DELETE FROM accounts")
                        c.execute("INSERT OR REPLACE INTO accounts(username,teamname,pw_hash,dj_userid,created)"
                                  " VALUES(?,?,?,?,?)",
                                  (u, t, h, str(info), datetime.now().isoformat(timespec="seconds")))
                        c.commit()
                        c.close()
                    except Exception as e:  # noqa: BLE001
                        msg = "<p class='err'>本地记录失败：%s</p>" % e
                    else:
                        msg = ("<p class='ok'>已保存 <b>%s</b>，DOMjudge 里已创建同名账号，"
                               "现在可以用这个账号密码登录 "
                               "<a href='__PUBLIC_DOMJUDGE__/login'>打开比赛登录页</a>。</p>") % u
    c = acc_conn()
    rows = c.execute("SELECT username,teamname,dj_userid,created FROM accounts ORDER BY id").fetchall()
    c.close()
    has_ck = os.path.exists(COOKIE_FILE)
    if not rows:
        try:
            _our = (load_cfg().get("our_team") or "").strip()
        except Exception:  # noqa: BLE001
            _our = ""
        if _our:
            rows = [(_our, _our, "-", "由 qoj.ac 当前登录状态决定")]
    if rows:
        r = rows[0]
        _ck_label, _ck_who = _ck_state()
        if _ck_who and _ck_who != r[0]:
            _ck_label = '有效，但属于 %s（与当前账号不一致，建议切换账号）' % _ck_who
        current = """<div class="card"><h3>当前比赛账号</h3>
<table><tr><th>QOJ 账号</th><th>设置时间</th><th>登录 cookie</th><th>操作</th></tr>
<tr><td><b>%s</b></td><td>%s</td><td>%s</td>
<td><button class="btn gray" onclick="startSwitch()">切换账号</button></td></tr></table>
<p class="hint">抓榜、抓题面、提交评测都用这个账号。切换账号会先清空 cookie，再打开 QOJ 登录页。</p></div>""" % (
            _ck_who or r[0],
            r[3],
            "有效" if _ck_who else _ck_label)
    else:
        current = """<div class="card"><h3>当前比赛账号</h3>
<p class="err">还没有设置比赛账号。</p>
<p>点下面按钮登录 QOJ，账号密码会被自动捕获，并成为本机唯一使用的比赛账号。</p>
<p><button class="btn" onclick="startSwitch()">去 QOJ 登录并设为比赛账号</button></p></div>"""
    js = JS_CAPTURE
    try:
        if _open_capture():  # a login window is open right now: offer the close button
            js = js.replace('id="capwin" class="hint" style="margin-top:4px;display:none"',
                            'id="capwin" class="hint" style="margin-top:4px;display:block"')
    except Exception:  # noqa: BLE001
        pass
    body = """<h2>比赛账号</h2>
<p><a class='btn' style='background:#2b2d42' href='/settings'>&#8592; 返回控制台</a></p>
%s""" % current + js
    return page("比赛账号", body)




def _cap_open_impl(path):
    return open(path, "w", encoding="utf-8")


from contextlib import contextmanager


@contextmanager
def _cap_open(path):
    f = _cap_open_impl(path)
    try:
        yield f
    finally:
        f.close()
        try:
            os.chown(path, 1000, 1000)
        except Exception:  # noqa: BLE001
            pass

def _cap_write(path, data):
    """Write a handshake file and hand it to accuber so the capture daemon can
    rewrite or delete it (the console itself runs as root)."""
    with open(path, "w", encoding="utf-8") as f:
        f.write(data)
    try:
        os.chown(path, 1000, 1000)
    except Exception:  # noqa: BLE001
        pass


CAPDIR = "/home/accuber/.qoj/cap"
CAP_REQ = CAPDIR + "/req.json"
COOKIE_FILE = "/home/accuber/.qoj/cookies.json"


CAP_BUSY = CAPDIR + "/last"   # never deleted: the cooldown must survive the capture finishing
CAP_OPEN = CAPDIR + "/open"   # a login window is open right now
CAP_COOLDOWN = 10
CAP_MAX_OPEN = 5 * 60


def _open_capture():
    """Return the rid of a capture whose window is still open, or None."""
    try:
        with open(CAP_OPEN, encoding="utf-8") as f:
            rid = f.read().strip()
    except OSError:
        return None
    if not rid:
        return None
    if os.path.exists(CAPDIR + "/res.%s.json" % rid):   # already finished
        try:
            os.remove(CAP_OPEN)
        except OSError:
            pass
        return None
    try:
        if time.time() - os.path.getmtime(CAP_OPEN) > CAP_MAX_OPEN:
            os.remove(CAP_OPEN)
            return None
    except OSError:
        return None
    # A capture whose process died (crash, browser killed, OOM) must not block the
    # button for the rest of the window: check the pid before believing the flag.
    try:
        pid = int(open(CAPDIR + "/pid.%s" % rid, encoding="utf-8").read().strip())
    except (OSError, ValueError):
        pid = 0
    if pid:
        try:
            os.kill(pid, 0)
        except OSError:
            try:
                os.remove(CAP_OPEN)
            except OSError:
                pass
            return None
    return rid


def _start_capture():
    """Gate + start one capture. Returns (rid, None) or (None, message)."""
    if _open_capture():
        return None, ("已经有一个登录窗口开着。请先在浏览器里完成登录（或直接关掉那个窗口）再点这里。")
    try:
        left = CAP_COOLDOWN - (time.time() - os.path.getmtime(CAP_BUSY))
    except OSError:
        left = 0
    if left > 0:
        return None, ("刚点过一次，请等 <b>%d</b> 秒后再点。" % int(left + 0.999))
    try:
        with open(CAP_BUSY, "w", encoding="utf-8") as fh:
            fh.write(str(time.time()))
    except OSError:
        pass
    rid = str(int(time.time() * 1000))
    try:
        with open(CAP_OPEN, "w", encoding="utf-8") as f:
            f.write(rid)
    except OSError:
        pass
    # one short-lived process per click: nothing long-running can ever open a window by itself
    env = dict(os.environ)
    env.update({
        "HOME": "/home/accuber",
        "DISPLAY": ":0",
        "XAUTHORITY": "/run/user/1000/gdm/Xauthority",
        "PATH": "/usr/local/bin:/usr/bin:/bin",
    })
    try:
        proc = subprocess.Popen(
            ["sudo", "-u", "accuber", "/home/accuber/.qojenv/.venv/bin/python",
             "/opt/qojcapture/qojcapture.py", "--once", rid],
            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception as e:  # noqa: BLE001
        return None, ("启动失败：%s" % e)
    try:
        _cap_write(CAPDIR + "/pid.%s" % rid, str(proc.pid))
    except OSError:
        pass
    return rid, None


@app.route("/qojabort", methods=["POST"])
def qojabort():
    import json as _j
    import signal as _sig
    rid = ""
    try:
        with open(os.path.join(CAPDIR, "open"), encoding="utf-8") as f:
            rid = f.read().strip()
    except Exception:  # noqa: BLE001
        pass
    if rid:
        try:
            with open(os.path.join(CAPDIR, "pid." + rid), encoding="utf-8") as f:
                pid = int(f.read().strip())
            os.killpg(os.getpgid(pid), _sig.SIGTERM)
        except Exception:  # noqa: BLE001
            pass
        try:
            with open(os.path.join(CAPDIR, "res." + rid + ".json"), "w", encoding="utf-8") as f:
                _j.dump({"ok": False, "status": "aborted",
                         "error": "已终止这次写入"}, f, ensure_ascii=False)
        except Exception:  # noqa: BLE001
            pass
        for name in ("open",):
            try:
                os.remove(os.path.join(CAPDIR, name))
            except Exception:  # noqa: BLE001
                pass
    return jsonify(ok=True, msg="已终止")


@app.route("/qojclose", methods=["POST"])
def qojclose():
    rid = ""
    try:
        with open(CAP_OPEN, encoding="utf-8") as f:
            rid = f.read().strip()
    except OSError:
        rid = ""
    # 1) stop the one-shot capture process for this click
    if rid:
        try:
            pid = int(open(CAPDIR + "/pid.%s" % rid, encoding="utf-8").read().strip())
            import signal
            try:
                os.killpg(pid, signal.SIGTERM)
            except OSError:
                os.kill(pid, signal.SIGTERM)
            time.sleep(0.6)
        except Exception:  # noqa: BLE001
            pass
    # 2) close the qoj.ac tabs/window over CDP
    env = dict(os.environ)
    env.update({"HOME": "/home/accuber", "DISPLAY": ":0",
                "XAUTHORITY": "/run/user/1000/gdm/Xauthority",
                "PATH": "/usr/local/bin:/usr/bin:/bin"})
    try:
        subprocess.run(["sudo", "-u", "accuber", "/home/accuber/.qojenv/.venv/bin/python",
                        "/opt/qojcapture/qojcapture.py", "--close"],
                       env=env, timeout=8, capture_output=True)
    except Exception:  # noqa: BLE001
        pass
    # 3) make sure the polling page stops with a clear result
    if rid and not os.path.exists(CAPDIR + "/res.%s.json" % rid):
        try:
            _path = CAPDIR + "/res.%s.json" % rid
            _ck = "/home/accuber/.qoj/cookies.json"
            _fresh = os.path.exists(_ck) and (time.time() - os.path.getmtime(_ck)) < 900
            with open(_path, "w", encoding="utf-8") as fh:
                json.dump({"ok": False, "status": "closed", "had_session": bool(_fresh)}, fh,
                          ensure_ascii=False)
            os.chown(_path, 1000, 1000)
        except OSError:
            pass
    try:
        os.remove(CAP_OPEN)
    except OSError:
        pass
    return jsonify({"ok": True, "msg": "窗口已关闭"})


@app.route("/qojstart")
def qojstart():
    rid, msg = _start_capture()
    if rid is None:
        return jsonify(ok=False, msg=msg)
    return jsonify(ok=True, rid=rid)

@app.route("/api/capture/<rid>")
def api_capture(rid):
    if not rid.isdigit():
        return jsonify(done=True, ok=False, error="bad id")
    path = CAPDIR + "/res.%s.json" % rid
    if not os.path.exists(path):
        ready = os.path.exists("/tmp/qojcap.ready.%s" % rid)
        return jsonify(done=False, waiting=True, ready=ready)
    try:
        with open(path, encoding="utf-8") as f:
            res = json.load(f)
    except Exception:  # noqa: BLE001
        return jsonify(done=False, waiting=True)
    try:
        with open(CAP_OPEN, encoding="utf-8") as f:
            if f.read().strip() == rid:
                os.remove(CAP_OPEN)
    except OSError:
        pass
    if not res.get("ok"):
        st = res.get("status")
        if st == "closed":
            if res.get("had_session"):
                msg = ("窗口已关闭，但浏览器里仍是之前的登录状态，没有捕获到新的登录。"
                       "下次打开窗口后请先在 qoj.ac 点 Logout 退出登录，再用要绑定的账号登录。")
            else:
                msg = "窗口已关闭，没有捕获到登录。可以重新点按钮再试。"
        elif st == "timeout":
            msg = "超时：15 分钟内没有完成登录，可以重新点按钮再试。"
        else:
            msg = res.get("error", "登录失败")
        return jsonify(done=True, ok=False, error=msg, status=st)
    u = (res.get("username") or "").strip()
    p = res.get("password") or ""
    if not u or not p:
        return jsonify(done=True, ok=False, error="没有捕获到账号密码")
    try:
        _c0 = load_cfg()
        _c0["our_team"] = u
        save_cfg(_c0)
    except Exception:  # noqa: BLE001
        pass
    ok, info = dj_create_user(u, u, p)
    if not ok:
        return jsonify(done=True, ok=False, error="创建比赛账号失败：%s" % info)
    # single slot: the newly captured account replaces whatever was there
    try:
        c = acc_conn()
        for row in c.execute("SELECT username FROM accounts").fetchall():
            if row[0] and row[0] != u:
                dj_delete_user(row[0])
        c.execute("DELETE FROM accounts")
        c.close()
    except Exception:  # noqa: BLE001
        pass
    # Each QOJ account keeps its own DOMjudge team, so switching accounts never
    # destroys anything: the old team and its submissions stay, and switching
    # back just points our_team at them again.
    try:
        cfg = load_cfg()
        cfg["our_team"] = u
        save_cfg(cfg)
    except Exception:  # noqa: BLE001
        pass
    import hashlib
    h = hashlib.sha256((u + ":" + p).encode()).hexdigest()
    try:
        c = acc_conn()
        c.execute("INSERT OR REPLACE INTO accounts(username,teamname,pw_hash,dj_userid,created)"
                  " VALUES(?,?,?,?,?)",
                  (u, u, h, str(info), datetime.now().isoformat(timespec="seconds")))
        c.commit()
        c.close()
    except Exception as e:  # noqa: BLE001
        return jsonify(done=True, ok=False, error="本地记录失败：%s" % e)
    try:
        os.remove(path)
    except OSError:
        pass
    return jsonify(done=True, ok=True, username=u)


HELP = """<h2>帮助：编译与提交</h2>
<div class="card">
<h3>1. 网页提交</h3>
<p>题目卡片 → <b>Submit</b> → 顶部切换 <b>上传文件</b> / <b>粘贴代码</b> → 选语言 → Submit。</p>
<h3>2. VS Code</h3>
<pre>code ~/icpc/wuhan
Ctrl+Shift+B       build / run / submit / rank</pre>
<h3>3. 命令行</h3>
<pre>g++ -std=c++17 -O2 -Wall -Wextra -o a src/A.cpp
./a &lt; input.txt

/usr/local/bin/submit --problem a --language=cpp src/A.cpp
/usr/local/bin/submit --problem b --language=cpp --no-wait src/B.cpp</pre>
<p>语言参数：<code>cpp</code>（C++17）、<code>c</code>、<code>java</code>、<code>py3</code>。</p>
<h3>4. 判题</h3>
<p>所有提交都会转到 qoj.ac 真实判题，10–20 秒后 <b>/team</b> 上出现 AC/WA/TL/ML/RE/CE/PE/OLE 等结果；
<b>Scoreboard</b> 是 QOJ 外榜镜像，<b>Problemset</b> 方块显示全场各题通过/错误分布。</p>
</div>"""


@app.route("/mj.js")
def _mj_js():
    from flask import send_file
    return send_file("/opt/qojportal/mathjax/tex-mml-chtml.js",
                     mimetype="application/javascript")


@app.route("/help")
def help():
    return page("帮助", HELP)


def _prepare_capdir():
    """the handshake files live in a dir owned by accuber so both sides can delete them"""
    try:
        # qojcapture executes as accuber and writes cookies.json beside cap/.
        # The parent may have been created by an older root-run console, so fix
        # ownership for the complete private state directory, not cap/ alone.
        qojdir = os.path.dirname(CAPDIR)
        os.makedirs(qojdir, mode=0o700, exist_ok=True)
        os.chown(qojdir, 1000, 1000)
        os.chmod(qojdir, 0o700)
        os.makedirs(CAPDIR, mode=0o775, exist_ok=True)
        os.chown(CAPDIR, 1000, 1000)
        os.chmod(CAPDIR, 0o775)
    except Exception as e:  # noqa: BLE001
        print("capdir prepare failed:", e, flush=True)


_prepare_capdir()



_CK_CACHE = {"t": 0.0, "v": None}


def _ck_state():
    """Cached wrapper: probing qoj.ac on every page view made the UI take seconds."""
    import time as _t
    now = _t.time()
    if _CK_CACHE["v"] is not None and now - _CK_CACHE["t"] < 30:
        return _CK_CACHE["v"]
    try:
        v = _ck_state_raw()
    except Exception as e:  # noqa: BLE001
        v = ("探测失败：%s" % e, None)
    _CK_CACHE["t"] = now
    _CK_CACHE["v"] = v
    return v


@app.after_request
def _no_store(resp):
    resp.headers["Cache-Control"] = "no-store, must-revalidate"
    resp.headers["Pragma"] = "no-cache"
    if request.path.startswith("/api/"):
        # the board templates fall back to this console when nginx cannot proxy
        # /qoj-json/, which makes the fetch cross-origin.
        resp.headers["Access-Control-Allow-Origin"] = "*"
        resp.headers["Access-Control-Allow-Headers"] = "*"
    return resp




def _dj_env():
    import os as _os
    e = dict(_os.environ)
    e["MYSQL_PWD"] = e.get("DJ_DB_PASS", "")
    return e


def _sql_text(value):
    """Return a UTF-8 SQL expression without raw interpolation."""
    return "CONVERT(UNHEX('%s') USING utf8mb4)" % str(value).encode("utf-8").hex()


@app.route("/api/cli-submit", methods=["POST"])
def cli_submit():
    """Insert a submission for the currently bound team, no password involved."""
    import json as _json
    d = request.get_json(force=True, silent=True) or {}
    letter = str(d.get("problem", "")).strip().upper()
    lang = str(d.get("language", "cpp")).strip()
    code = d.get("code") or ""
    if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,15}", letter) or not code:
        return _json.dumps({"ok": False, "error": "problem and code are required"}), 400
    if not re.fullmatch(r"[A-Za-z0-9_+-]{1,32}", lang):
        return _json.dumps({"ok": False, "error": "invalid language"}), 400
    cfg = load_cfg()
    cid = int(cfg["cid"])
    teamid = _team_id()
    enroll_team_in_current_contest(teamid, cid)
    # compare as bytes: the column collation (utf8mb4_unicode_ci) and the literal
    # collation (utf8mb4_general_ci) differ, and MySQL 8 refuses the mix with 1267.
    sql = ("SELECT cp.probid FROM contestproblem cp WHERE cp.cid=%d AND cp.shortname=BINARY UNHEX('%s') LIMIT 1;"
           % (cid, letter.encode("utf-8").hex()))
    out = subprocess.run(["mysql", "-N", "-B", "domjudge", "-e", sql],
                         capture_output=True, text=True, env=_dj_env())
    probid = (out.stdout or "").strip()
    if not probid.isdigit():
        return _json.dumps({"ok": False, "error": "no problem %s in contest %d" % (letter, cid)}), 404
    hexcode = code.encode("utf-8").hex()
    sql = ("INSERT INTO submission (cid, teamid, probid, langid, submittime, valid) "
           "VALUES (%d,%d,%s,%s,UNIX_TIMESTAMP(),1); "
           "SET @sid = LAST_INSERT_ID(); "
           "INSERT INTO submission_file (submitid, filename, ranknumber, sourcecode) "
           "VALUES (@sid, 'Main.txt', 0, UNHEX('%s')); "
           "SELECT @sid;") % (cid, teamid, probid, _sql_text(lang), hexcode)
    out = subprocess.run(["mysql", "-N", "-B", "domjudge", "-e", sql],
                         capture_output=True, text=True, env=_dj_env())
    sid = (out.stdout or "").strip().splitlines()[-1] if out.stdout.strip() else ""
    if not sid:
        return _json.dumps({"ok": False, "error": (out.stderr or "insert failed").strip()}), 500
    submitid = int(sid)
    return _json.dumps({"ok": True, "submitid": submitid, "probid": probid, "teamid": teamid})


if __name__ == "__main__":
    # Say it out loud once at boot: a dead cookie makes every judging attempt
    # fail, and that used to be visible only in journalctl.
    try:
        _cl, _cw = _ck_state()
        print("cookie: %s" % _cl, flush=True)
    except Exception as _exc:  # noqa: BLE001
        print("cookie: unknown (%s)" % _exc, flush=True)
    app.run(host="127.0.0.1", port=8090, debug=False, threaded=True)
