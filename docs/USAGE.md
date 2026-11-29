# 使用手册

1. 双击 `ICPC-Local.exe`
2. 首次运行会解压镜像（约 4.5 GB），需要几分钟
3. 点「启动竞赛环境」→ 弹出一个 Linux 桌面窗口
4. 窗口内：
   - 桌面上的「使用手册」说明当次比赛的账号、工作区、提交命令
   - 打开 VS Code 编辑 `~/icpc/c<id>/src/*.cpp`
   - 浏览器打开 `http://localhost/` 看题、提交、看榜
5. 关闭窗口 = 正常关机；下次启动恢复上次状态
6. 「重置为出厂状态」丢弃 guest 内所有改动

剪贴板与 Windows 双向同步；没有端口映射，宿主无法访问 guest。

## 性能

首次运行若提示「软件模拟」，请在「启用或关闭 Windows 功能」里勾选
*Windows 虚拟机监控程序平台*（Windows Hypervisor Platform），重启后再开。
