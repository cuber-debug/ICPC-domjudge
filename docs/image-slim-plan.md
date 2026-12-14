# ICPC Local 镜像优化方案（可实施性审计文档）

> 目标：保住完整桌面体验（GNOME + Firefox + VS Code）的前提下砍体积、提流畅度。
> 本文基于对 `build/rootfs.sh`、`build/split.sh`、`.github/workflows/build.yml`、安装器启动脚本（run-me.bat）和现有镜像的实际审计，逐条标注「已实现 / 可做 / 需改代码」。

## 现状审计结论（先看这个）

| 方案条目 | 现状 | 结论 |
|---|---|---|
| 1a. apt clean + 删 lists + fstrim | **已实现**（rootfs.sh 在 mkfs 前清理 apt 列表/缓存、日志、tmp、非中英 locale） | ✅ 已完成 |
| 1b. qcow2 zstd 压缩 | **已实现**：`qemu-img convert -c -o compression_type=zstd`（QEMU ≥7.1 支持，本机/捆绑 QEMU 11.x 均满足） | ✅ 已完成 |
| 2a. gnome-core 替代 ubuntu-desktop-minimal | 已用 `ubuntu-desktop-minimal` + 显式 gnome-shell/gdm3（rootfs.sh:49-51），不是全家桶 | ⚠️ 收益有限（minimal 已经砍过一轮），可再试但不保证大头 |
| 2b. 去 snap 化（Firefox 走 DEB） | **已经做了**（rootfs.sh:44-66，mozillateam PPA + 锁版本安装） | ✅ 无需再做 |
| 2c. 删 LibreOffice/Thunderbird/GNOME Games | **没装过**（debootstrap minbase + 显式包清单，从未引入） | ✅ 无需再做 |
| 2d. localepurge 清语言包 | 未做 | ✅ 可加，预计省几百 MB |
| 3a. virtio 磁盘/网卡 | **已经是 virtio**（run-me.bat：`if=virtio` + `virtio-net-pci` + `virtio-vga`） | ✅ 无需改 |
| 3b. zram | 未装 | ✅ 可加（zram-tools，firstboot 或 rootfs 均可） |
| 4. stack.zip 增量更新 | 已有热同步脚本（build/guest_sync.py，往 VM 推 stack 文件+重启服务），但**安装器还没有"只更 stack"的通道** | ⚠️ 需要给 installer.py 加一条下载通道，工作量中等 |

**重要事实**：当前发行镜像 `icpc.qcow2` 实际磁盘占用只有 **5.64 GiB**（虚拟 20G，qcow2 已压缩）。
用户说的「每次发版下 20G」不成立——分卷是 1900M×3 + 内核 + initrd + 安装器，总下载约 **5.7G**。
所以优化空间是「5.6G → 3~4G」（zstd + localepurge + apt 清理），而不是「20G → 7G」。

---

## 一、发布管线压缩（收益最大，零功能损失）

### 1.1 rootfs.sh 末尾加清理（第 296 行 `rm -rf "$ROOT"` 之前）

```bash
# --- slim the image before conversion ---
# 清 apt 缓存和列表（镜像里不需要）
chroot "$ROOT" /bin/bash -c 'apt-get clean && rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/*.deb'
# 清日志和临时文件
chroot "$ROOT" /bin/bash -c 'rm -rf /var/log/*.log /var/log/journal/* /tmp/* /var/tmp/* 2>/dev/null || true'
# fstrim 前必须先挂 rootfs.img——但 mkfs.ext4 -d 之后 rootfs 已经进镜像，
# 所以清理必须放在 mkfs 之前、chroot 之后（见 1.2 的顺序修正）
```

**顺序问题**：当前 rootfs.sh 的流程是 chroot 完 → `mkfs.ext4 -d build/rootfs build/rootfs.img` → convert。
清理必须在 **mkfs 之前**（对 build/rootfs 目录树），所以正确位置是第 268-271 行（umount /proc）之后、第 274 行（truncate/mkfs）之前，直接操作 `$ROOT` 目录，不需要再 chroot：

```bash
# --- slim before baking (must be BEFORE mkfs.ext4 -d) ---
rm -rf "$ROOT/var/lib/apt/lists"/*
rm -rf "$ROOT/var/cache/apt/archives"/*.deb
rm -rf "$ROOT/var/log"/*
rm -rf "$ROOT/tmp"/* "$ROOT/var/tmp"/*
# localepurge 效果的等价物：删掉未使用的语言包（保留 en + zh_CN）
find "$ROOT/usr/share/locale" -mindepth 1 -maxdepth 1 -type d \
  ! -name 'en*' ! -name 'zh_CN' ! -name 'zh_Hans*' -exec rm -rf {} + 2>/dev/null || true
find "$ROOT/usr/share/help" -mindepth 1 -maxdepth 1 -type d ! -name 'en*' ! -name 'zh*' -exec rm -rf {} + 2>/dev/null || true
find "$ROOT/usr/share/man" -mindepth 2 -maxdepth 2 -type d ! -name en ! -name zh_CN -exec rm -rf {} + 2>/dev/null || true
```

### 1.2 qemu-img convert 换 zstd（第 277 行）

```bash
# 旧：qemu-img convert -f raw -O qcow2 -c build/rootfs.img "$IMG"
qemu-img convert -f raw -O qcow2 -c -o compression_type=zstd build/rootfs.img "$IMG"
```

**兼容性检查（已确认）**：
- 构建端：GitHub Actions ubuntu-24.04 的 qemu-utils ≥ 8.x，支持 zstd ✅
- 运行端：用户的 QEMU 11.1.0 ✅（zstd 压缩需要 QEMU ≥ 7.1 读取）
- **注意**：安装器用户如果自己带了更老的 QEMU 会读不了 zstd 镜像。安装器捆绑的是 `qemu-w64-setup-20260811.exe`（11.x），没问题。
- 预期收益：zstd 比 zlib 大约再省 20-30%（5.64G → 约 4.2-4.6G）

### 1.3 fstrim/zerofree 说明

`mkfs.ext4 -d` 从目录树新建文件系统，**不存在"空洞"问题**（不像运行过的镜像），所以 zerofree/virt-sparsify 没有必要——这是对"二次发版重新打包已用镜像"场景的优化，本仓库每次都是全量重建，跳过即可。文档里说明白，避免别的 agent 白做。

---

## 二、桌面瘦身（大部分已实现，剩余可做的很少）

审计结果：**方案 2 里的大头（去 snap、删 LibreOffice）在这份 rootfs.sh 里已经是现状**。

- Firefox 从一开始就是 mozillateam PPA 的 DEB（还锁了版本），没有 snapd 依赖 ✅
- 包清单是显式的 `--no-install-recommends`，LibreOffice/Thunderbird/GNOME Games/gnome-tour 从未进入镜像 ✅
- `ubuntu-desktop-minimal` 本身就剔除了游戏/帮助/示例

**还能做的**（收益几百 MB 量级，不是 1-2G）：

### 2.1 localepurge（见 1.1 的 find 命令，不用装包，直接删目录更干净）

### 2.2 gnome-core vs ubuntu-desktop-minimal（可选，谨慎）

`ubuntu-desktop-minimal` 会拉 `gnome-control-center`、`gnome-software`、`ubuntu-desktop-minimal` 元包依赖等。换 `gnome-core` 大约省 200-400MB，但会失去"设置"里的一些面板，风险是第一次启动桌面外观变化（用户感知）。**建议先做 1 的压缩和 2.3 的 zram，这条留作观察项**，如果还要更小再动。

### 2.3 已确认无需做的事（写进文档防止另一个 agent 重做）

- ❌ 去 snap 化 —— 从未 snap
- ❌ 删 LibreOffice / Thunderbird / Games —— 从未装
- ❌ 换 VNC 为 SPICE/RDP —— VNC 回环是刻意选择（README 写明）

---

## 三、流畅度（virtio 已就位，zram 值得加）

### 3.1 virtio 已确认（无需改）

`run-me.bat`：`-drive if=virtio` + `-device virtio-net-pci` + `-device virtio-vga` + q35 + WHPX 加速。
不是 IDE，不存在"卡成幻灯片"的盘瓶颈。**文档要明确记录这一点**，防止另一个 agent 去"优化"已经正确的东西。

### 3.2 zram（可做，8G 内存下有意义）

GNOME + Firefox + VS Code + DOMjudge judge 进程并发时确实会顶到 swap。当前镜像**没有配置任何 swap**（rootfs.sh/firstboot.sh 均无），内存压力大时直接 OOM 风险比慢 swap 更糟。

做法（rootfs.sh 的 setup.sh 里加一行安装，firstboot.sh 里加启用）：

```bash
# setup.sh 包清单加：zram-tools
apt-get install -y --no-install-recommends ... zram-tools

# firstboot.sh（或 setup.sh 直接写配置）：
cat > /etc/default/zramswap <<'ZRAM'
ALGO=zstd
PERCENT=50
ZRAM
systemctl enable zramswap.service
```

8G 内存 → 4G zram（zstd 压缩），比无 swap 强，比落盘 swap 快一个量级。

### 3.3 VNC（保留现状）

回环 VNC + TigerVNC viewer 的参数已经是精心调过的（CompressLevel=0 + QualityLevel=6），不动。

---

## 四、stack 增量更新（价值最大，工作量中等）

### 4.1 现状

- `build/guest_sync.py`（刚提交的）：把 `build/stack/{qojconsole,qojjudge,overlay,etc}` 推进**开发 VM**，清 twig 缓存，重启服务。开发链路已通。
- **安装器（installer/installer.py）没有"只更新 stack"的通道**：用户要更新只能重下整个镜像。

### 4.2 建议设计（给另一个 agent 的实施指引）

```
release 资产新增：
  stack.zip            (~几 MB，build/stack/ 的 zip)
  SHA256SUMS           (已有，加 stack.zip 条目)

installer.py 新增动作："更新比赛组件（保留数据）"
  1. 下载 stack.zip + SHA256SUMS，校验
  2. 解压到 <ICPC-Local>/stack-new/
  3. 通过 QEMU 的 hostfwd SSH (127.0.0.1:18022, accuber/icpc-local) 推送：
     - stack/qojconsole/qojconsole.py → /opt/qojconsole/
     - stack/qojjudge/qojjudge.py     → /opt/qojjudge/
     - stack/overlay/**               → /opt/domjudge/domserver/webapp/**
     - stack/etc/icpc-version         → /etc/icpc-version
     - stack/etc/nginx/domjudge       → /etc/nginx/sites-enabled/domjudge
  4. 客机内: php bin/console cache:clear --env=prod; systemctl restart qojconsole qojjudge
  5. 写版本标记，UI 显示"已更新到 vX.Y.Z（镜像仍是 vA.B.C）"
```

**关键文件**（实施时参考）：
- 参考实现：`build/guest_sync.py`（paramiko 推送 + sudo install + md5 校验，已验证可用）
- QEMU SSH：hostfwd `127.0.0.1:18022 → 客机 22`，账号 `accuber`，密码 `icpc-local`
- twig 缓存清理是必须步骤，跳过会导致模板改动不生效
- 版本协商：installer 应比较 `/etc/icpc-version` 与 stack.zip 里的版本，仅当 stack 版本 ≥ 镜像版本时才推（避免旧 stack 覆盖新镜像）

**工作量估计**：installer.py 加 ~150 行（下载+校验+SSH 推送），build.yml 加一个 zip 产物，首次实现半天，收益是"用户日常更新 < 10MB"。

---

## 五、实施顺序（修正版）

1. **管线压缩**（1.1 清理 + 1.2 zstd）：已实施（rootfs.sh 两处，下次发版生效，预期 5.6G → 约 3.5-4G）
2. **zram**（3.2）：rootfs.sh + firstboot.sh 各几行，需一次完整构建验证
3. **stack 增量更新**（4）：installer.py + build.yml，工作量最大，价值也最大
4. **gnome-core 替换**（2.2）：观察项，前三条做完后看还需要不要

## 六、验收标准

- [ ] `python3 build/verify_stack.py` 通过（清理逻辑别破坏现有断言；zstd 改动不影响 verify）
- [ ] 构建产物 `qemu-img info` 显示 `compression type: zstd`
- [ ] 新镜像在 QEMU 11.1.0 下能启动（用 run-me.bat 试装一次）
- [ ] 桌面功能不回退：GNOME 登录、Firefox、VS Code、赛题 PDF、~/icpc 工作区齐全
- [ ] guest_sync.py 推送新 stack 后 pulse token 为 6 段格式、/public 返回 200
- [ ] 发布产物总体积比 v0.3.7 下降 ≥ 25%

## 七、本仓库的既有约束（务必遵守）

- verify_stack.py 是所有改动的门禁，改 rootfs.sh/模板/nginx 后必须跑它
- 内核与模块版本一致性检查（rootfs.sh:285-290）不能删
- GitHub Actions 有 `timeout-minutes: 45`（build.yml:16），构建日志显示最快 22 分钟，改动不要引入新的慢步骤
- release job 的 `download-artifact` 5.27GB 卡住问题**已修**：release job 加 `timeout-minutes: 45`，image/installer 的 `upload-artifact` 加 `compression-level: 0`（qcow2 分卷和 exe 本身已压缩）
