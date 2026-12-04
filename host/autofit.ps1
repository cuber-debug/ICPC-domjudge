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
