#!/usr/bin/env bash
# fix-timezone.sh -- make PHP agree with the guest's own clock.
#
# debootstrap leaves php.ini at date.timezone = UTC while the OS runs in, say,
# Asia/Shanghai (+0800).  DOMjudge formats every contest time with PHP's zone,
# so the scoreboard header, the submission list and the settings page all drift
# by the whole offset.
#
# Editing the php.ini line alone is not enough: a commented ";date.timezone ="
# further down, or any other .ini in conf.d, can win.  So we normalise the
# php.ini *and* drop a conf.d override, which PHP loads last, and then prove the
# result instead of assuming it.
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

# 1. one authoritative line in each php.ini (commented lookalikes removed, so
#    nothing can be read as "already set" while PHP still says UTC)
for sapi in fpm cli; do
  ini="/etc/php/8.2/$sapi/php.ini"
  [ -f "$ini" ] || continue
  cp -a "$ini" "$ini.bak-tz-$STAMP"
  before=$(grep -cE '^[[:space:]]*;?[[:space:]]*date\.timezone[[:space:]]*=' "$ini" || true)
  sed -i -E '/^[[:space:]]*;?[[:space:]]*date\.timezone[[:space:]]*=/d' "$ini"
  printf '\n; set by ICPC Local from the guest clock\ndate.timezone = %s\n' "$TZNAME" >> "$ini"
  say "$sapi: php.ini normalised (${before:-0} line(s) replaced) -> $TZNAME"
done

# 2. the decisive override: conf.d is parsed after php.ini
for sapi in fpm cli; do
  dir="/etc/php/8.2/$sapi/conf.d"
  [ -d "$dir" ] || continue
  printf '; set by ICPC Local from the guest clock\ndate.timezone = %s\n' "$TZNAME" \
    > "$dir/99-qoj-timezone.ini"
  say "$sapi: conf.d override written ($dir/99-qoj-timezone.ini)"
done

systemctl restart php8.2-fpm 2>/dev/null && say "php8.2-fpm restarted"
sudo -u www-data /usr/bin/php8.2 /opt/domjudge/domserver/webapp/bin/console cache:clear >/dev/null 2>&1 \
  && say "twig cache cleared"

# 3. prove it, for both SAPIs
cli=$(php -r 'echo ini_get("date.timezone");' 2>/dev/null)
fpm=$(php-fpm8.2 -i 2>/dev/null | grep -m1 '^date.timezone' | sed 's/.*=> *//;s/ *=>.*//')
say "php cli=${cli:-?} fpm=${fpm:-?} expected=$TZNAME ($(date '+%Y-%m-%d %H:%M:%S %Z'))"
if [ "${cli:-}" != "$TZNAME" ] || { [ -n "${fpm:-}" ] && [ "$fpm" != "$TZNAME" ]; }; then
  say "STILL WRONG - something else sets date.timezone; check /etc/php/8.2/*/conf.d"
  exit 1
fi
