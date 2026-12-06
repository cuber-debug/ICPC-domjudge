"""ICPC Local installer - one exe, downloads everything else.

Flow
  release.json  ->  parts + kernel + qemu-setup.exe  (resumable, sha256 checked)
  qemu-setup.exe /S                                 (silent install)
  parts -> images/icpc.qcow2                        (concatenate)
  create desktop shortcut, offer to launch
"""

from __future__ import annotations

import hashlib
import json
import base64
import os
import shutil
import socket
import subprocess
import sys
import time
import tempfile
import threading
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import ttk
from urllib.error import URLError
from urllib.request import Request, ProxyHandler, build_opener, urlopen

APP = "ICPC Local"
# ICPC_HOME overrides the install root so a release can be rehearsed in an empty
# directory without touching the machine's real contest install.
ROOT = Path(os.environ.get("ICPC_HOME") or (
    Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "ICPC-Local"))
IMAGES = ROOT / "images"
QEMU_DIR = ROOT / "qemu"
VNC_VIEWER = ROOT / "vncviewer64.exe"
MANIFEST_URL = os.environ.get(
    "ICPC_MANIFEST",
    "https://github.com/cuber-debug/ICPC-domjudge/releases/latest/download/release.json",
)
CHUNK = 1 << 20
# Networks that cannot reach GitHub directly are the norm in contest rooms; the
# installer therefore follows the Windows proxy settings instead of only the
# environment, and falls back to a locally running client (Clash/v2ray style).
PROXY_PORTS = ("127.0.0.1:7890", "127.0.0.1:7897", "127.0.0.1:10809", "127.0.0.1:1080")
_PROXY: str | None = None
_PROXY_READY = False
_OPENER = None


def _port_open(address: str) -> bool:
    host, _, port = address.rpartition(":")
    try:
        with socket.create_connection((host, int(port)), timeout=0.4):
            return True
    except OSError:
        return False


def system_proxy() -> str | None:
    """Return the proxy URL the installer should tunnel through, if any."""
    global _PROXY, _PROXY_READY
    if _PROXY_READY:
        return _PROXY
    _PROXY_READY = True
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        value = (os.environ.get(name) or "").strip()
        if value and "socks" not in value:
            _PROXY = value
            return _PROXY
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(
                    winreg.HKEY_CURRENT_USER,
                    r"Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings") as key:
                enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
                server, _ = winreg.QueryValueEx(key, "ProxyServer")
            if enabled and server:
                server = server.split(";")[0].split("=")[-1].strip()
                if server and "socks" not in server:
                    _PROXY = server if "://" in server else "http://" + server
                    return _PROXY
        except OSError:
            pass
        for candidate in PROXY_PORTS:
            if _port_open(candidate):
                _PROXY = "http://" + candidate
                return _PROXY
    return None


def opener():
    global _OPENER
    if _OPENER is None:
        proxy = system_proxy()
        if proxy:
            log(f"using proxy {proxy}")
        _OPENER = build_opener(ProxyHandler({"http": proxy, "https": proxy} if proxy else {}))
    return _OPENER


def open_url(request, timeout=60):
    return opener().open(request, timeout=timeout)


def log(msg: str) -> None:
    print(msg, flush=True)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def curl_resume(url: str, part: Path) -> bool:
    """Use Windows curl as a robust fallback for flaky large GitHub assets."""
    curl = shutil.which("curl.exe") or shutil.which("curl")
    if not curl:
        return False
    log(f"{part.name}: switching to curl resumable download")
    cmd = [
        curl, "--fail", "--location", "--continue-at", "-", "--retry", "100",
        "--retry-all-errors", "--retry-delay", "1", "--connect-timeout", "30",
        # Abort a connection that makes no useful progress so curl can resume it.
        "--speed-limit", "1024", "--speed-time", "60", "--output", str(part), url,
    ]
    proxy = system_proxy()
    env = dict(os.environ)
    if proxy:
        cmd[-1:-1] = ["--proxy", proxy]
        env["HTTPS_PROXY"] = env["https_proxy"] = proxy
        env["HTTP_PROXY"] = env["http_proxy"] = proxy
    return subprocess.run(cmd, check=False, env=env).returncode == 0


def download(url: str, dest: Path, want: str | None, progress=None, _attempt: int = 0) -> Path:
    """Resume a partial download, verify it, and recover transient network errors."""
    # Large release parts may cross multiple short-lived CDN connections.
    # Keep the verified partial and allow a realistic number of resumes.
    max_attempts = 100
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and want and sha256(dest) == want:
        log(f"cached  {dest.name}")
        return dest

    part = dest.with_suffix(dest.suffix + ".part")
    have = part.stat().st_size if part.exists() else 0
    req = Request(url, headers={"User-Agent": "icpc-local-installer"})
    if have:
        req.add_header("Range", f"bytes={have}-")
    try:
        with open_url(req, timeout=60) as r:
            # Some release/CDN redirects ignore Range and return the whole asset.
            # Starting over is safer than appending a complete response to a partial file.
            if have and r.getcode() != 206:
                have = 0
            total = int(r.headers.get("Content-Length") or 0) + have
            done = have
            with part.open("ab" if have else "wb") as f:
                while True:
                    block = r.read(CHUNK)
                    if not block:
                        break
                    f.write(block)
                    done += len(block)
                    if progress and total:
                        progress(done, total)
            # Some proxies/CDNs close an interrupted response cleanly. Treat a
            # short Content-Length response as recoverable, not as bad data.
            if total and done < total:
                raise OSError(f"incomplete response ({done}/{total} bytes)")
    except (OSError, URLError) as exc:
        # urllib can repeatedly stall behind some GitHub CDNs.  Windows ships
        # curl.exe, whose retry-all-errors and -C - implementation is more
        # resilient for multi-gigabyte release assets.
        # Switch at the first urllib failure.  In particular, a partial GitHub
        # response can look clean to urllib but then time out on the next Range.
        if _attempt == 0 and curl_resume(url, part):
            if not want or sha256(part) == want:
                part.replace(dest)
                return dest
        if _attempt < max_attempts:
            log(f"{dest.name}: network interrupted ({exc}); resuming ({_attempt + 1}/{max_attempts})")
            return download(url, dest, want, progress, _attempt + 1)
        raise RuntimeError(f"{dest.name}: download failed after {max_attempts} retries") from exc
    if want and sha256(part) != want:
        part.unlink(missing_ok=True)
        if _attempt < max_attempts:
            log(f"{dest.name}: stale partial discarded; retrying ({_attempt + 1}/{max_attempts})")
            return download(url, dest, want, progress, _attempt + 1)
        raise RuntimeError(f"{dest.name}: sha256 mismatch")
    part.replace(dest)
    return dest


def probe_size(url: str) -> tuple[int, bool]:
    """Return (total bytes, server honours byte ranges)."""
    req = Request(url, headers={"User-Agent": "icpc-local-installer", "Range": "bytes=0-0"})
    try:
        with open_url(req, timeout=60) as r:
            content_range = r.headers.get("Content-Range") or ""
            if "/" in content_range:
                total = int(content_range.rsplit("/", 1)[-1] or 0)
            else:
                total = int(r.headers.get("Content-Length") or 0)
            return total, r.getcode() == 206 and total > 0
    except (OSError, URLError):
        return 0, False


def parallel_download(url: str, dest: Path, want: str | None, progress=None,
                      workers: int = 8) -> Path | None:
    """Fetch one big release asset over several connections.

    GitHub's CDN throttles a single connection hard, which is what makes the
    multi-gigabyte disk image crawl from some networks.  Eight ranged
    connections saturate the link instead, and the assembled file is still
    hashed before anything trusts it.
    """
    total, ranged = probe_size(url)
    if not ranged or total < (32 << 20):
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and want and sha256(dest) == want:
        log(f"cached  {dest.name}")
        return dest
    step = -(-total // workers)
    spans = [(i, i * step, min(total, (i + 1) * step) - 1) for i in range(workers)]
    spans = [s for s in spans if s[1] <= s[2]]
    lock = threading.Lock()
    done = [0]

    def chunk_path(index: int) -> Path:
        return dest.with_suffix(dest.suffix + f".c{index}.part")

    def fetch(span: tuple[int, int, int]) -> None:
        index, start, end = span
        chunk = chunk_path(index)
        need = end - start + 1
        if chunk.exists() and chunk.stat().st_size == need:
            with lock:
                done[0] += need
            return
        have = chunk.stat().st_size if chunk.exists() else 0
        headers = {"User-Agent": "icpc-local-installer",
                   "Range": f"bytes={start + have}-{end}"}
        with open_url(Request(url, headers=headers), timeout=60) as r:
            if r.getcode() != 206:
                raise OSError("server stopped honouring Range")
            with chunk.open("ab" if have else "wb") as f:
                while True:
                    block = r.read(CHUNK)
                    if not block:
                        break
                    f.write(block)
                    have += len(block)
                    with lock:
                        done[0] += len(block)
                        if progress:
                            progress(min(done[0], total), total)
        if chunk.stat().st_size != need:
            raise OSError(f"chunk {index} is short")

    try:
        with ThreadPoolExecutor(max_workers=len(spans)) as pool:
            list(pool.map(fetch, spans))
        part = dest.with_suffix(dest.suffix + ".part")
        with part.open("wb") as out:
            for span in spans:
                with chunk_path(span[0]).open("rb") as src:
                    shutil.copyfileobj(src, out, CHUNK)
        if want and sha256(part) != want:
            part.unlink(missing_ok=True)
            raise OSError("sha256 mismatch after parallel download")
        part.replace(dest)
    except Exception as exc:  # noqa: BLE001 - fall back to the single-stream path
        log(f"{dest.name}: parallel download failed ({exc}); falling back")
        return None
    finally:
        for span in spans:
            chunk_path(span[0]).unlink(missing_ok=True)
    log(f"downloaded {dest.name} over {len(spans)} connections")
    return dest


def install_qemu(meta: dict | str) -> Path:
    if (QEMU_DIR / "qemu-system-x86_64.exe").exists():
        log("qemu already installed")
        return QEMU_DIR
    # Release v0.0.62+ bundles a hashed QEMU setup asset. Accept the legacy
    # string form too, so existing manifests remain installable.
    url = meta if isinstance(meta, str) else meta.get("url")
    want = None if isinstance(meta, str) else meta.get("sha256")
    if not isinstance(url, str) or not url:
        raise RuntimeError("release manifest is missing the QEMU installer URL")
    if not isinstance(meta, str) and (not isinstance(want, str) or not want):
        raise RuntimeError("release manifest is missing the QEMU installer sha256")
    setup = Path(tempfile.gettempdir()) / "qemu-setup.exe"
    download(url, setup, want)
    # A retired vendor URL can return a tiny HTML 404 page with status 200.
    # Never pass that content to Windows as if it were an installer.
    if setup.stat().st_size < 1_000_000 or setup.read_bytes()[:2] != b"MZ":
        setup.unlink(missing_ok=True)
        raise RuntimeError("QEMU download is not a valid Windows installer; retry after the vendor URL is refreshed")
    log("installing qemu (silent, may need admin)")
    rc = subprocess.run([str(setup), "/S", f"/D={QEMU_DIR}"], check=False).returncode
    if rc != 0 or not (QEMU_DIR / "qemu-system-x86_64.exe").exists():
        # the vendor setup demands elevation; ask windows for it explicitly
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        f"Start-Process -Verb RunAs -Wait -FilePath '{setup}' "
                        f"-ArgumentList '/S','/D={QEMU_DIR}'"], check=False)
    if not (QEMU_DIR / "qemu-system-x86_64.exe").exists():
        raise RuntimeError("qemu install failed - run the setup manually once")
    return QEMU_DIR


def install_vnc_viewer(meta: dict) -> Path:
    """Install the hash-verified, standalone local VNC viewer."""
    url = meta.get("url")
    want = meta.get("sha256")
    if not isinstance(url, str) or not url or not isinstance(want, str) or not want:
        raise RuntimeError("release manifest is missing the VNC viewer asset")
    download(url, VNC_VIEWER, want)
    if VNC_VIEWER.stat().st_size < 1_000_000 or VNC_VIEWER.read_bytes()[:2] != b"MZ":
        VNC_VIEWER.unlink(missing_ok=True)
        raise RuntimeError("VNC viewer download is not a valid Windows executable")
    return VNC_VIEWER


def require_whpx() -> None:
    """Refuse a slow software-emulated contest desktop.

    A probe that remains running has initialized WHPX successfully; it is then
    terminated immediately. A fast exit carries QEMU's useful error text.
    """
    qemu = QEMU_DIR / "qemu-system-x86_64.exe"
    probe = [str(qemu), "-accel", "whpx", "-machine", "q35", "-nodefaults",
             "-display", "none", "-serial", "none", "-monitor", "none", "-S"]
    process = subprocess.Popen(probe, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
        log("WHPX hardware acceleration ready")
        return
    detail = (process.stdout.read() if process.stdout else "").strip()
    raise RuntimeError(
        "WHPX hardware acceleration is unavailable. Enable Windows Hypervisor Platform "
        "as administrator, restart Windows, then run this installer again. " + detail
    )


def _forget_running_vm(target: Path, attempts: int = 20) -> None:
    """Windows refuses to replace a disk a running qemu still holds open.

    An installer run can start the VM at the end and then be re-run while it is
    still up, so stop the guest first and give the handle a moment to go away.
    """
    if os.name != "nt":
        return
    subprocess.run(["taskkill", "/IM", "qemu-system-x86_64.exe", "/F"],
                   capture_output=True)
    for _ in range(attempts):
        try:
            with target.open("ab"):
                pass
            return
        except OSError:
            time.sleep(0.5)


def assemble(parts: list[Path], out: Path) -> None:
    """Atomically rebuild the disk from the verified release parts.

    Size alone cannot identify a release, so an existing disk is never trusted.
    """
    log(f"assembling verified {out.name}")
    tmp = out.with_suffix(".tmp")
    with tmp.open("wb") as dst:
        for p in parts:
            with p.open("rb") as src:
                shutil.copyfileobj(src, dst, CHUNK)
    _forget_running_vm(out)
    last = None
    for attempt in range(10):
        try:
            tmp.replace(out)
            return
        except PermissionError as exc:          # WINERROR 5 / 32 on a busy disk
            last = exc
            log(f"  {out.name} is busy, retrying ({attempt + 1}/10)")
            time.sleep(1.0)
    raise RuntimeError(f"could not replace {out}: {last}")


AUTOFIT_PS1 = r"""
# Keep the guest screen the same size as the viewer window.
#
# Ask the guest to switch resolution instead of asking the viewer to scale: TigerVNC
# 1.15 has no scaling option, and QEMU's VNC server cannot push a desktop resize into
# an Xorg guest on stdvga.  Matching the framebuffer 1:1 keeps text crisp, keeps the
# pointer honest and costs no interpolation.
Add-Type @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
public class AutofitWin {
  [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
  public delegate bool EnumProc(IntPtr h, IntPtr p);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr p);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool GetClientRect(IntPtr h, ref RECT r);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, ref RECT r);

  // FLTK keeps several top-level windows; MainWindowHandle often points at a hidden
  // helper, so walk the process' windows and take the biggest visible one.
  public static IntPtr BiggestWindow(uint want) {
    IntPtr best = IntPtr.Zero; long bestArea = 0;
    EnumWindows(delegate(IntPtr h, IntPtr p) {
      uint pid; GetWindowThreadProcessId(h, out pid);
      if (pid != want || !IsWindowVisible(h)) return true;
      RECT r = new RECT(); if (!GetWindowRect(h, ref r)) return true;
      long area = (long)(r.Right - r.Left) * (r.Bottom - r.Top);
      if (area > bestArea) { bestArea = area; best = h; }
      return true;
    }, IntPtr.Zero);
    return best;
  }

  public static int[] ClientSize(IntPtr h) {
    RECT r = new RECT(); if (!GetClientRect(h, ref r)) return new int[] { 0, 0 };
    return new int[] { r.Right - r.Left, r.Bottom - r.Top };
  }
}
"@

$ErrorActionPreference = "SilentlyContinue"
$last = ""
$lastPid = 0
Write-Host "autofit: watching the ICPC Local viewer"

while ($true) {
  Start-Sleep -Milliseconds 1500
  $p = Get-Process vncviewer64 | Select-Object -First 1
  if (-not $p) { $last = ""; $lastPid = 0; continue }
  if ($p.Id -ne $lastPid) { $last = ""; $lastPid = $p.Id }   # a fresh viewer must be re-fitted

  $h = [AutofitWin]::BiggestWindow([uint32]$p.Id)
  if ($h -eq [IntPtr]::Zero) { continue }
  $size = [AutofitWin]::ClientSize($h)
  $w = $size[0]
  $hh = $size[1]
  if ($w -lt 640 -or $hh -lt 480) { continue }   # being dragged/minimised

  $key = "$w x $hh"
  if ($key -eq $last) { continue }
  try {
    $res = Invoke-WebRequest -Uri "http://127.0.0.1:18099/fit?w=$w&h=$hh" -TimeoutSec 8 -UseBasicParsing
    Write-Host ("autofit: {0} -> {1}" -f $key, $res.Content)
    $last = $key
  } catch {
    Write-Host ("autofit: {0} failed: {1}" -f $key, $_.Exception.Message)
  }
}
"""

NL = "\r\n"

AUTOFIT_VBS = (
    'Set sh = CreateObject("WScript.Shell")' + NL +
    'sh.Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden '
    '-File ""%s""", 0, False' + NL
)


# The README that lands in the install root: how to start, where the pages are,
# what to do when something looks wrong.  Base64 keeps the Chinese text intact
# through pyinstaller on any console encoding.
README_B64 = (
    "SUNQQyBMb2NhbCDkvb/nlKjor7TmmI7vvIjnprvnur8gSUNQQyDmr5TotZvnjq/looPvvIkKPT09PT09PT09PT09PT09PT09"
    "PT09PT09PT09PT09PT09PT09PT09PT09PT09PT09Cgrov5nkuKrmlofku7blpLnlsLHmmK8gSUNQQyBMb2NhbCDnmoTlrono"
    "o4Xnm67lvZXjgILliKDmjonlroPljbPljbjovb3vvIhWTSDph4znmoTmr5TotZvmlbDmja7kuZ/kvJrkuIDotbfmtojlpLHv"
    "vInvvIwK5omA5Lul5oOz5L+d55WZ5q+U6LWb6K6w5b2V55qE6K+d77yM5YWI5oqKICVMT0NBTEFQUERBVEElXElDUEMtTG9j"
    "YWxcaW1hZ2VzXGljcGMucWNvdzIg5aSN5Yi26LWw44CCCgrkuIDjgIHmgI7kuYjlkK/liqgKLS0tLS0tLS0tLS0tLS0tLS0t"
    "LS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tCuaWueW8jyAx77yI5o6o6I2Q77yJ77ya5qGM6Z2i5LiK55qE44CMSUNQ"
    "QyBMb2NhbOOAjeWbvuaghwrmlrnlvI8gMu+8muWPjOWHu+acrOebruW9leS4i+eahCBpbWFnZXNccnVuLW1lLmJhdAoK5ZCv"
    "5Yqo5ZCO5Lya5by55Ye65Lik5Liq56qX5Y+j77yaCiAgKiDjgIxJQ1BDIExvY2Fs44CN4oCU4oCUVGlnZXJWTkMg56qX5Y+j"
    "77yM6L+Z5bCx5piv6Jma5ouf5py655qE5bGP5bmV77ybCiAgKiDjgIxJQ1BDIExvY2FsIFFFTVXjgI3igJTigJTlkI7lj7Dn"
    "moQgUUVNVSDov5vnqIvnqpflj6PvvIzkuI3opoHlhbPlroPvvIzmnIDlsI/ljJbljbPlj6/jgIIKCuesrOS4gOasoeWQr+WK"
    "qOS8mueci+WIsOeZu+W9leeVjOmdou+8iOiHquWKqOeZu+W9le+8jOe6piAyMCDnp5Lov5vmoYzpnaLvvInjgIIKCuS6jOOA"
    "geW8gOWni+S4gOWcuuavlOi1mwotLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0KMS4g"
    "5omT5byA6Jma5ouf5py66YeM55qE5rWP6KeI5Zmo77yM6L+b5YWl5o6n5Yi25Y+w77yaCiAgICAg6Jma5ouf5py65YaF77ya"
    "aHR0cDovLzEyNy4wLjAuMTo4MDkxL3NldHRpbmdzCiAgICAg5a6/5Li75py677yaICBodHRwOi8vMTI3LjAuMC4xOjE4MDkw"
    "L3NldHRpbmdzCjIuIOWhq+WGmSBRT0og5q+U6LWb57yW5Y+377yI5L6L5aaCIDEyMzbvvInjgIHkuIvkuIDlnLrlvIDlp4vm"
    "l7bpl7TjgIHmr5TotZvml7bplb/jgIHmraPlvI/mppzljZXpk77mjqUKICAg77yI5b2i5aaCIGh0dHBzOi8vYm9hcmQueGNw"
    "Y2lvLmNvbS9pY3BjLzQ2dGgvbmFuamluZ++8ieOAggozLiDngrnjgIzkv53lrZjlubblupTnlKjjgI3jgILns7vnu5/kvJrl"
    "r7zlhaXpopjpnaLjgIHpk7rmu6HlrpjmlrnmppzljZXvvJvlr7zlhaXlrozmiJDliY3mppzljZXmmL7npLoKICAg44CM6Zif"
    "5LyN5ZCN5Y2V5q2j5Zyo5a+85YWl5Lit77yM6K+356iN5ZCO4oCm4oCm44CN44CCCjQuIOavlOi1m+mhte+8mgogICAgIOiZ"
    "muaLn+acuuWGhe+8mmh0dHA6Ly8xMjcuMC4wLjEvdGVhbQogICAgIOWuv+S4u+acuu+8miAgaHR0cDovLzEyNy4wLjAuMTox"
    "ODA4MC90ZWFtCiAgIOeZu+W9lei0puWPtyBhY2N1YmVy77yI5a+G56CBIExpYW82NjZA77yM5Y+v5Zyo5o6n5Yi25Y+w5pS5"
    "77yJ44CCCgrkuInjgIHnqpflj6PkuI7plK7nm5gKLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0t"
    "LS0tLS0tCiogRjEyICAgICAgICAgICDmiZPlvIAgVk5DIOiPnOWNle+8iOe8qeaUvuOAgeWFqOWxj+OAgeWPkemAgeeJueau"
    "iumUru+8iQoqIEN0cmwrQWx0K0VudGVyIOWFqOWxjyAvIOmAgOWHuuWFqOWxjwoqIOaLluWKqOaIluacgOWkp+WMlueql+WP"
    "o+aXtu+8jOiZmuaLn+acuuWIhui+qOeOh+S8muiHquWKqOi3n+maj+eql+WPo+Wkp+WwjwoqIOWPsyBTaGlmdCDlj6/ku6Xm"
    "raPluLjmiZPlpKflhpnlrZfmr43vvIjov5nmmK/mnKzlronoo4XlmajkuJPpl6jkv67ov4fnmoTvvIkKKiDpvKDmoIfljaHp"
    "ob/nmoTor53vvJrmiornqpflj6PosIPlsI/kuIDngrnvvIzmiJblhbPmjonomZrmi5/mnLrph4zkuI3nlKjnmoTmtY/op4jl"
    "majmoIfnrb4KCuWbm+OAgeaPkOS6pOS7o+eggQotLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0t"
    "LS0tLS0K5pa55byPIDHvvIjnu4jnq6/vvInvvJromZrmi5/mnLrph4zmiZPlvIDnu4jnq68KICAgICBjZCB+L2ljcGMvYzEy"
    "MzYgICAgICAgICAgICAjIOebruW9leWQjSA9IGMg5Yqg5LiK6L+Z5Zy65q+U6LWb55qE5o6n5Yi25Y+w57yW5Y+3CiAgICAg"
    "c3VibWl0IC0tcHJvYmxlbSBBIHNyYy9BLmNwcArmlrnlvI8gMu+8iOe9kemhte+8ie+8muavlOi1m+mhteWPs+S4iuinkiBT"
    "dWJtaXQg4oaSIOmAiemimOebriDihpIg44CM5LiK5Lyg5paH5Lu244CN5oiW44CM57KY6LS05Luj56CB44CN77yMCiAgICAg"
    "6K+t6KiA5Lya6Ieq5Yqo6K+G5Yir44CCCgrkupTjgIHlhbPmnLrjgIHph43lkK/jgIHljYfnuqcKLS0tLS0tLS0tLS0tLS0t"
    "LS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tCiog5YWz5py677ya6Jma5ouf5py66YeM54K55Y+z5LiK6KeS55S1"
    "5rqQIOKGkiDlhbPmnLrvvJvmiJbku7vliqHnrqHnkIblmajnu5PmnZ8gcWVtdS1zeXN0ZW0teDg2XzY0LmV4ZQoqIOmHjeWQ"
    "r++8mumHjeaWsOWPjOWHuyBpbWFnZXNccnVuLW1lLmJhdAoqIOWNh+e6p++8mumHjeaWsOi/kOihjCBJQ1BDLUxvY2FsLVNl"
    "dHVwLmV4ZeOAguWug+WPquS4i+i9veWPmOWMlueahOmVnOWDj+WIhueJh++8jAogIOagoemqjOmAmui/h+WQjuiHquWKqOWB"
    "nOaOieaXp+iZmuaLn+acuuOAgeabv+aNouejgeebmOW5tuWQr+WKqOaWsOeJiO+8iOavlOi1m+aVsOaNruWcqOejgeebmOmH"
    "jO+8jOS8muS4gOi1t+W4pui/h+WOu++8iQoK5YWt44CB55uu5b2V57uT5p6ECi0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0t"
    "LS0tLS0tLS0tLS0tLS0tLS0tLS0tLQpJQ1BDLUxvY2FsXAogIFJFQURNRS50eHQgICAgICAgICAgICDmnKzor7TmmI4KICBp"
    "bWFnZXNcICAgICAgICAgICAgICAg6Jma5ouf5py656OB55uYIGljcGMucWNvdzLjgIHlhoXmoLggdm1saW51euOAgWluaXRy"
    "ZC5pbWfjgIHlkK/liqjohJrmnKwKICBxZW11XCAgICAgICAgICAgICAgICAg5L6/5pC654mIIFFFTVUKICB2bmN2aWV3ZXI2"
    "NC5leGUgICAgICAg5bGA5Z+f572R5a6J5YWo55qEIFZOQyDlrqLmiLfnq68KICBhZGRvbnNcICAgICAgICAgICAgICAgYXV0"
    "b2ZpdCDoh6rpgILlupTohJrmnKzjgIHlj7MgU2hpZnQg5L+u5aSNCiAgZGlza1zjgIE3emV4dHJhXCAgICAgICDlronoo4Xm"
    "nJ/kuLTml7bmlofku7bvvIzlj6/lv73nlaUKCuS4g+OAgeW4uOingemXrumimAotLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0t"
    "LS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0KKiDnqpflj6Ppu5HlsY/jgIHmj5DnpLogd2FpdGluZyBmb3IgVk5D77yaCiAgICDn"
    "rYkgNeKAkzEwIOenku+8m+S7jem7keWxj+WwseWFs+aOieS4pOS4queql+WPo++8jOmHjeaWsOWPjOWHuyBpbWFnZXNccnVu"
    "LW1lLmJhdOOAggoqIOaPkOekuuerr+WPo+iiq+WNoOeUqO+8iDE4MDgwLzE4MDkwLzE4MDIy77yJ77yaCiAgICDlpJrljYrm"
    "mK/kuIrkuIDmrKHnmoTomZrmi5/mnLrov5jlnKjot5HvvIzku7vliqHnrqHnkIblmajnu5PmnZ8gcWVtdS1zeXN0ZW0teDg2"
    "XzY0LmV4ZSDlho3lkK/liqjjgIIKKiDmppzljZXnqbrnmb3jgIHlj6rmnInkuIDkuKogZGVtbyDmr5TotZvvvJoKICAgIOiv"
    "tOaYjui/mOayoeS/neWtmOavlOi1m+mFjee9ru+8jOingeesrOS6jOiKguOAggoqIOS4i+i9veW+iOaFouaIluWksei0pe+8"
    "mgogICAg5a6J6KOF5Zmo5Lya6Ieq5Yqo5bm26KGM5LiL6L295bm25pat54K557ut5Lyg77yb5pyJ5Luj55CG5pe26K6+572u"
    "IEhUVFBTX1BST1hZIOWGjei/kOihjOWuieijheWZqOWNs+WPr+OAggoqIOaDs+W9u+W6lemHjeadpe+8mgogICAg5Yig5o6J"
    "5pW05LiqIElDUEMtTG9jYWwg5paH5Lu25aS577yM5YaN6L+Q6KGMIElDUEMtTG9jYWwtU2V0dXAuZXhl44CCCg=="
)


def write_readme() -> None:
    """Drop a plain-text manual next to the launcher, refreshed on every install."""
    target = ROOT / "README.txt"
    try:
        body = base64.b64decode(README_B64).decode("utf-8")
        target.write_text(body, encoding="utf-8-sig", newline="\r\n")
        log(f"readme: {target}")
    except Exception as exc:  # noqa: BLE001
        log(f"readme skipped: {exc}")

def shortcut() -> None:
    bat = IMAGES / "run-me.bat"
    bat.write_text(
        "@echo off\r\n"
        f'set "Q={QEMU_DIR}\\qemu-system-x86_64.exe"\r\n'
        f'set "V={VNC_VIEWER}"\r\n'
        f'set "D={IMAGES}"\r\n'
        f'set "A={ROOT}\\addons"\r\n'
        # qemu64 alone has no SSE4, which makes the guest desktop feel slow; the
        # extra flags are the widest set WHPX accepts (-cpu host/max abort with
        # "WHPX: Unexpected VP exit code 4").
        'start "ICPC Local QEMU" /b "%Q%" -machine q35,accel=whpx:tcg -cpu qemu64,+ssse3,+sse4.1,+sse4.2,+popcnt -smp 6 -m 8192 '
        '-kernel "%D%\\vmlinuz" -initrd "%D%\\initrd.img" '
        '-append "root=/dev/vda rw console=tty0" '
        '-drive file="%D%\\\\icpc.qcow2",if=virtio,format=qcow2,cache=writeback '
        "-device virtio-vga -device virtio-tablet-pci -vnc 127.0.0.1:0 "
        "-netdev user,id=n0,hostfwd=tcp:127.0.0.1:18080-:80,hostfwd=tcp:127.0.0.1:18022-:22,hostfwd=tcp:127.0.0.1:18090-:8091,hostfwd=tcp:127.0.0.1:18099-:8099 -device virtio-net-pci,netdev=n0 "
        # mouse=off stops the SPICE agent from registering a second, relative
        # pointer beside virtio-tablet; two pointers make the VNC cursor feel
        # laggy and let the guest jump the cursor back between frames.
        "-device virtio-serial-pci -chardev qemu-vdagent,id=vd0,name=vdagent,clipboard=on,mouse=off "
        "-device virtserialport,chardev=vd0,name=com.redhat.spice.0\r\n"
        "timeout /t 2 /nobreak >nul\r\n"
        'start "ICPC Local" "%V%" -PreferredEncoding Tight -AutoSelect=0 -FullColor=1 -QualityLevel=6 -CustomCompressLevel=1 -CompressLevel=0 -PointerEventInterval=8 -AlwaysCursor=1 -CursorType System -RemoteResize=0 -MenuKey F12 -FullScreen=0 -Maximize=1 127.0.0.1:5900\r\n'
        'start "" /b %SystemRoot%\\System32\\wscript.exe //nologo "%A%\\autofit.vbs"\r\n',
        encoding="utf-8",
    )
    addons = ROOT / "addons"
    addons.mkdir(parents=True, exist_ok=True)
    (addons / "autofit.ps1").write_text(AUTOFIT_PS1, encoding="utf-8")
    (addons / "autofit.vbs").write_text(AUTOFIT_VBS % (addons / "autofit.ps1"), encoding="utf-8")
    link = Path(os.environ.get("USERPROFILE", Path.home())) / "Desktop" / f"{APP}.lnk"
    ps = (
        "$s=(New-Object -COM WScript.Shell).CreateShortcut('%s');"
        "$s.TargetPath='%s';$s.WorkingDirectory='%s';$s.Save()"
    ) % (link, bat, IMAGES)
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=False)
    log(f"shortcut: {link}")


def fetch_manifest() -> dict:
    """Fetch the release manifest, with an API fallback for stale `latest` redirects."""
    try:
        with open_url(Request(MANIFEST_URL, headers={"User-Agent": "icpc-local"}), timeout=30) as r:
            return json.load(r)
    except (OSError, URLError) as primary:
        # GitHub can briefly return 404 for releases/latest/download right after publish.
        # The Releases API names the concrete release asset without relying on that alias.
        api = "https://api.github.com/repos/cuber-debug/ICPC-domjudge/releases/latest"
        try:
            with open_url(Request(api, headers={"User-Agent": "icpc-local"}), timeout=30) as r:
                release = json.load(r)
            asset = next(a for a in release.get("assets", []) if a.get("name") == "release.json")
            with open_url(Request(asset["browser_download_url"], headers={"User-Agent": "icpc-local"}), timeout=30) as r:
                return json.load(r)
        except (OSError, URLError, StopIteration) as fallback:
            raise RuntimeError(f"manifest unavailable ({primary}; API fallback: {fallback})") from fallback


def run(manifest: dict, bar: ttk.Progressbar, label: tk.Label) -> None:
    try:
        IMAGES.mkdir(parents=True, exist_ok=True)
        assets = manifest["assets"]

        def stage(text: str) -> None:
            log(text)
            root.after(0, lambda: label.config(text=text))

        def make_progress(name: str, index: int, count: int):
            def prog(done: int, total: int) -> None:
                def update() -> None:
                    percent = done * 100 // max(total, 1)
                    bar["maximum"] = total
                    bar["value"] = done
                    label["text"] = (
                        f"Stage 5/8 — {name} ({index}/{count}, {percent}%)"
                    )
                root.after(0, update)
            return prog

        stage("Stage 1/8 — downloading and installing QEMU (may request Windows permission)")
        install_qemu(manifest["qemu"])
        stage("Stage 2/8 — installing local keyboard-safe VNC viewer")
        install_vnc_viewer(manifest["viewer"])
        stage("Stage 3/8 — checking hardware acceleration")
        require_whpx()
        stage("Stage 4/8 — preparing verified release downloads")
        stage("Stage 5/8 — downloading and verifying release files")

        asset_items = list(assets.items())
        for index, (name, meta) in enumerate(asset_items, start=1):
            if not isinstance(meta, dict) or not meta.get("url") or not meta.get("sha256"):
                raise RuntimeError(f"manifest asset {name} is missing URL or sha256")
            stage(f"Stage 5/8 — {name} ({index}/{len(asset_items)}, starting)")
            target = IMAGES / name
            # A file from an older release must never survive: the kernel has to
            # match the modules inside the image it boots.
            if target.exists() and sha256(target) != meta["sha256"]:
                log(f"  {name}: replacing an outdated copy")
                target.unlink()
            parallel_download(meta["url"], target, meta["sha256"],
                              make_progress(name, index, len(asset_items)))
            if not target.exists() or sha256(target) != meta["sha256"]:
                download(meta["url"], target, meta["sha256"],
                         make_progress(name, index, len(asset_items)))
            if not target.exists() or sha256(target) != meta["sha256"]:
                raise RuntimeError(f"{name}: checksum still wrong after two attempts")

        stage("Stage 6/8 — assembling verified disk image")
        parts = [IMAGES / n for n in manifest["parts"]]
        assemble(parts, IMAGES / "icpc.qcow2")
        for p in parts:
            p.unlink(missing_ok=True)

        stage("Stage 7/8 — creating the desktop shortcut and README")
        write_readme()
        shortcut()
        stage("Stage 8/8 — starting ICPC Local")
        root.after(0, lambda: bar.configure(value=bar["maximum"]))
        subprocess.Popen([str(IMAGES / "run-me.bat")], shell=True)
        root.after(1200, root.destroy)
    except Exception as exc:  # noqa: BLE001
        root.after(0, lambda: label.config(text=f"failed: {exc}"))
        log(f"ERROR {exc}")


def main() -> int:
    global root
    root = tk.Tk()
    root.title(APP)
    root.geometry("460x150")
    tk.Label(root, text="ICPC Local installer", font=("Segoe UI", 13, "bold")).pack(pady=(14, 4))
    label = tk.Label(root, text="checking for updates...")
    label.pack()
    bar = ttk.Progressbar(root, length=400, mode="determinate")
    bar.pack(pady=10)
    root.update()

    label["text"] = "Stage 0/7 — checking release manifest"
    try:
        manifest = fetch_manifest()
    except Exception as exc:  # noqa: BLE001
        label["text"] = f"cannot reach manifest: {exc}"
        root.mainloop()
        return 1

    threading.Thread(target=run, args=(manifest, bar, label), daemon=True).start()
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
