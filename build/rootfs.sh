#!/usr/bin/env bash
# Build the guest image: Ubuntu 24.04 GNOME + VS Code + contest stack.
# It deliberately matches the source VM's Ubuntu Noble/GNOME desktop rather than
# producing a minimal Debian/XFCE appliance.
set -euo pipefail

REL=noble
MIRROR=${MIRROR:-https://archive.ubuntu.com/ubuntu}
SECURITY_MIRROR=${SECURITY_MIRROR:-https://security.ubuntu.com/ubuntu}
ROOT=build/rootfs
IMG=build/icpc.qcow2
SIZE=${SIZE:-20G}
USER_NAME=${USER_NAME:-accuber}

apt-get update -qq
apt-get install -y -qq debootstrap qemu-utils curl ca-certificates >/dev/null
need() { command -v "$1" >/dev/null || { echo "missing: $1"; exit 1; }; }
need debootstrap
need qemu-img

rm -rf "$ROOT"
mkdir -p build
debootstrap --arch=amd64 --variant=minbase "$REL" "$ROOT" "$MIRROR"

mount -t proc /proc "$ROOT/proc" 2>/dev/null || true
cat > "$ROOT/etc/apt/sources.list" <<SRC
deb $MIRROR $REL main restricted universe multiverse
deb $MIRROR ${REL}-updates main restricted universe multiverse
deb $SECURITY_MIRROR ${REL}-security main restricted universe multiverse
SRC

cat > "$ROOT/tmp/setup.sh" <<'SETUP'
set -eux
export DEBIAN_FRONTEND=noninteractive
# Match the host contest environment; RTC stays UTC and NTP maintains it.
ln -snf /usr/share/zoneinfo/Asia/Shanghai /etc/localtime
echo Asia/Shanghai > /etc/timezone
apt-get update
apt-get install -y --no-install-recommends software-properties-common
add-apt-repository -y ppa:ondrej/php
# Ubuntu Noble's archive browser package is only a Snap transition package.
# Use Mozilla's maintained DEB build so the offline-ready image contains a
# visible browser without relying on snapd's first-run download.
add-apt-repository -y ppa:mozillateam/ppa
apt-get update
FIREFOX_VERSION="$(apt-cache madison firefox | awk '/mozillateam\/ppa/ {print $3; exit}')"
test -n "$FIREFOX_VERSION"
apt-get install -y --no-install-recommends \
  ubuntu-desktop-minimal gdm3 gnome-shell gnome-session \
  xserver-xorg xserver-xorg-core xserver-xorg-video-vesa xserver-xorg-video-qxl \
  xserver-xorg-video-fbdev dbus-x11 \
  spice-vdagent qemu-guest-agent openssh-server netplan.io network-manager \
  curl ca-certificates gnupg sudo git python3 python3-venv python3-pip dconf-cli \
  nginx mariadb-server php8.2-fpm php8.2-cli php8.2-mbstring php8.2-intl \
  php8.2-curl php8.2-xml php8.2-zip php8.2-gd php8.2-mysql composer unzip \
  build-essential g++ jq sqlite3 poppler-utils fonts-noto-cjk nautilus \
  libnss3 libnspr4 libasound2t64 libgbm1 libxkbcommon0 libgtk-3-0 libdrm2
# Request this exact PPA version; merely installing `firefox` picks Noble's
# snap-transition package and defers a multi-hundred-MB download to first run.
apt-get install -y --no-install-recommends "firefox=$FIREFOX_VERSION"
# VS Code (desktop build)
curl -fsSL https://packages.microsoft.com/keys/microsoft.asc \
  | gpg --dearmour -o /usr/share/keyrings/ms.gpg
echo "deb [arch=amd64 signed-by=/usr/share/keyrings/ms.gpg] https://packages.microsoft.com/repos/code stable main" \
  > /etc/apt/sources.list.d/vscode.list
apt-get update && apt-get install -y code
# Match the source VM's GNOME desktop and automatic accuber login. The local
# image is reachable only through its host-loopback QEMU forward; give the
# account a documented initial password so SSH validation works after install.
id accuber >/dev/null 2>&1 || useradd -m -s /bin/bash accuber
usermod -aG sudo accuber
printf '%s\n' 'accuber:icpc-local' | chpasswd
# Preload the requested competitive-programming extensions into the automatic
# contest account rather than requiring every participant to find/install them.
install_vscode_extension() {
  extension="$1"
  for attempt in $(seq 1 5); do
    if runuser -l accuber -c "HOME=/home/accuber XDG_CONFIG_HOME=/home/accuber/.config XDG_DATA_HOME=/home/accuber/.local/share XDG_CACHE_HOME=/home/accuber/.cache code --install-extension '$extension' --force"; then
      return 0
    fi
    sleep "$attempt"
  done
  echo "failed to install VS Code extension: $extension" >&2
  return 1
}
install_vscode_extension formulahendry.code-runner
install_vscode_extension jamal-alhneidi.cph-jamal
install_vscode_extension ms-vscode.cpptools-extension-pack
#題面是 PDF，直接双击就能看，不用再切浏览器
install_vscode_extension tomoki1207.pdf
# Chromium for /register and contest capture is downloaded by firstboot after
# its Python Playwright environment is created.
# Contest workspace.  Code, statements and per-contest dirs live under ~/icpc;
# the desktop shortcut opens this folder, so the image ships no empty sample.
STACK_DIR="$(cd "$(dirname "$0")" && pwd)/stack"
install -d -o accuber -g accuber -m 755 /home/accuber/icpc
install -o accuber -g accuber -m 644 "$STACK_DIR/workspace/README.md" /home/accuber/icpc/README.md
cat > "/home/accuber/icpc/ICPC-Local-使用说明.html" <<'HTML'
<!doctype html><meta charset="utf-8"><title>ICPC Local 使用说明</title><style>body{font:17px system-ui;max-width:780px;margin:40px auto;line-height:1.65}kbd{background:#eee;border:1px solid #bbb;border-radius:4px;padding:2px 6px}code{background:#f4f4f4;padding:1px 5px;border-radius:4px}</style>
<h1>ICPC Local 使用说明</h1>
<p>比赛入口：<code>http://127.0.0.1/team</code>；题目列表：<code>http://127.0.0.1/team/problems</code>；榜单：<code>http://127.0.0.1/team/scoreboard</code>；设置控制台：<code>http://127.0.0.1:8091/settings</code>；登录：<code>http://127.0.0.1/login</code>。</p>
<h2>比赛工作区在哪里</h2>
<p>所有代码、题面和样例都在 <code>~/icpc</code>（文件管理器里就是「主目录 → icpc」）。每导入一场比赛会多一个 <code>c&lt;比赛号&gt;</code> 子目录，里面有 <code>src/</code>（代码）、<code>statements/</code>（题面 PDF）和 <code>contest.json</code>（题号与题名对照）。桌面的「比赛工作区」快捷方式就是用 VS Code 打开这个目录。</p>
<h2>VS Code 里已经装好的东西</h2>
<ul>
<li>C/C++（<code>ms-vscode.cpptools</code> + 扩展包）：补全、跳转、调试，本机 g++ 直接编译。</li>
<li>Code Runner：右上角三角一键编译运行当前文件。</li>
<li>CPH：把题目样例贴进去做本地对拍。</li>
<li><code>vscode-pdf</code>：双击 <code>statements/</code> 里的 PDF 就能在编辑器里看题，不用切浏览器。</li>
</ul>
<h2>怎么提交</h2>
<p>先 <code>cd</code> 到这场比赛目录，再提交（这样 <code>src/A.cpp</code> 这种相对路径才对）：</p>
<p><code>cd ~/icpc/c2641</code><br><code>submit --problem A src/A.cpp</code></p>
<p>也可以走网页：<code>http://127.0.0.1/team/submit</code> 里点「粘贴代码」贴代码或「上传文件」选文件，题目右上角的 Submit 也是同一个页面。</p>
<h2>窗口、键盘与鼠标</h2>
<ul>
<li>ICPC Local 通过仅限本机回环的 TigerVNC 显示；右 Shift、普通键和鼠标都能直接用。</li>
<li>窗口默认最大化并保留标题栏和任务栏，方便最小化或关闭；桌面只保留一个鼠标指针。</li>
<li><kbd>F12</kbd> 打开 TigerVNC 菜单（里面可切 Full screen、发特殊键）；<kbd>Ctrl</kbd>+<kbd>Alt</kbd>+<kbd>Enter</kbd> 也能直接切换全屏。</li>
<li>窗口大小改变时客机会自动跟随分辨率；若没跟上，按 <kbd>F12</kbd> 菜单里的 “Refresh” 或重新最大化一次。</li>
<li>全屏时 <kbd>Alt</kbd>+<kbd>Tab</kbd> 只在客机内部切换窗口，不会跳到宿主机。</li>
</ul>
<p>VNC 只监听 <code>127.0.0.1:5900</code>，不会暴露到局域网。</p>
HTML
cat > /usr/share/applications/icpc-firefox.desktop <<'DESKTOP'
[Desktop Entry]
Type=Application
Name=Firefox
Comment=Web Browser
Exec=firefox %U
Icon=firefox
Terminal=false
Categories=Network;WebBrowser;
DESKTOP
cat > /usr/share/applications/icpc-workspace.desktop <<'DESKTOP'
[Desktop Entry]
Type=Application
Name=比赛工作区
Comment=用 VS Code 打开 ~/icpc
Exec=code /home/accuber/icpc
Icon=folder
Terminal=false
Categories=Development;Utility;
DESKTOP
cat > /usr/share/applications/icpc-local-help.desktop <<'DESKTOP'
[Desktop Entry]
Type=Application
Name=ICPC Local 使用说明
Comment=工作区、VS Code 扩展、提交方式、窗口与输入说明
Exec=firefox "file:///home/accuber/icpc/ICPC-Local-使用说明.html"
Icon=help-browser
Terminal=false
Categories=Help;
DESKTOP
chown -R accuber:accuber /home/accuber/icpc
# System dconf defaults work for a clean first-login database; don't rely on a
# build-time user dconf blob or the PPA's varying Firefox desktop filename.
install -d -m 755 /etc/dconf/profile /etc/dconf/db/local.d
cat > /etc/dconf/profile/user <<'DCONF'
user-db:user
system-db:local
DCONF
cat > /etc/dconf/db/local.d/00-icpc <<'DCONF'
[org/gnome/shell]
favorite-apps=['icpc-firefox.desktop', 'icpc-sample.desktop', 'com.microsoft.VSCode.desktop', 'icpc-local-help.desktop']

[org/gnome/desktop/session]
idle-delay=uint32 0

[org/gnome/desktop/screensaver]
lock-enabled=false
DCONF
dconf update
# Keep a competition desktop quiet: do not show release-upgrade or periodic apt prompts.
printf 'Prompt=never\n' > /etc/update-manager/release-upgrades
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'APT'
APT::Periodic::Update-Package-Lists "0";
APT::Periodic::Unattended-Upgrade "0";
APT
cat > /etc/apt/apt.conf.d/10periodic <<'APT'
APT::Periodic::Update-Package-Lists "0";
APT::Periodic::Download-Upgradeable-Packages "0";
APT::Periodic::AutocleanInterval "0";
APT
# QEMU forwards host 18090 to this relay. It is reachable from QEMU's private
# guest address, while the QEMU host forward itself remains loopback-only.
cat > /etc/nginx/conf.d/qojconsole-relay.conf <<'NGINX'
server {
  listen 0.0.0.0:8091;
  server_name _;
  location / {
    proxy_pass http://127.0.0.1:8090;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Host $http_host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
  }
}
NGINX

# QEMU user networking presents a virtio NIC as enp0s2.  A debootstrap
# desktop has no pre-existing connection profile, so explicitly request DHCP.
mkdir -p /etc/netplan
cat > /etc/netplan/01-qemu-dhcp.yaml <<'NETPLAN'
network:
  version: 2
  renderer: NetworkManager
  ethernets:
    qemu-virtio:
      match:
        name: "en*"
      dhcp4: true
      dhcp6: false
NETPLAN
chmod 600 /etc/netplan/01-qemu-dhcp.yaml
# qemu-vdagent provides host clipboard integration under Xorg.  Force Xorg
# because GNOME Wayland leaves both host→guest and guest→host clipboard stale.
sed -ri 's/^[[:space:]]*#[[:space:]]*WaylandEnable[[:space:]]*=.*/WaylandEnable=false/; s/^[[:space:]]*#[[:space:]]*AutomaticLoginEnable[[:space:]]*=.*/AutomaticLoginEnable=true/; s/^[[:space:]]*#[[:space:]]*AutomaticLogin[[:space:]]*=.*/AutomaticLogin=accuber/' /etc/gdm3/custom.conf
systemctl enable NetworkManager gdm3 nginx mariadb ssh
SETUP

# --- DOMjudge 8.2.3 from source (same version the dev VM runs) ---
cat > "$ROOT/tmp/domjudge.sh" <<'DJ'
set -eux
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq software-properties-common
add-apt-repository -y ppa:ondrej/php
apt-get update -qq
apt-get install -y -qq curl ca-certificates build-essential \
  libboost-dev libssl-dev libcurl4-openssl-dev libcgroup-dev pkg-config \
  php8.2-cli php8.2-fpm php8.2-mysql php8.2-intl php8.2-gd php8.2-curl \
  php8.2-xml php8.2-zip php8.2-mbstring php8.2-bcmath \
  nginx mariadb-server python3 python3-venv python3-pip \
  python3-yaml python3-requests zip unzip linux-image-generic >/dev/null
cd /tmp
curl -fsSLO https://www.domjudge.org/releases/domjudge-8.2.3.tar.gz
tar xzf domjudge-8.2.3.tar.gz
cd domjudge-8.2.3
./configure --prefix=/opt/domjudge --with-domserver-php=8.2 --disable-doc-build --with-domjudge-user=root
make domserver -j"$(nproc)"
make install-domserver
apt-get install -y -qq acl
printf '#!/bin/sh\nexit 101\n' > /usr/sbin/policy-rc.d && chmod +x /usr/sbin/policy-rc.d
mkdir -p /run/mysqld && chown mysql:mysql /run/mysqld
mysqld_safe --skip-networking >/var/log/mysqld-start.log 2>&1 &
for i in $(seq 90); do [ -S /run/mysqld/mysqld.sock ] && break; sleep 1; done
cd /opt/domjudge/domserver
bin/dj_setup_database genpass
yes n | bin/dj_setup_database -s install   # schema only, no example contest
mysqladmin shutdown || true
rm -f /usr/sbin/policy-rc.d
# nginx uses DOMjudge's dedicated FPM socket, not Ubuntu's default www pool.
# Installing DOMjudge does not activate this pool automatically.
test -f /opt/domjudge/domserver/etc/domjudge-fpm.conf
ln -sf /opt/domjudge/domserver/etc/domjudge-fpm.conf /etc/php/8.2/fpm/pool.d/domjudge.conf
php-fpm8.2 -t
# policy-rc.d prevents package postinst from enabling FPM during image baking.
# DOMjudge's nginx upstream needs the pool socket immediately after first boot.
systemctl enable php8.2-fpm
DJ
chroot "$ROOT" /bin/bash /tmp/domjudge.sh

chroot "$ROOT" /bin/bash /tmp/setup.sh
# copy the contest stack assembled in this repository (see build/stack/)
if [ -d build/stack ]; then
  cp -a build/stack "$ROOT/tmp/stack"
  chroot "$ROOT" /bin/bash /tmp/stack/firstboot.sh
fi
if mountpoint -q "$ROOT/proc"; then
  umount -l "$ROOT/proc"
fi

# bake the rootfs into a real ext4 image, then convert to a (compressed) qcow2
rm -f build/rootfs.img "$IMG"
truncate -s "$SIZE" build/rootfs.img
mkfs.ext4 -q -F -L ICPC -d build/rootfs build/rootfs.img
qemu-img convert -f raw -O qcow2 -c build/rootfs.img "$IMG"
rm -f build/rootfs.img build/vmlinuz build/initrd.img
K=$(ls -1 build/rootfs/boot/vmlinuz-* | sort -V | tail -1)
I=$(ls -1 build/rootfs/boot/initrd.img-* | sort -V | tail -1)
cp "$K" build/vmlinuz && cp "$I" build/initrd.img
# The rootfs build runs with sudo; the following split/upload Actions run as
# the normal runner user and must be able to read every release asset.
chmod a+r "$IMG" build/vmlinuz build/initrd.img
# The split step duplicates the qcow2 into release parts. Free the expanded
# rootfs now so GitHub's hosted runner has space for those verified parts.
rm -rf "$ROOT"
echo "image baked: $(du -h "$IMG" | cut -f1) qcow2 + kernel $(basename "$K")"
