# ICPC-domjudge

一个「双击即用」的 Windows 应用：打开就是一个 Ubuntu 24.04 GNOME Linux
桌面窗口，里面预装整套 ICPC 竞赛环境（DOMjudge + QOJ 回放/判题桥 +
VS Code + 浏览器）。

当前发布版：**v0.4.4**（[最新 Release](https://github.com/cuber-debug/ICPC-domjudge/releases/latest)）。

## 下载与首次启动

> 想直接运行请下载 **Release 安装器**；仓库的 “Source code (zip)” 只包含
> 源码和构建脚本，**不包含可启动的 Linux 镜像**。

1. 前往最新 Release，在 **Assets** 下载 `ICPC-Local-Setup.exe`。
2. 双击安装器。界面会按 **1/8 到 8/8** 显示当前阶段：环境检查、QEMU、VNC
   查看器、清单、镜像分卷下载与校验、组装和启动；首次完成后会在桌面创建
   `ICPC Local` 快捷方式并自动启动。
3. 启动后会出现 Ubuntu GNOME 自动登录桌面。Firefox、VS Code、Code Runner、
   CPH (Jamal's Edition) 和 C/C++ Extension Pack 已预装，竞赛操作可直接在该窗口完成。

安装器下载支持断点续传。网络临时中断时，关闭后重新运行同一个安装器即可继续，
无需手动合并镜像分卷。

重新运行安装器升级时，旧磁盘不会被直接覆盖：它会被改名为
`icpc.qcow2.bak-<时间戳>` 留在 `images` 目录里，里面是上一版安装里的比赛和提交。
确认新版本没问题后可以手动删掉它（约占 3 GB）。

### 下载失败时的恢复

安装器的缓存和安装目录是 `%LOCALAPPDATA%\ICPC-Local\images`，通常即
`C:\Users\你的用户名\AppData\Local\ICPC-Local\images`。如果界面显示
`icpc.qcow2.*: download failed after 100 retries`，请先重新运行同一个安装器；它会复用
已验证的完整分卷和 `.part` 断点文件。

若所在网络持续中断 GitHub 大文件下载，可从该 Release 的 Assets 手动下载所有
`icpc.qcow2.000`、`icpc.qcow2.001`、`icpc.qcow2.002`、`vmlinuz`、`initrd.img`，放入上述
`images` 目录后重新运行安装器。不要下载仓库的 Source code ZIP，也不要手工拼接旧版本
与新版本的分卷；安装器会依据 Release 清单校验哈希并原子组装磁盘。

想把整套环境装到别的盘（例如 `D:\ICPC-Local`）：先设置环境变量
`ICPC_HOME=D:\ICPC-Local`，再运行安装器。

## 这一版能做什么

- **一键起赛**：在控制台填开始时间与时长、选 XCPC 数据源，导题完成后由回放服务
  按「比赛已进行的时间」**逐分钟**把官方提交推进比赛，而不是一次性铺满。
- **建赛期间不会串场**：导题还没完成时回放会自动等待（v0.3.2 修复），不会把上一场
  的提交灌进新场。
- **导题不完整就不开赛**：题库只导进一部分、题面缺失或时限读不到时整次导入直接失败，
  不会再用残缺题目覆盖工作区、也不会假造 1 秒时限（v0.3.4 修复）。题名含
  `'`、`!`、`on/off` 等字符也不会被截断或解析异常。
- **榜单与现场一致**：打星队伍（unofficial）不计名次，隐藏打星后名次自动重排；
  奖牌带按行号 10% / 20% / 30% 上取整着色；所有时间跟随客机时区（`Asia/Shanghai`），
  不再出现比本地慢 8 小时的开始时间。
- **粘贴即提交**：题目提交弹窗默认「粘贴代码」，自动识别 C++/C/Java/Python 语言，
  也可以切回上传文件；提交后直接在榜单看到判题结果。
- **新一轮换新工作区**：保存下一轮比赛时旧场次归档，`~/icpc/c<编号>/src` 重建为
  `A.cpp`…`N.cpp` 骨架并交还给 `accuber` 用户，不留上一场代码。
- **镜像比赛只认登记队伍**：回放导入的比赛不再对全部队伍开放，残留测试队不会混进
  榜单或提交；`/public` 不再开放匿名榜单，访问会跳转到 `/team`（需队伍账号登录）。
- **可自检**：客机内自带验收脚本，见下文「验收与自检」。

## 从 Windows 访问来宾系统（可选）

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

新手最常走的流程：

1. 打开控制台，在「比赛账号」页点「去 QOJ 登录并设为比赛账号」，在 QOJ 弹窗里
   完成登录后**回到控制台点红色「关闭窗口」**（不要直接关弹窗），系统会保存
   cookie 并显示具体结果。
2. 在同一页设置比赛开始时间、时长与数据源（如 `ccpc/12th/online-qualification`），
   保存后等待导题完成；控制台日志会显示导入与回放状态。
3. 到开赛时间后打开 <http://127.0.0.1/team> 看题、提交、看榜。工作区在
   `~/icpc/c<编号>`，`src/` 放代码，`statements/` 放题面，`contest.json` 是题号对照。

完整图文说明见 [docs/USAGE.md](docs/USAGE.md)。

### VNC 窗口与显示

默认窗口是最大化模式，不是无边框强制全屏：标题栏和 Windows 任务栏保留为可点击的
退出区域。VNC 会请求匹配当前屏幕大小；必要时可最大化一次刷新尺寸。`F12` 打开
TigerVNC 菜单，可自行切换 Full screen；仅在 Full screen 下，`Alt+Tab` 会传给 Ubuntu
来切换来宾窗口。VNC、DOMjudge、控制台与 SSH 全部只监听 `127.0.0.1`，不会暴露到局域网。

## 验收与自检

无需人工点页面也能确认一套环境是否健康：

| 命令（在宿主机仓库根目录执行） | 作用 |
| --- | --- |
| `python tools/accept_qemu.py` | 对本机 `127.0.0.1:18022` 的客机跑 20 项验收：端口、服务、时区、模板、榜单行与解题数、控制台日志无 traceback |
| `python build/verify_stack.py` | 构建前静态校验：安全配置、凭据、定时器、overlay、安装器完整性 |
| `python tools/audit_stack_coverage.py` | 把运行中客机与仓库 `build/stack` 逐文件哈希比对，发版前确认线上确实带着新代码 |
| `python tools/sync_stack.py --target qemu` | 不重装镜像，把仓库里的脚本/模板热同步到运行中的客机（也支持 `--target vmware`） |

`accept_qemu.py` 全部通过时输出：

```
20 checks, 0 failed, 0 skipped
```

## 目录

```
installer/         Windows 安装器（PyInstaller）：校验下载、安装 QEMU/VNC、启动本地比赛环境
build/             镜像构建脚本（debootstrap + 预装环境）、stack 源码与分卷打包
build/stack/       打进镜像的脚本/模板/服务单元（榜单过滤、时区、回放、控制台）
tools/             验收、覆盖核对、热同步、榜单修复等运维脚本
docs/              用户手册、构建与开发说明
.github/workflows/ CI：构建镜像 → 分卷 → 发布 Release
```

## 构建（开发者）

```bash
# 0. 改完 build/stack 后先过静态校验
python build/verify_stack.py

# 1. 构建根文件系统与磁盘镜像（需要 root，约 20 分钟）
sudo bash build/rootfs.sh

# 2. 转成 qcow2 并分卷（GitHub Release 单文件上限 2GB）
bash build/split.sh

# 3. 打包安装器
pip install pyinstaller && pyinstaller --onefile --noconsole --name ICPC-Local-Setup installer/installer.py
```

发布流程走 CI：打 `vX.Y.Z` tag 推送后，`build.yml` 会用 tag 号写入
`/etc/icpc-version`，构建镜像、分卷、生成 `release.json` 清单并发布 Release。
客机与本地 VMware 现场都可用 `tools/sync_stack.py` 先行热同步验证，再走正式发版。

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
