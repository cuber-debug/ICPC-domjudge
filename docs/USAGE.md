# 使用手册

## 安装到哪

运行 `ICPC-Local-Setup.exe` 后，所有文件都装在当前用户的本地目录，不需要管理员权限：

```
%LOCALAPPDATA%\ICPC-Local\
├─ images\        icpc.qcow2（竞赛镜像）、vmlinuz、initrd.img、run-me.bat
├─ qemu\          内置的 QEMU（只在缺失时才装）
├─ vncviewer64.exe TigerVNC 客户端
└─ addons\        可选的宿主机小工具（例如右 Shift 重映射，默认不装）
```

桌面会出现 `ICPC Local` 快捷方式，它执行的就是 `images\run-me.bat`；删掉整个 `ICPC-Local` 目录即完成卸载。

想装到别处（例如另一块盘）：先设置环境变量 `ICPC_HOME=D:\ICPC-Local` 再运行安装器。

## 下载会怎么做

1. 从 GitHub Release 取 `release.json`，逐个下载镜像分片、内核、QEMU 与 TigerVNC。
2. 自动探测代理：先看 `HTTPS_PROXY` / `HTTP_PROXY`，再读 Windows 的「Internet 选项」代理，最后探测 `127.0.0.1:7890` 这类本机常见端口。**直连 GitHub 被重置的环境请先开代理**，安装器会自己用上。
3. 大文件走 8 路并行 Range 下载，每段单独续传（`.c0.part` … `.c7.part`），拼装后校验 sha256；服务器不支持 Range 或并行失败时自动退回单流 + `curl --continue-at` 续传。
4. 中途关掉安装器不要紧：再次运行会接着下。

## 桌面内

- 点击「使用手册」了解工作区、VS Code 扩展、提交方式和输入说明。
- 比赛工作区是 `~/icpc`：`c<比赛号>/src` 放代码，`c<比赛号>/statements` 放题面 PDF，`contest.json` 是题号对照。桌面的「比赛工作区」快捷方式直接用 VS Code 打开它。
- 浏览器打开 `http://127.0.0.1/team` 看题、提交和看榜。
- 设置控制台 `http://127.0.0.1:8091/settings`，登录入口 `http://127.0.0.1/login`。
- TigerVNC 默认最大化；`Ctrl+Alt+Enter` 切换全屏，`F12` 打开菜单（全屏、发特殊键、刷新都在里面）。窗口改变大小时客机会自动跟随分辨率，全屏时 `Alt+Tab` 只在桌面内切换窗口。

### VS Code 里已经装好什么

| 扩展 | 用途 |
| --- | --- |
| `ms-vscode.cpptools` + 扩展包 | C/C++ 补全、跳转、调试，本机 g++ 直接编译 |
| `formulahendry.code-runner` | 右上角三角一键编译运行当前文件 |
| `jamal-alhneidi.cph-jamal` | 把样例贴进去做本地对拍 |
| `tomoki1207.pdf` | 双击 `statements/` 里的 PDF 直接在编辑器里看题 |

### 提交

先 `cd` 到这场比赛目录，相对路径才对：

```bash
cd ~/icpc/c2641
submit --problem A src/A.cpp        # --language py3 之类可覆盖按扩展名的判断
```

网页也行：`http://127.0.0.1/team/submit` 的「粘贴代码」（自动识别语言）或「上传文件」；题目页与右上角的 Submit 都是这个页面。

宿主机可通过 `http://127.0.0.1:18080` 访问比赛页面，通过 `http://127.0.0.1:18090/settings` 访问控制台。VNC 只监听回环地址，不对局域网开放。

## 绑定 QOJ 账号

在设置控制台点「去 QOJ 登录」会弹出一个独立的 Chrome 窗口：

1. 在窗口里输入 QOJ 账号密码并点 Submit；
2. 登录成功后窗口会**自动关闭**，控制台提示绑定成功，不需要再点任何按钮；
3. 如果密码错了，控制台会明确提示「QOJ 拒绝了这次登录」，改好再点一次即可；
4. 窗口被提前关掉、或者登录页卡在 Cloudflare 校验时，重新点一次按钮就会重开。

绑定成功后控制台才会去 QOJ 拉题面、报名和同步榜单，所以「题面为空」通常就是还没绑定。

## 性能

- 若启动提示使用软件模拟，请在「启用或关闭 Windows 功能」中勾选 *Windows 虚拟机监控程序平台*（Windows Hypervisor Platform），重启后再试。
- 启动器用 `-cpu qemu64,+ssse3,+sse4.1,+sse4.2,+popcnt`：既保留可迁移性，又让 Firefox/Chrome 走上 SSE4 代码路径（`-cpu max` / `-cpu host` 在 WHPX 下会直接崩）。
- 桌面里已关闭动画、索引（tracker）与自动更新，并屏蔽了重复的 SPICE 指针，VNC 下鼠标只保留一个 virtio-tablet。
