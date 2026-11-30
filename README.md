# ICPC-domjudge

一个「双击即用」的 Windows 应用：打开就是一个 Linux 桌面窗口，里面预装好
整套 ICPC 竞赛环境（DOMjudge + QOJ 镜像 + VS Code + 浏览器 + 判题桥）。

用法与你用 VMware 打开一台虚拟机**完全一致**：

- 一个窗口，里面是完整的 Linux 桌面（XFCE）
- 剪贴板与 Windows 双向互通
- 走 Windows 的网络上网（NAT），不需要额外配置
- **不监听任何宿主端口**，宿主与局域网都连不进去
- 所有操作（判题、提交、看榜、写代码）都在窗口内完成

## 目录

```
launcher/          启动器（Python + PyInstaller），负责解压、启动 QEMU、关机、重置
build/             镜像构建脚本（debootstrap + 预装环境）与分卷打包
docs/              用户手册、构建说明
.github/workflows/ CI：构建镜像 → 分卷 → 发布 Release
```

## 构建（开发者）

```bash
# 1. 构建根文件系统与磁盘镜像（需要 root，约 20 分钟）
sudo bash build/rootfs.sh

# 2. 转成 qcow2 并分卷（GitHub Release 单文件上限 2GB）
bash build/split.sh

# 3. 打包启动器
cd launcher && pip install -r requirements.txt pyinstaller && pyinstaller icpc.spec
```

## 运行要求

- Windows 10/11 x86_64，8 GB 内存以上
- 建议启用 *Windows Hypervisor Platform*（WHPX）以获得硬件加速；
  未启用时仍可运行，但为软件模拟（较慢）

## 许可证

- 本项目代码：MIT（见 LICENSE）
- 打包进镜像的 DOMjudge：GPL-2.0，镜像内保留其许可证与来源说明

## 下载与首次启动（v0.0.14）

1. 从 [Releases](https://github.com/cuber-debug/ICPC-domjudge/releases/tag/v0.0.14) 下载全部资产：
   `icpc.qcow2.000`、`icpc.qcow2.001`、`vmlinuz`、`initrd.img`、`launcher.exe`、`SHA256SUMS`
2. 校验：`sha256sum -c SHA256SUMS`
3. 合并分卷：`cat icpc.qcow2.00* > icpc.qcow2`
4. 把 `icpc.qcow2`、`vmlinuz`、`initrd.img` 与 `launcher.exe` 放在同一目录，双击 `launcher.exe`

要求：Windows 10/11 x64，开启「Windows 虚拟机监控程序平台」(WHPX) 才有硬件加速；未开启时 QEMU 退回软件模拟，慢但仍可运行。
