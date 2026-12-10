param(
  [string]$Guest = "192.168.100.128",
  [int]$Port = 8099,
  [int]$Interval = 2
)

# Keep the VMware guest framebuffer exactly as large as the Workstation viewport.
# VMware's default "stretch guest" mode up-scales a small framebuffer to the
# window, which is what makes text look soft; here we ask the guest's qoj-fitd
# daemon for a pixel-exact mode instead.  Mirrors host/autofit.ps1 for the QEMU
# viewer, but reads the MKSEmbedded/GuestWindow viewport instead of a VNC client.
$ErrorActionPreference = "Stop"
$logDir = Join-Path $env:LOCALAPPDATA "qoj-dsh"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$log = Join-Path $logDir "vmware-fit.log"

Add-Type @"
using System;
using System.Runtime.InteropServices;
using System.Text;
public class VmFit {
  public delegate bool EnumProc(IntPtr h, IntPtr lp);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr lp);
  [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr parent, EnumProc cb, IntPtr lp);
  [DllImport("user32.dll")] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern int GetClassName(IntPtr h, StringBuilder s, int n);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
  [DllImport("user32.dll")] public static extern bool GetClientRect(IntPtr h, out RECT r);
  public struct RECT { public int Left, Top, Right, Bottom; }
  public static IntPtr FindMain(string needle) {
    IntPtr found = IntPtr.Zero;
    EnumWindows((h, lp) => {
      if (!IsWindowVisible(h)) return true;
      var sb = new StringBuilder(512);
      GetWindowText(h, sb, 512);
      if (sb.ToString().IndexOf(needle, StringComparison.OrdinalIgnoreCase) >= 0) {
        found = h; return false;
      }
      return true;
    }, IntPtr.Zero);
    return found;
  }
  public static IntPtr FindChild(IntPtr parent, string cls) {
    IntPtr found = IntPtr.Zero;
    EnumChildWindows(parent, (h, lp) => {
      if (!IsWindowVisible(h)) return true;
      var sb = new StringBuilder(256);
      GetClassName(h, sb, 256);
      if (sb.ToString() == cls) { found = h; return false; }
      return true;
    }, IntPtr.Zero);
    return found;
  }
}
"@

function Write-Log([string]$msg) {
  $line = "{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $msg
  Add-Content -Path $log -Value $line -Encoding UTF8
  if ((Get-Item $log).Length -gt 1048576) {
    Move-Item -Force $log "$log.1"
  }
}

function Get-Viewport {
  $main = [VmFit]::FindMain("VMware Workstation")
  if ($main -eq [IntPtr]::Zero) { return $null }
  $view = [VmFit]::FindChild($main, "VMware.GuestWindow")
  if ($view -eq [IntPtr]::Zero) { $view = [VmFit]::FindChild($main, "MKSEmbedded") }
  if ($view -eq [IntPtr]::Zero) { return $null }
  $r = New-Object VmFit+RECT
  if (-not [VmFit]::GetClientRect($view, [ref]$r)) { return $null }
  $w = $r.Right - $r.Left
  $h = $r.Bottom - $r.Top
  if ($w -lt 320 -or $h -lt 240) { return $null }
  return @{ W = $w; H = $h }
}

function Invoke-Fit([int]$w, [int]$h) {
  $uri = "http://{0}:{1}/fit?w={2}&h={3}" -f $Guest, $Port, $w, $h
  $resp = Invoke-WebRequest -UseBasicParsing -TimeoutSec 20 -Uri $uri
  return $resp.Content
}

function Get-GuestSize {
  try {
    $resp = Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 -Uri ("http://{0}:{1}/health" -f $Guest, $Port)
    $m = [regex]::Match($resp.Content, "ok\s+(\d+)x(\d+)")
    if ($m.Success) { return @{ W = [int]$m.Groups[1].Value; H = [int]$m.Groups[2].Value } }
  } catch { }
  return $null
}

Write-Log ("watcher started for guest {0}:{1}" -f $Guest, $Port)
$last = $null
$tick = 0
while ($true) {
  try {
    $vp = Get-Viewport
    if ($null -ne $vp) {
      if ($null -eq $last -or $last.W -ne $vp.W -or $last.H -ne $vp.H) {
        try {
          $body = Invoke-Fit $vp.W $vp.H
          Write-Log ("fit {0}x{1}: {2}" -f $vp.W, $vp.H, $body)
          $last = $vp
        } catch {
          Write-Log ("fit {0}x{1} failed: {2}" -f $vp.W, $vp.H, $_.Exception.Message)
        }
      }
      # a guest reboot comes back at 1280x800; notice it even when the window is unchanged
      if (($tick % 10) -eq 0) {
        $gs = Get-GuestSize
        if ($null -ne $gs -and ($gs.W -ne $vp.W -or $gs.H -ne $vp.H)) {
          try {
            $body = Invoke-Fit $vp.W $vp.H
            Write-Log ("re-fit {0}x{1} (guest was {2}x{3}): {4}" -f $vp.W, $vp.H, $gs.W, $gs.H, $body)
            $last = $vp
          } catch {
            Write-Log ("re-fit failed: {0}" -f $_.Exception.Message)
          }
        }
      }
    } elseif ($null -ne $last) {
      Write-Log "VMware window gone; waiting"
      $last = $null
    }
  } catch {
    Write-Log ("loop error: {0}" -f $_.Exception.Message)
  }
  $tick++
  Start-Sleep -Seconds $Interval
}
