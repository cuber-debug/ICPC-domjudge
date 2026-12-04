#!/usr/bin/env bash
# Replace only the navbar countdown (whole-second ticker) and clear the Twig cache.
# Use this when the only symptom is a fractional clock such as 3:59:19.6115999221.
# For the full set of fixes use tools/deploy-stack.sh instead.
set -euo pipefail

SRC="${ICPC_SRC:-https://raw.githubusercontent.com/cuber-debug/ICPC-domjudge/main/build/stack/overlay/domserver/webapp/templates/partials/menu_countdown.html.twig}"
TARGET=/opt/domjudge/domserver/webapp/templates/partials/menu_countdown.html.twig

[ "$(id -u)" = 0 ] || { echo "run with sudo" >&2; exit 1; }
[ -f "$TARGET" ] || { echo "missing $TARGET" >&2; exit 1; }

tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT
for i in 1 2 3 4 5; do
    if curl -fsSL --max-time 45 "$SRC" -o "$tmp" && grep -q "window.updateClock = tick" "$tmp"; then
        break
    fi
    echo "[tick] retry $i"
    sleep 2
done
grep -q "window.updateClock = tick" "$tmp" || { echo "[tick] could not download the fixed partial" >&2; exit 1; }

cp -a "$TARGET" "$TARGET.bak-tick-$(date +%Y%m%d%H%M%S)"
install -m 644 "$tmp" "$TARGET"
chown www-data:www-data "$TARGET"
sudo -u www-data /usr/bin/php8.2 /opt/domjudge/domserver/webapp/bin/console cache:clear >/dev/null 2>&1 || true
echo "[tick] installed; reload the page and the clock should read h:mm:ss"
