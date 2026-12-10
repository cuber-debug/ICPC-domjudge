#!/usr/bin/env python
"""Push the repository's stack payload onto a running appliance, then check it.

The image is rebuilt by CI, but the machines that matter during a contest are
already booted: the local QEMU appliance and (sometimes) the VMware one.  This
script is the one-command version of the manual dance - upload, install, lint,
drop the Twig cache, restart the console - plus the two checks that catch a bad
deploy: the settings page must state the live window and the API must still
return rows.

    python tools/sync_stack.py --target qemu
    python tools/sync_stack.py --target vmware --cid 22
    python tools/sync_stack.py --host 10.0.0.5 --port 22 --user accuber --password secret

Credentials default to the appliance accounts; pass --password to override.
"""
import argparse
import os
import sys

PAYLOADS = [
    ("build/stack/overlay/domserver/webapp/templates/partials/scoreboard.html.twig",
     "/opt/domjudge/domserver/webapp/templates/partials/scoreboard.html.twig", "644"),
    ("build/stack/overlay/domserver/webapp/templates/team/submit_modal.html.twig",
     "/opt/domjudge/domserver/webapp/templates/team/submit_modal.html.twig", "644"),
    ("build/stack/overlay/domserver/webapp/templates/team/submit.html.twig",
     "/opt/domjudge/domserver/webapp/templates/team/submit.html.twig", "644"),
    ("build/stack/qojmirror/xcpcio.py", "/opt/qojmirror/xcpcio.py", "644"),
    ("build/stack/qojmirror/qojreplay.py", "/opt/qojmirror/qojreplay.py", "644"),
    ("build/stack/overlay/domserver/webapp/templates/team/partials/submit_scripts.html.twig",
     "/opt/domjudge/domserver/webapp/templates/team/partials/submit_scripts.html.twig", "644"),
    ("build/stack/overlay/domserver/webapp/templates/team/partials/submission_list.html.twig",
     "/opt/domjudge/domserver/webapp/templates/team/partials/submission_list.html.twig", "644"),
    ("build/stack/qojconsole/qojconsole.py", "/opt/qojconsole/qojconsole.py", "644"),
    ("build/stack/qojconsole/qojswitch.py", "/opt/qojconsole/qojswitch.py", "755"),
    # Import hardening (v0.3.4/v0.3.5): the switcher must see the importer's
    # failure and neither side may invent limits or drop problems silently.
    ("build/stack/qojportal/djimport.py", "/opt/qojportal/djimport.py", "755"),
    ("build/stack/qojmirror/mkws.py", "/opt/qojmirror/mkws.py", "755"),
    # CLI helpers and the appliance-only window-fit daemon.
    ("build/stack/usr/local/bin/qojbackup", "/usr/local/bin/qojbackup", "755"),
    ("build/stack/qojfitd/qoj-fitd.py", "/usr/local/lib/qoj-fitd.py", "755"),
    ("build/stack/etc/systemd/system/qoj-fitd.service", "/etc/systemd/system/qoj-fitd.service", "644"),
]

TARGETS = {
    "qemu": dict(host="127.0.0.1", port=18022, password="icpc-local", cid=3, relay=8091),
    "vmware": dict(host="192.168.100.128", port=22, password="201018", cid=22, relay=8091),
}

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def sudo(c, password, inner, timeout=300):
    quoted = "'" + inner.replace("'", "'\\''") + "'"
    _, out, err = c.exec_command("printf '%s\\n' | sudo -S sh -c %s 2>&1" % (password, quoted),
                                 timeout=timeout)
    return out.read().decode("utf-8", "replace") + err.read().decode("utf-8", "replace")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--target", choices=sorted(TARGETS), help="named appliance profile")
    ap.add_argument("--host")
    ap.add_argument("--port", type=int, help="SSH port (default: the target profile, else 22)")
    ap.add_argument("--user", default="accuber")
    ap.add_argument("--password")
    ap.add_argument("--cid", type=int, help="DOMjudge contest id for the API check")
    ap.add_argument("--relay", type=int, default=8091, help="console port on the guest")
    ap.add_argument("--skip-restart", action="store_true", help="upload only, touch no service")
    args = ap.parse_args(argv)

    prof = dict(TARGETS.get(args.target) or {})
    host = args.host or prof.get("host")
    if not host:
        ap.error("give --target or --host")
    password = args.password or prof.get("password") or ""
    cid = args.cid or prof.get("cid")
    relay = args.relay or prof.get("relay") or 8091
    port = args.port or prof.get("port") or 22

    import paramiko

    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(host, port, args.user, password or None, timeout=25)
    sftp = c.open_sftp()
    uploaded = []
    for src, dst, _mode in PAYLOADS:
        path = os.path.join(ROOT, src.replace("/", os.sep))
        if not os.path.exists(path):
            print("skip (missing): %s" % src)
            continue
        data = open(path, "rb").read().replace(b"\r\n", b"\n")
        with sftp.open("/tmp/" + os.path.basename(dst), "w") as fh:
            fh.write(data)
        uploaded.append(("/tmp/" + os.path.basename(dst), dst, _mode, len(data)))
    sftp.close()
    if not uploaded:
        print("nothing to upload")
        return 1
    for _, dst, _mode, size in uploaded:
        print("uploaded %s (%d bytes)" % (dst, size))

    # Installing and dropping the twig cache always happens; only the service
    # restart is optional, so a running contest can pick up template fixes
    # without touching php-fpm.
    inner = " && ".join("install -m %s %s %s" % (m, t, d) for t, d, m, _ in uploaded)
    inner += " && systemctl daemon-reload"
    inner += (" && cd /opt/domjudge/domserver/webapp"
              " && php bin/console lint:twig templates/partials/scoreboard.html.twig"
              " templates/team/submit.html.twig templates/team/submit_modal.html.twig"
              " templates/team/partials/submit_scripts.html.twig"
              " && rm -rf var/cache/prod/twig")
    if not args.skip_restart:
        inner += (" && systemctl restart qojconsole.service && sleep 2"
                  " && systemctl is-active qojconsole.service php8.2-fpm qojjudge")
    out = sudo(c, password, inner + " 2>&1 | tail -8")
    print(out.strip())

    if not args.skip_restart:
        _, o, _ = c.exec_command(
            "curl -s --max-time 20 http://127.0.0.1:%d/settings | "
            "grep -o '比赛[^<]*' | head -3" % relay, timeout=60)
        print("console:", o.read().decode("utf-8", "replace").strip() or "(no answer)")

    if cid:
        _, o, _ = c.exec_command(
            "printf '%s\\n' | sudo -S cat /opt/domjudge/domserver/etc/initial_admin_password.secret "
            "2>/dev/null | tail -1" % password, timeout=60)
        secret = o.read().decode("utf-8", "replace").strip().splitlines()
        admin = secret[-1] if secret else ""
        cmd = ("curl -s --max-time 30 -u admin:%s "
               "'http://127.0.0.1/api/contests/%d/scoreboard?strict=false' | "
               "python3 -c \"import sys,json;r=json.load(sys.stdin)['rows'];"
               "print('rows',len(r),'top',[(x['rank'],x['score']['num_solved']) for x in r[:3]])\""
               % (admin, cid))
        _, o, e = c.exec_command(cmd, timeout=120)
        print("board:", (o.read().decode("utf-8", "replace") or e.read().decode("utf-8", "replace")).strip())
    c.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
