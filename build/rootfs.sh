#!/usr/bin/env bash
# Build the guest image: Debian 12 + XFCE + VS Code + Chromium + our contest stack.
# Run as root on a Debian/Ubuntu host with debootstrap. Output: build/icpc.qcow2
set -euo pipefail

REL=bookworm
MIRROR=${MIRROR:-https://mirrors.tuna.tsinghua.edu.cn/debian}
ROOT=build/rootfs
IMG=build/icpc.qcow2
SIZE=${SIZE:-6G}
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
deb $MIRROR $REL main contrib non-free non-free-firmware
deb $MIRROR ${REL}-updates main contrib non-free non-free-firmware
deb $MIRROR-security ${REL}-security main contrib non-free non-free-firmware
SRC

cat > "$ROOT/tmp/setup.sh" <<'SETUP'
set -eux
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends \
  xfce4 xfce4-terminal lightdm-gtk-greeter lightdm \
  xserver-xorg xserver-xorg-core xserver-xorg-video-vesa xserver-xorg-video-qxl \
  xserver-xorg-video-fbdev xinit xterm dbus-x11 \
  chromium spice-vdagent qemu-guest-agent \
  curl ca-certificates gnupg sudo git python3 python3-venv python3-pip \
  nginx mariadb-server php8.2-fpm php8.2-cli php8.2-mbstring php8.2-intl \
  php8.2-curl php8.2-xml php8.2-zip php8.2-gd php8.2-mysql composer unzip \
  build-essential g++ jq sqlite3 poppler-utils fonts-noto-cjk
# VS Code (desktop build)
curl -fsSL https://packages.microsoft.com/keys/microsoft.asc \
  | gpg --dearmour -o /usr/share/keyrings/ms.gpg
echo "deb [arch=amd64 signed-by=/usr/share/keyrings/ms.gpg] https://packages.microsoft.com/repos/code stable main" \
  > /etc/apt/sources.list.d/vscode.list
apt-get update && apt-get install -y code
# autologin + clipboard daemon
sed -i 's/^#\?autologin-user=.*/autologin-user=accuber/' /etc/lightdm/lightdm.conf || true
systemctl enable lightdm nginx mariadb
SETUP

# --- DOMjudge 8.2.3 from source (same version the dev VM runs) ---
cat > "$ROOT/tmp/domjudge.sh" <<'DJ'
set -eux
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq curl ca-certificates build-essential \
  libboost-dev libssl-dev libcurl4-openssl-dev libcgroup-dev pkg-config \
  php8.2-cli php8.2-fpm php8.2-mysql php8.2-intl php8.2-gd php8.2-curl \
  php8.2-xml php8.2-zip php8.2-mbstring php8.2-bcmath \
  nginx mariadb-server python3 python3-venv python3-pip \
  python3-yaml python3-requests zip unzip linux-image-amd64 >/dev/null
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
yes n | bin/dj_setup_database -s install || true   # schema only, no example contest
mysqladmin shutdown || true
DJ
chroot "$ROOT" /bin/bash /tmp/domjudge.sh

chroot "$ROOT" /bin/bash /tmp/setup.sh
# copy the contest stack assembled in this repository (see build/stack/)
if [ -d build/stack ]; then
  cp -a build/stack "$ROOT/tmp/stack"
  chroot "$ROOT" /bin/bash /tmp/stack/firstboot.sh || echo "firstboot deferred"
fi
umount "$ROOT/proc" 2>/dev/null || true

# bake the rootfs into a real ext4 image, then convert to a (compressed) qcow2
rm -f build/rootfs.img "$IMG"
truncate -s "$SIZE" build/rootfs.img
mkfs.ext4 -q -F -L ICPC -d build/rootfs build/rootfs.img
qemu-img convert -f raw -O qcow2 -c build/rootfs.img "$IMG"
rm -f build/rootfs.img build/vmlinuz build/initrd.img
K=$(ls -1 build/rootfs/boot/vmlinuz-* | sort -V | tail -1)
I=$(ls -1 build/rootfs/boot/initrd.img-* | sort -V | tail -1)
cp "$K" build/vmlinuz && cp "$I" build/initrd.img
echo "image baked: $(du -h "$IMG" | cut -f1) qcow2 + kernel $(basename "$K")"
