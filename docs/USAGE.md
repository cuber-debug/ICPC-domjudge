# 使用手册

1. 从项目的 GitHub Release 下载并运行 `ICPC-Local-Setup.exe`。
2. 安装器会按阶段下载、校验并组装竞赛镜像；首次下载需要几分钟。
3. 完成后会启动本地 QEMU 与 TigerVNC 窗口；之后运行安装目录的 `images\run-me.bat` 即可继续使用同一环境。
4. 桌面内：
   - 点击「使用手册」了解当前比赛、快捷键和输入捕获方式；
   - 用 VS Code 编辑 `~/ICPC` 内的示例或自己的代码；
   - 浏览器打开 `http://127.0.0.1/team` 看题、提交和看榜；
   - 设置控制台位于 `http://127.0.0.1:8091/settings`，登录入口为 `http://127.0.0.1/login`。
5. TigerVNC 默认最大化；用 `Ctrl+Alt+Enter` 切换全屏，按 `F12` 打开菜单。全屏时 `Alt+Tab` 在桌面内切换窗口。

宿主机可通过 `http://127.0.0.1:18080` 访问比赛页面，通过 `http://127.0.0.1:18090/settings` 访问控制台。VNC 仅监听本机回环地址，不对局域网开放。

## 性能

若启动提示使用软件模拟，请在“启用或关闭 Windows 功能”中勾选 *Windows 虚拟机监控程序平台*（Windows Hypervisor Platform），重启后再试。
