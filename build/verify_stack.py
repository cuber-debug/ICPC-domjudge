#!/usr/bin/env python3
"""Fail-fast checks for the fresh-install contest stack payload."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STACK = ROOT / "stack"


def text(relative: str) -> str:
    return (STACK / relative).read_text(encoding="utf-8")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"stack verification failed: {message}")


def main() -> None:
    config = json.loads(text("config.sample.json"))
    require(config["source_kind"] == "disabled", "sample source must be disabled")
    require(config["auto_register"] is False, "sample auto-registration must be off")
    replay = text("qojmirror/qojreplay.py")
    require("replay idle: no XCPC.io event configured" in replay,
            "fresh installs must keep the replay timer idle until an XCPC.io event is configured")

    firstboot = text("firstboot.sh")
    require("VENV=/home/$USER_NAME/.qojenv/.venv" in firstboot, "venv path must match services")
    require("qojreplay.timer qojregister.timer" in firstboot, "replay/register timers missing")
    require("qojmirror" not in firstboot.split("for u in", 1)[1], "legacy mirror must not be enabled")
    require('chown "$USER_NAME:$USER_NAME" /etc/qojmirror /etc/qojmirror/config.json' in firstboot,
            "config writers need ownership of config and its directory")

    xcpcio = text("qojmirror/xcpcio.py")
    require("DB_PASSWORD = os.environ.get(\"DJ_DB_PASS\")" in xcpcio, "replay password must come from environment")
    require("swMQPlRu8gA0afLD" not in xcpcio, "VM database secret leaked into payload")
    require("SELECT starred FROM xcp_meta" not in xcpcio, "replay must not query an undeclared xcp_meta column")
    require("provincial(?:-contest)?" in xcpcio, "XCPC provincial-contest board URLs must be recognized")
    require("if isinstance(cn, str):" in xcpcio, "XCPC provincial string contest names must be supported")
    require("FROM_UNIXTIME(%s)" not in xcpcio and "problemset time buckets" in xcpcio
            and "submit_base = int(due_start)" in xcpcio,
            "XCPC replay timestamps must remain Unix seconds in the local contest window")

    console = text("qojconsole/qojconsole.py")
    require("DJ_DB_PASS is required in /etc/qojbridge.env" in console
            and "KcUZrQeWM5V4Izkd" not in console and "swMQPlRu8gA0afLD" not in console,
            "console must load bridge/API credentials from root-only guest files")
    require("re.fullmatch(r\"[A-Z][A-Z0-9_]{0,15}\", letter)" in console
            and "def _sql_text(value):" in console,
            "CLI submission endpoint must validate and encode SQL input")
    require('PUBLIC_DOMJUDGE_URL = os.environ.get("PUBLIC_DOMJUDGE_URL", "http://127.0.0.1:18080")' in console
            and '@app.route("/login")' in console and 'PUBLIC_DOMJUDGE_URL + "/login"' in console,
            "console public links and legacy /login must use the host-forwarded DOMjudge URL")

    replay_unit = text("etc/systemd/system/qojreplay.service")
    require("EnvironmentFile=/etc/qojbridge.env" in replay_unit, "replay service misses bridge environment")
    register_unit = text("etc/systemd/system/qojregister.service")
    require("EnvironmentFile=/etc/qojbridge.env" in register_unit, "register service misses bridge environment")

    mkws = text("qojmirror/mkws.py")
    require("--defaults-file=/opt/qojjudge/.my.cnf" in mkws, "workspace builder misses DB credentials")
    require("submit-all-wave" not in mkws, "unsafe bulk submit task remains")

    rootfs = (ROOT / "rootfs.sh").read_text(encoding="utf-8")
    require("firstboot deferred" not in rootfs, "rootfs must not hide firstboot failure")
    require("dj_setup_database -s install || true" not in rootfs, "rootfs must not hide database setup failure")
    require("REL=noble" in rootfs and "ubuntu-desktop-minimal gdm3 gnome-shell gnome-session" in rootfs,
            "release image must match the source Ubuntu 24.04 GNOME desktop")
    require("/usr/share/zoneinfo/Asia/Shanghai" in rootfs and "echo Asia/Shanghai > /etc/timezone" in rootfs,
            "release image must use the host Asia/Shanghai timezone")
    require("linux-image-generic" in rootfs and "linux-image-amd64" not in rootfs,
            "Ubuntu image must install its generic kernel")
    require("ppa:mozillateam/ppa" in rootfs and "FIREFOX_VERSION" in rootfs
            and '"firefox=$FIREFOX_VERSION"' in rootfs,
            "release image must contain the exact DEB Firefox PPA version, not Noble's snap transition")
    require("icpc-firefox.desktop" in rootfs and "icpc-sample.desktop" in rootfs
            and "icpc-local-help.desktop" in rootfs and "/etc/dconf/db/local.d/00-icpc" in rootfs
            and "dconf update" in rootfs,
            "release image must pin Firefox, ICPC samples, Code and system help in GNOME's dash")
    require('Prompt=never' in rootfs and 'APT::Periodic::Unattended-Upgrade "0"' in rootfs,
            "release image must suppress disruptive upgrade and unattended-update prompts")
    require('idle-delay=uint32 0' in rootfs and 'lock-enabled=false' in rootfs,
            "contest desktop must not blank or lock during an event")
    require('qojconsole-relay.conf' in rootfs and 'listen 0.0.0.0:8091;' in rootfs
            and 'proxy_pass http://127.0.0.1:8090;' in rootfs,
            "release image must relay QEMU host 18090 into the local console")
    require("openssh-server" in rootfs and "systemctl enable NetworkManager gdm3 nginx mariadb ssh" in rootfs,
            "host SSH forwarding requires enabled guest SSH and network services")
    require("WaylandEnable=false" in rootfs,
            "GDM must use Xorg so qemu-vdagent clipboard sharing works reliably")
    require("01-qemu-dhcp.yaml" in rootfs and 'name: "en*"' in rootfs and "dhcp4: true" in rootfs
            and "chmod 600 /etc/netplan/01-qemu-dhcp.yaml" in rootfs,
            "QEMU virtio networking must request DHCP safely for localhost port forwarding")
    require("usermod -aG sudo accuber" in rootfs and "accuber:icpc-local" in rootfs,
            "guest SSH validation requires a documented login-capable accuber account")
    require("install_vscode_extension formulahendry.code-runner" in rootfs
            and "install_vscode_extension jamal-alhneidi.cph-jamal" in rootfs
            and "install_vscode_extension ms-vscode.cpptools-extension-pack" in rootfs
            and "runuser -l accuber" in rootfs and "XDG_CONFIG_HOME=/home/accuber/.config" in rootfs,
            "release image must preload Code extensions under accuber rather than the runner home")
    firstboot = text("firstboot.sh")
    capture = text("qojcapture/qojcapture.py")
    require("playwright install chromium" in firstboot and "PLAYWRIGHT_BROWSERS_PATH" in firstboot
            and "def chrome_binary():" in capture and "PLAYWRIGHT_CACHE" in capture,
            "first boot must preload and dynamically locate Playwright Chromium for /register")
    require("rm -f /usr/sbin/policy-rc.d" in rootfs,
            "build-only service policy must not remain inside the released image")
    require('rm -rf "$ROOT"' in rootfs and 'umount -l "$ROOT/proc"' in rootfs,
            "rootfs directory must be unmounted and removed before release-part splitting")
    require('chmod a+r "$IMG" build/vmlinuz build/initrd.img' in rootfs,
            "non-root split step must be able to read every release asset")
    workflow = (ROOT.parent / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8")
    require('if [ "$rc" -ne 0 ]; then' in workflow,
            "successful rootfs builds must not emit a failing GitHub Actions annotation")

    overlays = sorted((STACK / "overlay" / "domserver" / "webapp").rglob("*"))
    files = [p for p in overlays if p.is_file()]
    require(len(files) == 8, f"expected 8 DOMjudge overlay files, found {len(files)}")
    scoreboard = text("overlay/domserver/webapp/templates/partials/scoreboard_table.html.twig")
    require("XCPC.io controls award colouring" in scoreboard and "qojGoldLimit" not in scoreboard,
            "XCPC.io scoreboard colours must not invent percentage medal bands")
    require("{{ score.rank }}" in scoreboard and "{{ loop.index }}" not in scoreboard,
            "team scoreboard must use each score's actual rank, not its one-row loop index")
    team_index = text("overlay/domserver/webapp/templates/team/partials/index_content.html.twig")
    require("qoj-submission-auto-refresh" in team_index and "enableRefresh(window.location.pathname" in team_index,
            "team submissions must refresh verdicts automatically")
    team_base = text("overlay/domserver/webapp/templates/team/base.html.twig")
    require("table.submissions-table .sol_queued" in team_base and "#6f42c1" in team_base,
            "queued team submissions must be purple")

    installer = (ROOT.parent / "installer" / "installer.py").read_text(encoding="utf-8")
    require("assemble(parts, IMAGES / \"icpc.qcow2\")" in installer, "installer disk must be next to boot assets")
    require("DISK = ROOT" not in installer, "installer retains an unbootable disk location")
    require('not meta.get("url") or not meta.get("sha256")' in installer,
            "installer must reject unhashed release assets")
    require('assembling verified {out.name}' in installer and 'image already assembled' not in installer,
            "installer must rebuild the disk from verified release parts")
    require("max_attempts = 100" in installer and 'incomplete response ({done}/{total} bytes)' in installer
            and "def curl_resume" in installer and '"--retry-all-errors"' in installer
            and '"--speed-time", "60"' in installer and "if _attempt == 0 and curl_resume(url, part):" in installer,
            "installer must promptly fall back to stalled-transfer-aware curl downloads")
    require("-machine q35,accel=whpx:tcg" in installer and "-accel whpx:tcg" not in installer,
            "installer must emit valid QEMU accelerator fallback syntax")
    require("-device virtio-vga -device virtio-tablet-pci -display gtk,clipboard=on,grab-on-hover=on" in installer
            and "virtio-vga-gl" not in installer,
            "installer must default-capture input while retaining a visible absolute-pointer mouse")
    require("-k en-us -machine q35" in installer,
            "installer must force an en-US QEMU keyboard map so both Shift keys work")
    require("hostfwd=tcp:127.0.0.1:18080-:80,hostfwd=tcp:127.0.0.1:18022-:22,hostfwd=tcp:127.0.0.1:18090-:8091" in installer,
            "installer must expose HTTP, SSH and console only on host loopback")
    require("-cpu qemu64 -smp 6 -m 8192 -no-reboot" in installer,
            "installer must use the sustained WHPX-compatible CPU model, avoid reset hangs, and allocate 6 vCPU / 8 GB")
    require("def require_whpx()" in installer and "WHPX hardware acceleration is unavailable" in installer,
            "installer must reject software-emulated QEMU before downloading the image")
    require("Stage 1/7" in installer and "Stage 7/7" in installer and "root.after(0" in installer,
            "installer must show named phases and marshal worker UI updates onto Tk's main thread")
    require('setup.stat().st_size < 1_000_000' in installer and 'setup.read_bytes()[:2] != b"MZ"' in installer,
            "installer must refuse an HTML error page masquerading as a QEMU setup executable")
    require("def fetch_manifest()" in installer and "releases/latest" in installer and 'a.get("name") == "release.json"' in installer,
            "installer must fall back to the concrete GitHub release asset when the latest manifest alias is stale")
    require("def install_qemu(meta: dict | str)" in installer and "download(url, setup, want)" in installer
            and "QEMU installer sha256" in installer,
            "installer must SHA-256 verify the QEMU setup bundled with a release")
    manifest_builder = (ROOT / "make_release_manifest.py").read_text(encoding="utf-8")
    require('QEMU_ASSET = "qemu-w64-setup-20260811.exe"' in manifest_builder
            and '"sha256": digest(release_dir / QEMU_ASSET)' in manifest_builder,
            "release manifests must contain the bundled QEMU setup hash")
    require("Fetch bundled QEMU installer" in workflow and "qemu-w64-setup-20260811.exe" in workflow,
            "release workflow must attach the QEMU installer to every release")
    require(not (ROOT.parent / "release.json").exists(), "stale unhashed root release.json must not ship")
    print("stack verification passed: safe config, credentials, timers, overlay, installer integrity")


if __name__ == "__main__":
    main()
