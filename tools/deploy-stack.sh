#!/usr/bin/env bash
# deploy-stack.sh -- put the repository's live stack into this guest and re-seed.
#
#   sudo bash deploy-stack.sh
#
# The board logic (who counts as starred, how runs are mapped onto DOMjudge,
# which nginx routes exist) lives in build/stack.  A guest that was installed
# from an older image keeps its old copy no matter how many SQL patches are
# applied, which is why the scoreboard kept disagreeing with the source.
# This script installs the current code, then re-seeds the Sichuan contest.
#
# Backs up /opt/qoj* and the webapp overlay before touching them.

set -uo pipefail

REPO=cuber-debug/ICPC-domjudge
BRANCH=main
TGZ=https://github.com/$REPO/archive/refs/heads/$BRANCH.tar.gz
RAW=https://raw.githubusercontent.com/$REPO/$BRANCH
WEBAPP=/opt/domjudge/domserver/webapp
STAMP=$(date +%Y%m%d-%H%M%S)
WORK=$(mktemp -d /tmp/icpc-src.XXXXXX)

say()  { printf '[deploy] %s\n' "$*"; }
warn() { printf '[deploy] !! %s\n' "$*"; }
die()  { printf '[deploy] !! %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "run me with sudo"
command -v curl >/dev/null || die "curl is missing"

# ------------------------------------------------------------------ 1. download
say "fetching $REPO@$BRANCH"
fetch() {                             # tarball, then codeload, both with retries
  local url
  for url in "$1" "https://codeload.github.com/$REPO/tar.gz/refs/heads/$BRANCH"; do
    for attempt in 1 2 3 4 5; do
      if curl -fsSL --retry 3 --retry-all-errors --retry-delay 2 \
              --connect-timeout 20 --max-time 300 -o "$WORK/src.tgz" "$url"; then
        [ -s "$WORK/src.tgz" ] && return 0
      fi
      say "  attempt $attempt on $url failed, retrying"
      sleep $attempt
    done
  done
  return 1
}
fetch "$TGZ" || die "download failed (github unreachable from this guest)"
tar -xzf "$WORK/src.tgz" -C "$WORK" || die "unpack failed"
SRC=$(find "$WORK" -maxdepth 4 -type d -path "*/build/stack" | head -1)
[ -n "$SRC" ] || die "no build/stack in the archive"
say "source: $SRC"

# -------------------------------------------------------------------- 2. backup
B=/root/icpc-stack-backup-$STAMP
mkdir -p "$B"
for d in /opt/qojconsole /opt/qojmirror /opt/qojjudge /opt/qojcapture /opt/qojportal; do
  [ -d "$d" ] && tar -czf "$B/$(basename "$d").tgz" -C "$(dirname "$d")" "$(basename "$d")" 2>/dev/null
done
tar -czf "$B/webapp-overlay.tgz" -C "$WEBAPP" src templates public 2>/dev/null
cp -a /etc/nginx/sites-available/domjudge "$B/nginx-domjudge" 2>/dev/null
say "backup: $B"

# ------------------------------------------------------------------- 3. install
install_tree() {                      # $1 src dir, $2 dest dir
  local src=$1 dest=$2
  [ -d "$src" ] || return 0
  mkdir -p "$dest"
  ( cd "$src" && find . -type f ! -path '*/__pycache__/*' -print0 |
      while IFS= read -r -d '' f; do
        install -D -m 644 "$f" "$dest/${f#./}"
      done )
}
for pair in "qojconsole /opt/qojconsole" "qojmirror /opt/qojmirror" \
            "qojjudge /opt/qojjudge" "qojcapture /opt/qojcapture" \
            "qojportal /opt/qojportal"; do
  set -- $pair
  install_tree "$SRC/$1" "$2"
done
install -m 755 "$SRC/usr/local/bin/submit" /usr/local/bin/submit 2>/dev/null
say "python services installed"

if [ -d "$SRC/overlay/domserver/webapp" ]; then
  ( cd "$SRC/overlay/domserver/webapp" && find . -type f -print0 |
      while IFS= read -r -d '' f; do
        install -D -m 644 "$f" "$WEBAPP/${f#./}"
      done )
  chown -R www-data:www-data "$WEBAPP/src" "$WEBAPP/templates" "$WEBAPP/public" 2>/dev/null
  say "webapp overlay installed"
fi

install -m 644 "$SRC/etc/nginx/domjudge" /etc/nginx/sites-available/domjudge 2>/dev/null
for u in "$SRC"/etc/systemd/system/*.service "$SRC"/etc/systemd/system/*.timer; do
  [ -f "$u" ] && install -m 644 "$u" /etc/systemd/system/
done
[ -d "$SRC/etc/udev/rules.d" ] && install -m 644 "$SRC"/etc/udev/rules.d/*.rules /etc/udev/rules.d/ 2>/dev/null
say "nginx site + units installed"

# ------------------------------------------------------------------- 4. restart
systemctl daemon-reload
systemctl restart qojconsole 2>/dev/null && say "qojconsole restarted"
systemctl restart qojjudge   2>/dev/null && say "qojjudge restarted"
if nginx -t >/dev/null 2>&1; then systemctl reload nginx && say "nginx reloaded"; else warn "nginx -t failed, site file kept"; fi
sudo -u www-data /usr/bin/php8.2 "$WEBAPP/bin/console" cache:clear >/dev/null 2>&1 && say "twig cache cleared"

# ------------------------------------------------------------------- 5. re-seed
curl -fsSL --max-time 120 "$RAW/tools/fix-sichuan.sh" -o "$WORK/fix-sichuan.sh" || die "cannot fetch fix-sichuan.sh"
say "re-seeding the Sichuan contest with the new code"
bash "$WORK/fix-sichuan.sh"

rm -rf "$WORK"
say "done -- reload the scoreboard"
