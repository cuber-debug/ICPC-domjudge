#!/usr/bin/env bash
# fix-timezone.sh -- make PHP agree with the guest's own clock.
#
# debootstrap leaves php.ini at date.timezone = UTC while the OS runs in, say,
# Asia/Shanghai (+0800).  DOMjudge formats every contest time with PHP's zone,
# so the scoreboard header and the settings page disagree with the wall clock by
# the whole offset - and a time typed as "local" lands in the wrong hour.
set -u
say() { printf '[tz] %s\n' "$*"; }

TZNAME=$(timedatectl show -p Timezone --value 2>/dev/null || true)
[ -z "$TZNAME" ] && TZNAME=$(cat /etc/timezone 2>/dev/null || true)
[ -z "$TZNAME" ] && TZNAME=$(readlink -f /etc/localtime 2>/dev/null | sed 's|.*/zoneinfo/||')
say "os timezone: ${TZNAME:-unknown} ($(date '+%Y-%m-%d %H:%M:%S %Z'))"

if [ -z "${TZNAME:-}" ] || [ "$TZNAME" = "UTC" ] || [ "$TZNAME" = "Etc/UTC" ]; then
  say "the guest clock is UTC - nothing to reconcile"
  exit 0
fi

changed=0
for ini in /etc/php/8.2/fpm/php.ini /etc/php/8.2/cli/php.ini; do
  [ -f "$ini" ] || continue
  cur=$(grep -E '^\s*date\.timezone\s*=' "$ini" | tail -1 | cut -d= -f2- | tr -d ' "' || true)
  if [ "$cur" = "$TZNAME" ]; then
    say "$(basename "$(dirname "$ini")"): already $TZNAME"
    continue
  fi
  cp -a "$ini" "$ini.bak-tz-$(date +%Y%m%d-%H%M%S)"
  if grep -qE '^\s*;?\s*date\.timezone\s*=' "$ini"; then
    sed -i -E "0,/^\s*;?\s*date\.timezone\s*=.*/s||date.timezone = $TZNAME|" "$ini"
  else
    printf '\ndate.timezone = %s\n' "$TZNAME" >> "$ini"
  fi
  say "$(basename "$(dirname "$ini")"): date.timezone ${cur:-<unset>} -> $TZNAME"
  changed=1
done

if [ "$changed" = 1 ]; then
  systemctl restart php8.2-fpm 2>/dev/null && say "php8.2-fpm restarted"
  sudo -u www-data /usr/bin/php8.2 /opt/domjudge/domserver/webapp/bin/console cache:clear >/dev/null 2>&1 && say "twig cache cleared"
fi
say "php now reports: $(php -r 'echo ini_get("date.timezone"), " ", date("Y-m-d H:i:s T"), "\n";')"
