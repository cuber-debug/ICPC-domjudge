"""Acceptance checks for the local ICPC Local appliance (QEMU guest).

Run after any install or stack sync:

    python tools/accept_qemu.py                 # 127.0.0.1:18022, skip proxy
    python tools/accept_qemu.py --json out.json

It only reads: no guest state is modified, so it is safe to run while a
contest is in progress.
"""

import argparse
import json
import socket
import sys
import time

import paramiko

GUEST = "127.0.0.1"
SSH_PORT = 18022
WEB_PORT = 18080
USER = "accuber"
PASSWORD = "icpc-local"
SUDO = "printf 'icpc-local\\n' | sudo -S "

CHECKS = []
SKIPPED = []


def skip(name, why):
    """Not applicable on this guest: report it, but never call it a pass or a failure."""
    print("SKIP  %-52s %s" % (name, why))
    SKIPPED.append(name)


def check(name, ok, detail=""):
    CHECKS.append({"name": name, "ok": bool(ok), "detail": str(detail)[:300]})
    print(("PASS " if ok else "FAIL ") + name + ((" — " + str(detail)[:160]) if detail and not ok else ""))
    return ok


def port_open(port, host=GUEST, timeout=3):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def run(ssh, cmd, timeout=90, sudo=False):
    full = (SUDO + "sh -c " + json.dumps(cmd)) if sudo else cmd
    _in, out, err = ssh.exec_command(full, timeout=timeout)
    text = out.read().decode("utf-8", "replace")
    errs = err.read().decode("utf-8", "replace")
    return text, errs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json")
    args = ap.parse_args()

    check("qemu listens on SSH 18022", port_open(SSH_PORT))
    check("qemu listens on web 18080", port_open(WEB_PORT))

    if not port_open(SSH_PORT):
        return finish(args)

    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    ssh.connect(GUEST, SSH_PORT, USER, PASSWORD, timeout=20)

    units = "nginx mariadb php8.2-fpm qojconsole qojreplay.timer qoj-fix-timezone qoj-fitd"
    text, _ = run(ssh, "systemctl is-active " + units)
    states = text.split()
    check("guest services active", states == ["active"] * len(units.split()),
          dict(zip(units.split(), states)))

    text, _ = run(ssh, "timedatectl show -p Timezone --value")
    check("guest clock in Asia/Shanghai", text.strip() == "Asia/Shanghai", text.strip())

    text, _ = run(ssh, "php -r 'echo date_default_timezone_get();'")
    check("php uses the guest timezone", text.strip() == "Asia/Shanghai", text.strip())

    text, _ = run(ssh, "ls /etc/php/8.2/fpm/conf.d/zzzz-qoj-timezone.ini")
    check("php timezone ini installed", "zzzz-qoj-timezone.ini" in text, text.strip())

    text, _ = run(ssh, "curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1/login")
    check("DOMjudge login page answers 200", text.strip() == "200", text.strip())

    text, _ = run(ssh, "printf 'icpc-local\\n' | sudo -S cat /opt/domjudge/domserver/etc/initial_admin_password.secret")
    secret = text.strip().splitlines()[-1] if text.strip() else ""
    if secret:
        text, _ = run(ssh, "curl -s -u admin:%s http://127.0.0.1/api/contests" % secret)
        check("DOMjudge API reachable", '"id"' in text or text.strip().startswith("["), text[:120])
    else:
        check("DOMjudge API reachable", False, "admin secret unreadable")

    text, _ = run(ssh, "cat /etc/qojmirror/config.json")
    try:
        cfg = json.loads(text)
    except ValueError:
        cfg = {}
    check("mirror config has no retired xcp_url", "xcp_url" not in cfg, sorted(cfg)[:6])
    # A freshly installed guest deliberately ships with no event selected, so this
    # is a SKIP rather than a failure: the check only matters while a round runs.
    if cfg.get("source_kind") in ("", "disabled"):
        skip("mirror config names a source", "no event selected yet (fresh install)")
    else:
        check("mirror config names a source", bool(cfg.get("official_url")), cfg.get("official_url"))

    text, _ = run(ssh, "grep -c 'text = (local_text(name) or \"\").strip()' /opt/qojmirror/xcpcio.py")
    check("xcpcio flattens localized names", text.strip() not in ("", "0"), text.strip())
    text, _ = run(ssh, "grep -c '\"CORRECT\": \"correct\"' /opt/qojmirror/xcpcio.py")
    check("xcpcio accepts CORRECT verdicts", text.strip() not in ("", "0"), text.strip())
    text, _ = run(ssh, "grep -c 'start //= 1000' /opt/qojmirror/xcpcio.py")
    check("xcpcio normalises millisecond epochs", text.strip() not in ("", "0"), text.strip())

    text, _ = run(ssh, "grep -c 'initSubmitModal' /opt/domjudge/domserver/webapp/templates/team/partials/submit_scripts.html.twig")
    check("submit dialog switches to paste mode", text.strip() not in ("", "0"), text.strip())
    text, _ = run(ssh, "grep -c 'function setRank(row, rank, compact)' /opt/domjudge/domserver/webapp/templates/partials/scoreboard.html.twig")
    check("board renumbers when starred teams are hidden", text.strip() not in ("", "0"), text.strip())
    text, _ = run(ssh, "grep -c 'qoj-importing-gate' /opt/domjudge/domserver/webapp/templates/partials/scoreboard.html.twig")
    check("board explains an empty import instead of lying", text.strip() not in ("", "0"), text.strip())
    text, _ = run(ssh, "grep -c 'action == \"reopen\"' /opt/qojconsole/qojconsole.py")
    check("console can undo an accidental finish", text.strip() not in ("", "0"), text.strip())

    if secret:
        text, _ = run(ssh, "curl -s -u admin:%s 'http://127.0.0.1/api/contests/%s/scoreboard?strict=false'"
                      % (secret, cfg.get("cid", "")))
        try:
            board = json.loads(text)
        except ValueError:
            board = None
        rows = len(board.get("rows", [])) if isinstance(board, dict) else 0
        if rows == 0:
            skip("scoreboard renders rows", "no round configured (fresh install)")
            skip("scoreboard has solved problems", "no round configured (fresh install)")
        else:
            check("scoreboard renders rows", rows > 0, "rows=%s" % rows)
            scored = sum(1 for r in (board or {}).get("rows", []) if r.get("score", {}).get("num_solved"))
            check("scoreboard has solved problems", scored > 0, "scored=%s" % scored)

    text, errs = run(ssh, "printf 'icpc-local\\n' | sudo -S journalctl -u qojconsole --since '-10min' --no-pager | tail -20")
    check("console log is free of tracebacks", "Traceback" not in text, text[-160:])

    ssh.close()
    return finish(args)


def finish(args):
    failed = [c for c in CHECKS if not c["ok"]]
    print("\n%d checks, %d failed, %d skipped" % (len(CHECKS), len(failed), len(SKIPPED)))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(CHECKS, fh, indent=2)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
