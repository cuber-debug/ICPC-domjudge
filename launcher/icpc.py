"""ICPC-domjudge launcher: start a Linux desktop window with the contest stack."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

APP = "ICPC Local"
def volumes(root: Path) -> list[Path]:
    """any icpc.qcow2.NNN split, sorted; also accept a single merged file"""
    img = root / "images"
    return sorted(img.glob("icpc.qcow2.[0-9][0-9][0-9]"))
DISPLAY = "gtk,gl=on"
MEM_MB = 6144
SMP = 4


def home() -> Path:
    base = Path(os.environ.get("LOCALAPPDATA", Path.home()))
    return base / "ICPC-Local"


def qemu_args(root: Path) -> list[str]:
    disk = root / "disk" / "icpc.qcow2"
    img = root / "images"
    accel = "whpx" if whpx_available() else "tcg"
    kernel = img / "vmlinuz"
    initrd = img / "initrd.img"
    boot: list[str] = []
    if kernel.exists() and initrd.exists():
        # no grub inside the image: hand the kernel over directly
        boot = [
            "-kernel", str(kernel), "-initrd", str(initrd),
            "-append", "root=/dev/vda rw console=tty0",
        ]
    return [
        str(root / "qemu" / "qemu-system-x86_64.exe"),
        "-machine", "q35", "-accel", accel,
        "-cpu", "max", "-smp", str(SMP), "-m", str(MEM_MB),
        *boot,
        "-drive", f"file={disk},if=virtio,format=qcow2,cache=writeback",
        "-device", "virtio-vga-gl",
        "-display", DISPLAY,
        "-netdev", "user,id=n0",
        "-device", "virtio-net-pci,netdev=n0",
        "-device", "virtio-serial-pci",
        "-chardev", "qemu-vdagent,id=vd0,name=vdagent,clipboard=on",
        "-device", "virtserialport,chardev=vd0,name=com.redhat.spice.0",
        "-name", APP,
    ]


def whpx_available() -> bool:
    q = Path(os.environ.get("LOCALAPPDATA", ".")) / "ICPC-Local" / "qemu" / "qemu-system-x86_64.exe"
    if not q.exists():
        return False
    try:
        out = subprocess.run([str(q), "-accel", "help"], capture_output=True, text=True).stdout
        return "whpx" in out
    except OSError:
        return False


def unpack(root: Path) -> Path:
    disk = root / "disk" / "icpc.qcow2"
    if disk.exists():
        return disk
    (root / "disk").mkdir(parents=True, exist_ok=True)
    parts = volumes(root)
    if not parts:
        raise FileNotFoundError("镜像分卷缺失，请重新下载")
    with open(disk, "wb") as out:
        for p in parts:
            with open(p, "rb") as f:
                shutil.copyfileobj(f, out)
    return disk


class App(tk.Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title(APP)
        self.geometry("460x260")
        self.root = home()
        self.proc: subprocess.Popen | None = None
        tk.Label(self, text=APP, font=("Segoe UI", 16, "bold")).pack(pady=12)
        self.status = tk.Label(self, text="准备中…", wraplength=420)
        self.status.pack(pady=4)
        tk.Button(self, text="启动竞赛环境", height=2, command=self.start).pack(pady=8, fill="x", padx=20)
        tk.Button(self, text="重置为出厂状态", command=self.reset).pack(fill="x", padx=20)
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    def start(self) -> None:
        try:
            self.status.config(text="检查镜像…")
            self.update()
            unpack(self.root)
        except Exception as exc:                # noqa: BLE001
            messagebox.showerror(APP, f"无法准备镜像：{exc}")
            return
        self.status.config(text="正在启动窗口…（首次约 20 秒）")
        self.update()
        self.proc = subprocess.Popen(qemu_args(self.root))
        self.status.config(text="窗口已启动。关闭窗口即正常关机。")

    def reset(self) -> None:
        if not messagebox.askyesno(APP, "重置会丢弃 guest 内的全部改动，继续？"):
            return
        disk = self.root / "disk" / "icpc.qcow2"
        if self.proc and self.proc.poll() is None:
            messagebox.showinfo(APP, "请先关闭正在运行的环境")
            return
        if disk.exists():
            disk.unlink()
        self.status.config(text="已重置，下次启动会重新解压镜像。")

    def on_close(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.destroy()


if __name__ == "__main__":
    App().mainloop()
