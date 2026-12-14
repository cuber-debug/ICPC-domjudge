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
import datetime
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


def human_bytes(n: float) -> str:
    """Download sizes read as 0.62 GB rather than 662340812 bytes."""
    units = ("B", "KB", "MB", "GB", "TB")
    for unit in units:
        if n < 1024 or unit == units[-1]:
            return f"{int(n)} {unit}" if unit == "B" else f"{n:.2f} {unit}"
        n /= 1024
    return f"{n:.2f} TB"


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
        # Keep the chunk files: on a slow link they hold hours of progress and
        # the next installer run resumes from their current size.
        log(f"{dest.name}: parallel download failed ({exc}); keeping partial chunks")
        return None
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
    The old disk is not deleted: it is renamed next to the new one, because it is
    the only copy of the previous install's contests.
    """
    log(f"assembling verified {out.name}")
    tmp = out.with_suffix(".tmp")
    with tmp.open("wb") as dst:
        for p in parts:
            with p.open("rb") as src:
                shutil.copyfileobj(src, dst, CHUNK)
    _forget_running_vm(out)
    if out.exists():
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = out.with_name(f"{out.name}.bak-{stamp}")
        n = 1
        while backup.exists():
            n += 1
            backup = out.with_name(f"{out.name}.bak-{stamp}-{n}")
        out.replace(backup)
        log(f"  previous disk kept as {backup.name}")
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

# Launcher for the desktop shortcut and the install root.  It works out whether
# it sits in the install root or in addons\, then runs the batch invisible:
# window style 0 hides the console the batch would otherwise open.
LAUNCH_VBS = (
    'Set fso = CreateObject("Scripting.FileSystemObject")' + NL +
    'base = fso.GetParentFolderName(WScript.ScriptFullName)' + NL +
    'If fso.FileExists(base & "\\images\\run-me.bat") Then' + NL +
    '  root = base' + NL +
    'Else' + NL +
    '  root = fso.GetParentFolderName(base)' + NL +
    'End If' + NL +
    'Set sh = CreateObject("WScript.Shell")' + NL +
    'sh.CurrentDirectory = root & "\\images"' + NL +
    'sh.Run """" & root & "\\images\\run-me.bat""", 0, False' + NL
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
    "QyBMb2NhbOOAjeWbvuaghwrmlrnlvI8gMu+8muWPjOWHu+acrOebruW9leS4i+eahOOAjOWQr+WKqCBJQ1BDIExvY2FsLmJh"
    "dOOAjQrmlrnlvI8gM++8muWPjOWHuyBpbWFnZXNccnVuLW1lLmJhdO+8iOecn+ato+eahOWQr+WKqOiEmuacrOWcqCBpbWFn"
    "ZXMg6YeM77yJCgrlkK/liqjlkI7kvJrlvLnlh7rkuKTkuKrnqpflj6PvvJoKICAqIOOAjElDUEMgTG9jYWzjgI3igJTigJRU"
    "aWdlclZOQyDnqpflj6PvvIzov5nlsLHmmK/omZrmi5/mnLrnmoTlsY/luZXvvJsKICAqIOOAjElDUEMgTG9jYWwgUUVNVeOA"
    "jeKAlOKAlOWQjuWPsOeahCBRRU1VIOi/m+eoi+eql+WPo++8jOS4jeimgeWFs+Wug++8jOacgOWwj+WMluWNs+WPr+OAggoK"
    "56ys5LiA5qyh5ZCv5Yqo5Lya55yL5Yiw55m75b2V55WM6Z2i77yI6Ieq5Yqo55m75b2V77yM57qmIDIwIOenkui/m+ahjOmd"
    "ou+8ieOAggoK5LqM44CB5byA5aeL5LiA5Zy65q+U6LWbCi0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0t"
    "LS0tLS0tLS0tLQoxLiDmiZPlvIDomZrmi5/mnLrph4znmoTmtY/op4jlmajvvIzov5vlhaXmjqfliLblj7DvvJoKICAgICDo"
    "mZrmi5/mnLrlhoXvvJpodHRwOi8vMTI3LjAuMC4xOjgwOTEvc2V0dGluZ3MKICAgICDlrr/kuLvmnLrvvJogIGh0dHA6Ly8x"
    "MjcuMC4wLjE6MTgwOTAvc2V0dGluZ3MKMi4g5aGr5YaZIFFPSiDmr5TotZvnvJblj7fvvIjkvovlpoIgMTIzNu+8ieOAgeS4"
    "i+S4gOWcuuW8gOWni+aXtumXtOOAgeavlOi1m+aXtumVv+OAgeato+W8j+amnOWNlemTvuaOpQogICDvvIjlvaLlpoIgaHR0"
    "cHM6Ly9ib2FyZC54Y3BjaW8uY29tL2ljcGMvNDZ0aC9uYW5qaW5n77yJ44CCCjMuIOeCueOAjOS/neWtmOW5tuW6lOeUqOOA"
    "jeOAguezu+e7n+S8muWvvOWFpemimOmdouOAgemTuua7oeWumOaWueamnOWNle+8m+WvvOWFpeWujOaIkOWJjeamnOWNleaY"
    "vuekugogICDjgIzpmJ/kvI3lkI3ljZXmraPlnKjlr7zlhaXkuK3vvIzor7fnqI3lkI7igKbigKbjgI3jgIIKNC4g5q+U6LWb"
    "6aG177yaCiAgICAg6Jma5ouf5py65YaF77yaaHR0cDovLzEyNy4wLjAuMS90ZWFtCiAgICAg5a6/5Li75py677yaICBodHRw"
    "Oi8vMTI3LjAuMC4xOjE4MDgwL3RlYW0KICAg55m75b2V6LSm5Y+3IGFjY3ViZXLvvIjlr4bnoIEgTGlhbzY2NkDvvIzlj6/l"
    "nKjmjqfliLblj7DmlLnvvInjgIIKCuS4ieOAgeeql+WPo+S4jumUruebmAotLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0t"
    "LS0tLS0tLS0tLS0tLS0tLS0tLS0KKiBGMTIgICAgICAgICAgIOaJk+W8gCBWTkMg6I+c5Y2V77yI57yp5pS+44CB5YWo5bGP"
    "44CB5Y+R6YCB54m55q6K6ZSu77yJCiogQ3RybCtBbHQrRW50ZXIg5YWo5bGPIC8g6YCA5Ye65YWo5bGPCiog5ouW5Yqo5oiW"
    "5pyA5aSn5YyW56qX5Y+j5pe277yM6Jma5ouf5py65YiG6L6o546H5Lya6Ieq5Yqo6Lef6ZqP56qX5Y+j5aSn5bCPCiog5Y+z"
    "IFNoaWZ0IOWPr+S7peato+W4uOaJk+Wkp+WGmeWtl+avje+8iOi/meaYr+acrOWuieijheWZqOS4k+mXqOS/rui/h+eahO+8"
    "iQoqIOm8oOagh+WNoemhv+eahOivne+8muaKiueql+WPo+iwg+Wwj+S4gOeCue+8jOaIluWFs+aOieiZmuaLn+acuumHjOS4"
    "jeeUqOeahOa1j+iniOWZqOagh+etvgoK5Zub44CB5o+Q5Lqk5Luj56CBCi0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0t"
    "LS0tLS0tLS0tLS0tLS0tLS0tLQrmlrnlvI8gMe+8iOe7iOerr++8ie+8muiZmuaLn+acuumHjOaJk+W8gOe7iOerrwogICAg"
    "IGNkIH4vaWNwYy9jMTIzNiAgICAgICAgICAgICMg55uu5b2V5ZCNID0gYyDliqDkuIrov5nlnLrmr5TotZvnmoTmjqfliLbl"
    "j7DnvJblj7cKICAgICBzdWJtaXQgLS1wcm9ibGVtIEEgc3JjL0EuY3BwCuaWueW8jyAy77yI572R6aG177yJ77ya5q+U6LWb"
    "6aG15Y+z5LiK6KeSIFN1Ym1pdCDihpIg6YCJ6aKY55uuIOKGkiDjgIzkuIrkvKDmlofku7bjgI3miJbjgIznspjotLTku6Pn"
    "oIHjgI3vvIwKICAgICDor63oqIDkvJroh6rliqjor4bliKvjgIIKCuS6lOOAgeWFs+acuuOAgemHjeWQr+OAgeWNh+e6pwot"
    "LS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0KKiDlhbPmnLrvvJromZrmi5/mnLrph4zn"
    "grnlj7PkuIrop5LnlLXmupAg4oaSIOWFs+acuu+8m+aIluS7u+WKoeeuoeeQhuWZqOe7k+adnyBxZW11LXN5c3RlbS14ODZf"
    "NjQuZXhlCiog6YeN5ZCv77ya6YeN5paw5Y+M5Ye7IGltYWdlc1xydW4tbWUuYmF0Ciog5Y2H57qn77ya6YeN5paw6L+Q6KGM"
    "IElDUEMtTG9jYWwtU2V0dXAuZXhl44CC5a6D5Y+q5LiL6L295Y+Y5YyW55qE6ZWc5YOP5YiG54mH77yMCiAg5qCh6aqM6YCa"
    "6L+H5ZCO6Ieq5Yqo5YGc5o6J5pen6Jma5ouf5py644CB5pu/5o2i56OB55uY5bm25ZCv5Yqo5paw54mI77yI5q+U6LWb5pWw"
    "5o2u5Zyo56OB55uY6YeM77yM5Lya5LiA6LW35bim6L+H5Y6777yJCgrlha3jgIHnm67lvZXnu5PmnoQKLS0tLS0tLS0tLS0t"
    "LS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tCklDUEMtTG9jYWxcCiAgUkVBRE1FLnR4dCAgICAgICAgICAg"
    "IOacrOivtOaYjgogIOWQr+WKqCBJQ1BDIExvY2FsLmJhdCAgIOWPjOWHu+WNs+WQr+WKqO+8iOetieS7t+S6juahjOmdouWb"
    "vuagh++8iQogIGltYWdlc1wgICAgICAgICAgICAgICDomZrmi5/mnLrno4Hnm5ggaWNwYy5xY293MuOAgeWGheaguCB2bWxp"
    "bnV644CBaW5pdHJkLmltZ+OAgeWQr+WKqOiEmuacrCBydW4tbWUuYmF0CiAgcWVtdVwgICAgICAgICAgICAgICAgIOS+v+aQ"
    "uueJiCBRRU1VCiAgdm5jdmlld2VyNjQuZXhlICAgICAgIOWxgOWfn+e9keWuieWFqOeahCBWTkMg5a6i5oi356uvCiAgYWRk"
    "b25zXCAgICAgICAgICAgICAgIGF1dG9maXQg6Ieq6YCC5bqU6ISa5pys44CB5Y+zIFNoaWZ0IOS/ruWkjQogIGRpc2tc44CB"
    "N3pleHRyYVwgICAgICAg5a6J6KOF5pyf5Li05pe25paH5Lu277yM5Y+v5b+955WlCgrkuIPjgIHluLjop4Hpl67popgKLS0t"
    "LS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tLS0tCiog56qX5Y+j6buR5bGP44CB5o+Q56S6IHdh"
    "aXRpbmcgZm9yIFZOQ++8mgogICAg562JIDXigJMxMCDnp5LvvJvku43pu5HlsY/lsLHlhbPmjonkuKTkuKrnqpflj6PvvIzp"
    "h43mlrDlj4zlh7sgaW1hZ2VzXHJ1bi1tZS5iYXTjgIIKKiDmj5DnpLrnq6/lj6PooqvljaDnlKjvvIgxODA4MC8xODA5MC8x"
    "ODAyMu+8ie+8mgogICAg5aSa5Y2K5piv5LiK5LiA5qyh55qE6Jma5ouf5py66L+Y5Zyo6LeR77yM5Lu75Yqh566h55CG5Zmo"
    "57uT5p2fIHFlbXUtc3lzdGVtLXg4Nl82NC5leGUg5YaN5ZCv5Yqo44CCCiog5qac5Y2V56m655m944CB5Y+q5pyJ5LiA5Liq"
    "IGRlbW8g5q+U6LWb77yaCiAgICDor7TmmI7ov5jmsqHkv53lrZjmr5TotZvphY3nva7vvIzop4HnrKzkuozoioLjgIIKKiDk"
    "uIvovb3lvojmhaLmiJblpLHotKXvvJoKICAgIOWuieijheWZqOS8muiHquWKqOW5tuihjOS4i+i9veW5tuaWreeCuee7reS8"
    "oO+8m+acieS7o+eQhuaXtuiuvue9riBIVFRQU19QUk9YWSDlho3ov5DooYzlronoo4XlmajljbPlj6/jgIIKKiDmg7Plvbvl"
    "upXph43mnaXvvJoKICAgIOWIoOaOieaVtOS4qiBJQ1BDLUxvY2FsIOaWh+S7tuWkue+8jOWGjei/kOihjCBJQ1BDLUxvY2Fs"
    "LVNldHVwLmV4ZeOAggo="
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

def desktop_dir() -> Path:
    """The Desktop the user actually sees (it can be redirected to another drive)."""
    try:
        import ctypes

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                        ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]

        folderid_desktop = GUID(
            0xB4BFCC3A, 0xDB2C, 0x424C,
            (ctypes.c_ubyte * 8)(0xB0, 0x29, 0x7F, 0xE9, 0x9A, 0x87, 0xC6, 0x41))
        buf = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(
                ctypes.byref(folderid_desktop), 0, None, ctypes.byref(buf)) == 0:
            path = Path(buf.value)
            ctypes.windll.ole32.CoTaskMemFree(buf)
            if path.is_dir():
                return path
    except Exception:  # noqa: BLE001
        pass
    fallback = Path(os.environ.get("USERPROFILE", Path.home())) / "Desktop"
    return fallback if fallback.is_dir() else Path.home()


def shortcut() -> None:
    bat = IMAGES / "run-me.bat"
    bat.write_text(
        "@echo off\r\n"
        # The windowed build is the same emulator without a console subsystem,
        # so starting it never leaves a black cmd window pinned in front of the
        # VNC viewer. Fall back to the plain build on an unusual QEMU layout.
        f'set "Q={QEMU_DIR}\\qemu-system-x86_64w.exe"\r\n'
        f'if not exist "%Q%" set "Q={QEMU_DIR}\\qemu-system-x86_64.exe"\r\n'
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
        # newline="" keeps the explicit CRLFs literal; the default translation
        # would write \r\r\n, which cmd tolerates but wscript's VBS parser does not.
        encoding="utf-8", newline="",
    )
    addons = ROOT / "addons"
    addons.mkdir(parents=True, exist_ok=True)
    (addons / "autofit.ps1").write_text(AUTOFIT_PS1, encoding="utf-8")
    (addons / "autofit.vbs").write_text(AUTOFIT_VBS % (addons / "autofit.ps1"), encoding="utf-8", newline="")
    # A .vbs launcher runs under wscript (GUI subsystem), so double-clicking it
    # never opens a console at all; the batch file behind it is invisible.
    launcher = LAUNCH_VBS
    (addons / "launch.vbs").write_text(launcher, encoding="utf-8", newline="")
    link = desktop_dir() / f"{APP}.lnk"
    wscript = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "wscript.exe"
    ps = (
        "$s=(New-Object -COM WScript.Shell).CreateShortcut('%s');"
        "$s.TargetPath='%s';$s.Arguments='//nologo \"%s\"';"
        "$s.WorkingDirectory='%s';$s.Save()"
    ) % (link, wscript, addons / "launch.vbs", ROOT)
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=False)
    # A launcher in the install root: people look there first, and the real
    # run-me.bat hides one level down inside images\.
    starter = ROOT / "启动 ICPC Local.vbs"
    try:
        starter.write_text(launcher, encoding="utf-8", newline="")
        (ROOT / "启动 ICPC Local.bat").unlink(missing_ok=True)
        log(f"launcher: {starter}")
    except Exception as exc:  # noqa: BLE001
        log(f"launcher skipped: {exc}")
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
            state = {"time": time.monotonic(), "done": 0, "speed": 0.0}

            def prog(done: int, total: int) -> None:
                now = time.monotonic()
                dt = now - state["time"]
                if dt >= 0.4:
                    state["speed"] = max(done - state["done"], 0) / dt
                    state["time"], state["done"] = now, done

                def update() -> None:
                    percent = done * 100 // max(total, 1)
                    bar["maximum"] = total
                    bar["value"] = done
                    label["text"] = (
                        f"Stage 5/8 — {name} ({index}/{count}, {percent}%)\n"
                        f"{human_bytes(done)} / {human_bytes(total)}"
                        f" — {state['speed'] / 1048576:.1f} MB/s"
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
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        subprocess.Popen(
            ["wscript.exe", "//nologo", str(ROOT / "addons" / "launch.vbs")],
            creationflags=flags,
        )
        root.after(1200, root.destroy)
    except Exception as exc:  # noqa: BLE001
        root.after(0, lambda: label.config(text=f"failed: {exc}"))
        log(f"ERROR {exc}")


def main() -> int:
    global root
    root = tk.Tk()
    root.title(APP)
    root.geometry("640x170")
    tk.Label(root, text="ICPC Local installer", font=("Segoe UI", 13, "bold")).pack(pady=(14, 4))
    label = tk.Label(root, text="checking for updates...", wraplength=620, justify="center")
    label.pack()
    bar = ttk.Progressbar(root, length=580, mode="determinate")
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
