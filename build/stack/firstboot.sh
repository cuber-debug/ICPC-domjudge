#!/bin/bash
# Runs once inside the guest image: install the contest stack taken from the
# VM we developed on (see build/stack/).
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
USER_NAME=accuber

id "$USER_NAME" >/dev/null 2>&1 || useradd -m -s /bin/bash "$USER_NAME"

# service code
for d in qojconsole qojmirror qojjudge qojcats qojportal; do
  mkdir -p "/opt/$d"
  cp -a "$HERE/$d/." "/opt/$d/"
done

# python环境（服务用）
VENV=/home/$USER_NAME/.qojenv
if [ ! -x "$VENV/bin/python" ]; then
  python3 -m venv "$VENV"
  "$VENV/bin/pip" install -q --index-url https://pypi.tuna.tsinghua.edu.cn/simple \
    flask pymysql requests beautifulsoup4 lxml pyyaml curl_cffi playwright
fi

# systemd units
install -m 644 "$HERE"/etc/systemd/system/qoj*.service /etc/systemd/system/
install -m 644 "$HERE"/etc/systemd/system/qoj*.timer /etc/systemd/system/
systemctl daemon-reload

# nginx
install -m 644 "$HERE/etc/nginx/domjudge" /etc/nginx/sites-available/domjudge
ln -sf /etc/nginx/sites-available/domjudge /etc/nginx/sites-enabled/domjudge
install -m 644 "$HERE/etc/nginx/conf.d/upload.conf" /etc/nginx/conf.d/upload.conf
rm -f /etc/nginx/sites-enabled/default

# config template (host name / QOJ contest are filled in by the user in the console)
mkdir -p /etc/qojmirror
[ -f /etc/qojmirror/config.json ] || cp "$HERE/config.sample.json" /etc/qojmirror/config.json

# CLI helpers
install -m 755 "$HERE/usr/local/bin/submit" /usr/local/bin/submit
install -m 755 "$HERE/usr/local/bin/qojbackup" /usr/local/bin/qojbackup

for u in qojconsole qojmirror qojjudge qojcats.timer qojofficial.timer qojbackup.timer; do
  systemctl enable "$u" 2>/dev/null || true
done
chown -R "$USER_NAME:$USER_NAME" "/home/$USER_NAME/.qojenv"
echo "stack installed"
