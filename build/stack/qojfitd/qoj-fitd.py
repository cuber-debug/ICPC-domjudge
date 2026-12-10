#!/usr/bin/python3
"""Resize the guest screen to match the viewer window.

QEMU's VNC server cannot push a desktop resize into an Xorg guest on stdvga: the
guest only ever sees the fixed mode list from its EDID, so SetDesktopSize from
the viewer is accepted and then ignored.  The host therefore watches the viewer
window and calls /fit?w=..&h=.. here; we add the mode with gtf and switch to it,
which gives a pixel-exact 1:1 picture in the window and no scaling artefacts.

VMware owns the same problem from the other side: with "stretch guest" on it
up-scales a 1280x800 framebuffer to the window and everything looks soft.  The
same endpoint fixes it once the view-mode watcher points at the VMware guest, so
the size that worked last is remembered and re-applied when the daemon starts
after a reboot.
"""
import os
import re
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

ENV = {
    "DISPLAY": ":0",
    "XAUTHORITY": "/run/user/1000/gdm/Xauthority",
    "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
}
DEFAULT_OUTPUT = "Virtual-1"
STATE = "/var/lib/qoj-fitd/last"


def output_name():
    """Whatever xrandr calls the screen: Virtual-1 on VMware, "default" on vesa."""
    out = xrr("--query").stdout or ""
    primary = None
    first = None
    for line in out.splitlines():
        m = re.match(r"^(\S+) connected\b(.*)$", line)
        if not m:
            continue
        if first is None:
            first = m.group(1)
        if " primary" in m.group(2):
            primary = m.group(1)
            break
    return primary or first or DEFAULT_OUTPUT


def xrr(*args):
    return subprocess.run(["xrandr", *args], env=ENV, capture_output=True,
                          text=True, timeout=20)


def current():
    m = re.search(r"current (\d+) x (\d+)", xrr("--current").stdout or "")
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def remember(w, h):
    """The last fitted size, so a reboot comes back pixel-exact."""
    try:
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        with open(STATE, "w", encoding="ascii") as f:
            f.write("%d %d\n" % (w, h))
    except OSError:
        pass


def remembered():
    try:
        with open(STATE, encoding="ascii") as f:
            w, h = (int(x) for x in f.read().split()[:2])
        return (w, h)
    except (OSError, ValueError):
        return (0, 0)


def mode_name(w, h, rate=60):
    """Name of an exact-size mode, adding one when the driver lacks it.

    gtf rounds widths to a multiple of 8; the mode is rebuilt with its timings
    shifted by the rounding difference so the viewer never has to scale by a
    pixel or two (which still softens the whole screen).
    """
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
    parts = m.group(2).split()
    try:
        clock = float(parts[0])
        hd, hs, he, ht = (int(x) for x in parts[1:5])
        vd, vs, ve, vt = (int(x) for x in parts[5:9])
    except (IndexError, ValueError):
        return None, "could not parse the gtf modeline for %dx%d" % (w, h)
    dw, dh = w - hd, h - vd
    if dw or dh:
        hs, he, ht = hs + dw, he + dw, ht + dw
        vs, ve, vt = vs + dh, ve + dh, vt + dh
        clock = clock * (ht * vt) / ((ht - dw) * (vt - dh))
        hd, vd = w, h
    name = "%dx%d_%d_exact" % (w, h, rate)
    xrr("--newmode", name, "%.2f" % clock, str(hd), str(hs), str(he), str(ht),
        str(vd), str(vs), str(ve), str(vt), *parts[9:])
    xrr("--addmode", output_name(), name)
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
        res = xrr("--output", output_name(), "--mode", name)
        if res.returncode != 0:
            why = (res.stderr or res.stdout).strip()[:200]
            continue
        # mutter re-applies its own monitor config after a moment; only believe the
        # screen when it actually reports the new size.
        for _ in range(6):
            got = current()
            if got == (w, h):
                remember(w, h)
                return "fitted %dx%d" % got, 200
            time.sleep(0.3)
        why = "mode %s did not stick (screen is %dx%d)" % (name, *current())
    return why or "could not fit %dx%d" % (w, h), 500


def restore():
    """Re-apply the last fitted size after boot, before anyone asks."""
    w, h = remembered()
    if not (w and h):
        return
    for _ in range(20):
        if current() == (w, h):
            return
        body, code = fit(w, h)
        if code == 200:
            return
        time.sleep(1)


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
    # the X session may still be coming up when the daemon starts
    threading.Thread(target=restore, daemon=True).start()
    # autofit asks every couple of seconds and X can be slow under emulation;
    # one queued request must never block the next one.
    srv = ThreadingHTTPServer(("", 8099), Handler)
    srv.daemon_threads = True
    srv.serve_forever()   # slirp forwards to the guest IP, not to loopback
