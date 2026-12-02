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
  curl ca-certificates gnupg sudo git python3 python3-venv python3-pip \
  nginx mariadb-server php8.2-fpm php8.2-cli php8.2-mbstring php8.2-intl \
  php8.2-curl php8.2-xml php8.2-zip php8.2-gd php8.2-mysql composer unzip \
  build-essential g++ jq sqlite3 poppler-utils fonts-noto-cjk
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
