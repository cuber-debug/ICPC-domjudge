#!/usr/bin/env bash
# fix-timezone.sh -- make PHP agree with the guest's own clock.
#
# debootstrap leaves php.ini at date.timezone = UTC while the OS runs in, say,
# Asia/Shanghai (+0800).  DOMjudge formats every contest time with PHP's zone,
# so the scoreboard header, the submission list and the settings page all drift
# by the whole offset.
#
# Two traps this script exists to survive:
#   * a commented ";date.timezone =" further down makes a naive grep believe the
#     value is already right while PHP still answers UTC;
#   * an image can carry several PHP versions (the VMware build has 8.3 as the
#     CLI and 8.2 as DOMjudge's FPM), so patching one of them proves nothing.
# Hence: normalise every version and SAPI, add a conf.d override (parsed after
# php.ini, so it wins), then check each interpreter and fail loudly.
set -uo pipefail
say() { printf '[tz] %s\n' "$*"; }

TZNAME=$(timedatectl show -p Timezone --value 2>/dev/null || true)
[ -z "${TZNAME:-}" ] && TZNAME=$(cat /etc/timezone 2>/dev/null || true)
[ -z "${TZNAME:-}" ] && TZNAME=$(readlink -f /etc/localtime 2>/dev/null | sed 's|.*/zoneinfo/||')
say "os timezone: ${TZNAME:-unknown} ($(date '+%Y-%m-%d %H:%M:%S %Z'))"

if [ -z "${TZNAME:-}" ] || [ "$TZNAME" = "UTC" ] || [ "$TZNAME" = "Etc/UTC" ]; then
  say "the guest clock is UTC - nothing to reconcile"
  exit 0
fi

STAMP=$(date +%Y%m%d-%H%M%S)
VERSIONS=$(ls -1 /etc/php 2>/dev/null | grep -E '^[0-9]+\.[0-9]+$' || true)
[ -z "$VERSIONS" ] && { say "no /etc/php/<version> directories found"; exit 1; }
say "php versions on this image: $(echo $VERSIONS | tr '\n' ' ')"

for ver in $VERSIONS; do
  # 1. one authoritative line per php.ini
  for sapi in fpm cli apache2; do
    ini="/etc/php/$ver/$sapi/php.ini"
    [ -f "$ini" ] || continue
    cp -a "$ini" "$ini.bak-tz-$STAMP"
    before=$(grep -cE '^[[:space:]]*;?[[:space:]]*date\.timezone[[:space:]]*=' "$ini" || true)
    sed -i -E '/^[[:space:]]*;?[[:space:]]*date\.timezone[[:space:]]*=/d' "$ini"
    printf '\n; set by ICPC Local from the guest clock\ndate.timezone = %s\n' "$TZNAME" >> "$ini"
    say "$ver/$sapi: php.ini normalised (${before:-0} line(s) replaced)"
  done
  # 2. conf.d is parsed after php.ini, so this is the line that decides
  for sapi in fpm cli apache2; do
    dir="/etc/php/$ver/$sapi/conf.d"
    [ -d "$dir" ] || continue
    printf '; set by ICPC Local from the guest clock\ndate.timezone = %s\n' "$TZNAME" \
      > "$dir/zzzz-qoj-timezone.ini"
    say "$ver/$sapi: conf.d override written (zzzz-qoj-timezone.ini)"
  done
done

systemctl restart php8.2-fpm 2>/dev/null && say "php8.2-fpm restarted"
systemctl list-units --type=service --state=running 2>/dev/null | grep -oE 'php[0-9.]+-fpm' | sort -u | while read -r unit; do
  systemctl restart "$unit" 2>/dev/null && say "$unit restarted"
done
sudo -u www-data /usr/bin/php8.2 /opt/domjudge/domserver/webapp/bin/console cache:clear >/dev/null 2>&1 \
  && say "twig cache cleared"

# 3. prove it, per interpreter
bad=0
say "verify:"
for ver in $VERSIONS; do
  bin="/usr/bin/php$ver"
  [ -x "$bin" ] || bin=$(command -v "php$ver" 2>/dev/null || true)
  [ -x "${bin:-}" ] || continue
  got=$("$bin" -r 'echo ini_get("date.timezone");' 2>/dev/null)
  mark=ok; [ "$got" = "$TZNAME" ] || { mark=WRONG; bad=1; }
  say "  php$ver cli=$got $mark"
  fpmbin="/usr/sbin/php-fpm$ver"
  [ -x "$fpmbin" ] || fpmbin=$(command -v "php-fpm$ver" 2>/dev/null || true)
  if [ -x "${fpmbin:-}" ]; then
    fpm=$("$fpmbin" -i 2>/dev/null | grep -m1 '^date.timezone' | sed 's/.*=> *//;s/ *=>.*//')
    mark=ok; [ "$fpm" = "$TZNAME" ] || { mark=WRONG; bad=1; }
    say "  php$ver fpm=$fpm $mark"
  fi
done
say "expected $TZNAME ($(date '+%Y-%m-%d %H:%M:%S %Z'))"
if [ "$bad" = 1 ]; then
  say "STILL WRONG - an interpreter disagrees; check its --ini scan dir"
  exit 1
fi
