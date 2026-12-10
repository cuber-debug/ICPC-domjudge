import hashlib
import os
import posixpath
import sys

import paramiko

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STACK = os.path.join(ROOT, "build", "stack")
PREFIXES = ("qojconsole", "qojmirror", "qojjudge", "qojportal", "qojfitd", "qojcapture")


def guest_path(rel):
    if rel.startswith("overlay/domserver/"):
        return "/opt/domjudge/domserver/" + rel[len("overlay/domserver/"):]
    if rel.startswith("overlay/"):
        return "/" + rel[len("overlay/"):]
    if rel.startswith("etc/nginx/") and rel.count("/") == 2 and not rel.startswith("etc/nginx/conf.d/"):
        return "/etc/nginx/sites-available/" + rel[len("etc/nginx/"):]
    # qoj-fitd is a libexec daemon, not an /opt package: firstboot installs it
    # to /usr/local/lib so the service's ExecStart path stays stable.
    if rel.startswith("qojfitd/"):
        return "/usr/local/lib/" + rel[len("qojfitd/"):]
    if rel.startswith(PREFIXES):
        return "/opt/" + rel
    if rel.startswith("etc/") or rel.startswith("usr/"):
        return "/" + rel
    return None


targets = {}
for base, _dirs, files in os.walk(STACK):
    for name in files:
        full = os.path.join(base, name)
        rel = os.path.relpath(full, STACK).replace(os.sep, "/")
        if "__pycache__" in rel or rel.endswith(".pyc"):
            continue
        gp = guest_path(rel)
        if not gp:
            continue
        with open(full, "rb") as fh:
            data = fh.read().replace(b"\r\n", b"\n")
        targets[gp] = hashlib.sha256(data).hexdigest()

host = sys.argv[1] if len(sys.argv) > 1 else "192.168.100.128"
password = sys.argv[2] if len(sys.argv) > 2 else "201018"
client = paramiko.SSHClient()
client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
client.connect(host, 22, "accuber", password, timeout=25)
sftp = client.open_sftp()

missing, differ, same = [], [], 0
for path, want in sorted(targets.items()):
    try:
        with sftp.open(path, "rb") as fh:
            got = hashlib.sha256(fh.read().replace(b"\r\n", b"\n")).hexdigest()
    except IOError:
        missing.append(path)
        continue
    if got != want:
        differ.append(path)
    else:
        same += 1
sftp.close()
client.close()

print("checked=%d identical=%d" % (len(targets), same))
print("MISSING (%d):" % len(missing))
for p in missing:
    print("  " + p)
print("DIFFERENT (%d):" % len(differ))
for p in differ:
    print("  " + p)
