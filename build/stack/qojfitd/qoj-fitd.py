#!/usr/bin/python3
"""Resize the guest screen to match the viewer window.

QEMU's VNC server cannot push a desktop resize into an Xorg guest on stdvga: the
guest only ever sees the fixed mode list from its EDID, so SetDesktopSize from
the viewer is accepted and then ignored.  The host therefore watches the viewer
window and calls /fit?w=..&h=.. here; we add the mode with gtf and switch to it,
which gives a pixel-exact 1:1 picture in the window and no scaling artefacts.
"""
import re
import subprocess
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs

ENV = {
    "DISPLAY": ":0",
    "XAUTHORITY": "/run/user/1000/gdm/Xauthority",
    "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
}
OUTPUT = "Virtual-1"


def xrr(*args):
    return subprocess.run(["xrandr", *args], env=ENV, capture_output=True,
                          text=True, timeout=20)


def current():
    m = re.search(r"current (\d+) x (\d+)", xrr("--current").stdout or "")
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def mode_name(w, h, rate=60):
    """Name of an existing mode of that size, adding one from gtf when needed."""
    out = xrr("--query").stdout or ""
    for line in out.splitlines():
        m = re.match(r"\s*(\S+)\s+%dx%d\b" % (w, h), line)
        if m:
            return m.group(1), ""
    line = subprocess.run(["gtf", str(w), str(h), str(rate)], env=ENV,
                          capture_output=True, text=True, timeout=20).stdout
    m = re.search(r'Modeline\s+"([^"]+)"\s+(.+)$', line, re.M)
    if not m:
        return None, "gtf could not describe %dx%d" % (w, h)
    name, params = m.group(1), m.group(2)
    xrr("--newmode", name, *params.split())
    xrr("--addmode", OUTPUT, name)
    return name, ""


def fit(w, h):
    if not (640 <= w <= 5120 and 480 <= h <= 2880):
        return "refused %dx%d: outside 640x480 .. 5120x2880" % (w, h), 400
    if current() == (w, h):
        return "already %dx%d" % (w, h), 200
    why = ""
    for rate in (60, 50, 75):
        name, why = mode_name(w, h, rate)
        if not name:
            continue
        res = xrr("--output", OUTPUT, "--mode", name)
        if res.returncode != 0:
            why = (res.stderr or res.stdout).strip()[:200]
            continue
        # mutter re-applies its own monitor config after a moment; only believe the
        # screen when it actually reports the new size.
        for _ in range(6):
            if current() == (w, h):
                return "fitted %dx%d" % (w, h), 200
            time.sleep(0.3)
        why = "mode %s did not stick (screen is %dx%d)" % (name, *current())
    return why or "could not fit %dx%d" % (w, h), 500


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):  # noqa: N802 - name fixed by http.server
        u = urlparse(self.path)
        if u.path == "/health":
            body, code = ("ok %dx%d" % current()), 200
        elif u.path == "/fit":
            q = parse_qs(u.query)
            try:
                w = int(q.get("w", ["0"])[0])
                h = int(q.get("h", ["0"])[0])
            except ValueError:
                body, code = "bad w/h", 400
            else:
                body, code = fit(w, h)
        else:
            body, code = "use /fit?w=..&h=..", 404
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):  # keep the journal readable
        print("%s %s" % (self.address_string(), fmt % args), flush=True)


if __name__ == "__main__":
    HTTPServer(("", 8099), Handler).serve_forever()   # slirp forwards to the guest IP, not to loopback
