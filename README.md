# ICPC-domjudge

一个「双击即用」的 Windows 应用：打开就是一个 Ubuntu 24.04 GNOME Linux
桌面窗口，里面预装整套 ICPC 竞赛环境（DOMjudge + QOJ 回放/判题桥 +
VS Code + 浏览器）。

## 下载与首次启动

> 想直接运行请下载 **Release 安装器**；仓库的 “Source code (zip)” 只包含
> 源码和构建脚本，**不包含可启动的 Linux 镜像**。

1. 前往 [最新 Release](https://github.com/cuber-debug/ICPC-domjudge/releases/latest)，在
   **Assets** 下载 `ICPC-Local-Setup.exe`。
2. 双击安装器。界面会按 **1/8 到 8/8** 显示当前阶段：环境检查、QEMU、VNC
   查看器、清单、镜像分卷下载与校验、组装和启动；首次完成后会在桌面创建
   `ICPC Local` 快捷方式并自动启动。
3. 启动后会出现 Ubuntu GNOME 自动登录桌面。Firefox、VS Code、Code Runner、
   CPH (Jamal's Edition) 和 C/C++ Extension Pack 已预装，竞赛操作可直接在该窗口完成。

安装器下载支持断点续传。网络临时中断时，关闭后重新运行同一个安装器即可继续，
无需手动合并镜像分卷。

### 下载失败时的恢复

安装器的缓存和安装目录是 `%LOCALAPPDATA%\\ICPC-Local\\images`，通常即
`C:\\Users\\你的用户名\\AppData\\Local\\ICPC-Local\\images`。如果界面显示
`icpc.qcow2.*: download failed after 100 retries`，请先重新运行同一个安装器；它会复用
已验证的完整分卷和 `.part` 断点文件。

若所在网络持续中断 GitHub 大文件下载，可从该 Release 的 Assets 手动下载所有
`icpc.qcow2.000`、`icpc.qcow2.001`、`icpc.qcow2.002`、`vmlinuz`、`initrd.img`，放入上述
`images` 目录后重新运行安装器。不要下载仓库的 Source code ZIP，也不要手工拼接旧版本
与新版本的分卷；安装器会依据 Release 清单校验哈希并原子组装磁盘。

### 从 Windows 访问来宾系统（可选）

QEMU 只将端口映射到本机回环地址，不向局域网开放：

| 用途 | Windows 地址 |
| --- | --- |
| DOMjudge | <http://127.0.0.1:18080> |
| 比赛控制台 | <http://127.0.0.1:18090/settings> |
| SSH | `ssh -p 18022 accuber@127.0.0.1` |

SSH 初始账号为 `accuber`，初始密码为 `icpc-local`。首次登录后请执行 `passwd`
修改密码。来宾使用本机回环 VNC 显示，键盘（包括右 Shift）和绝对定位鼠标不需要
Windows 侧按键钩子；窗口默认最大化并保留标题栏/任务栏便于退出，`F12` 打开 VNC
菜单并可按需切换全屏；全屏时来宾中的 `Alt+Tab` 可切换来宾窗口。首次升级后请关闭并重新打开 `ICPC Local` 一次，以便
GNOME 进入 Xorg 会话。

### 在 Ubuntu 桌面内使用比赛

桌面内 Firefox 应使用来宾自己的地址，而不是 Windows 的转发端口：

| 用途 | Ubuntu 桌面内地址 |
| --- | --- |
| DOMjudge 比赛 | <http://127.0.0.1/team> |
| 比赛控制台 | <http://127.0.0.1:8091/settings> |
| DOMjudge 登录 | <http://127.0.0.1/login> |

在控制台的“比赛账号”页点击“去 QOJ 登录并设为比赛账号”。登录窗口出现后完成
QOJ 登录，**不要直接关闭窗口**，而应返回控制台点击红色“关闭窗口”按钮；系统会保存
QOJ 返回的认证 cookie 并显示具体结果。绑定成功后，再在控制台设置比赛并启动回放。
若绑定失败，页面会显示实际原因，便于排查，而不是笼统提示重新登录。

### VNC 窗口与显示

默认窗口是最大化模式，不是无边框强制全屏：标题栏和 Windows 任务栏保留为可点击的
退出区域。VNC 会请求匹配当前屏幕大小；必要时可最大化一次刷新尺寸。`F12` 打开
TigerVNC 菜单，可自行切换 Full screen；仅在 Full screen 下，`Alt+Tab` 会传给 Ubuntu
来切换来宾窗口。VNC、DOMjudge、控制台与 SSH 全部只监听 `127.0.0.1`，不会暴露到局域网。

## 目录

```
installer/         Windows 安装器（PyInstaller）：校验下载、安装 QEMU/VNC、启动本地比赛环境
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

# 3. 打包安装器
pip install pyinstaller && pyinstaller --onefile --noconsole --name ICPC-Local-Setup installer/installer.py
```

## 运行要求

- Windows 10/11 x86_64，建议至少 16 GB 内存和 25 GB 可用磁盘空间。
- 在“启用或关闭 Windows 功能”中开启 **Windows Hypervisor Platform**，然后重启。
  安装器会在下载大镜像前检查 WHPX；未启用时会明确提示，不会悄悄退回到性能很差的
  软件模拟。
- 启动配置为 6 vCPU、8 GB 内存。当前 Windows QEMU/WHPX 的稳定兼容 CPU 模型为
  `qemu64`，无需手动调整。

## 许可证

- 本项目代码：MIT（见 LICENSE）
- 打包进镜像的 DOMjudge：GPL-2.0，镜像内保留其许可证与来源说明
