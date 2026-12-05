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
# github.com itself is often unreachable from a guest (curl 28 / 56), so the
# files are pulled one by one from the first source that answers: a jsDelivr
# mirror of the repository, raw.githubusercontent, two pull-through proxies,
# and only then the git archive tarball.  Point ICPC_RAW_BASE at your own
# mirror, or ICPC_SRC_DIR at a directory that already holds build/stack, to
# work with no network at all.
#
# Backs up /opt/qoj* and the webapp overlay before touching them.

set -uo pipefail

REPO=cuber-debug/ICPC-domjudge
BRANCH=main
# ICPC_REF pins a commit, which is the only way to dodge a mirror cache
[ -n "${ICPC_REF:-}" ] && BRANCH=$ICPC_REF
RAW=https://raw.githubusercontent.com/$REPO/$BRANCH
TGZ=https://github.com/$REPO/archive/refs/heads/$BRANCH.tar.gz
WEBAPP=/opt/domjudge/domserver/webapp
STAMP=$(date +%Y%m%d-%H%M%S)
WORK=$(mktemp -d /tmp/icpc-src.XXXXXX)

say()  { printf '[deploy] %s\n' "$*"; }
say "deploy-stack b6 | tools come from the freshest reachable mirror"
warn() { printf '[deploy] !! %s\n' "$*"; }
die()  { printf '[deploy] !! %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "run me with sudo"
command -v curl >/dev/null || die "curl is missing"

# Every file the install below reads, so a mirror can be used without a tarball.
MANIFEST="
build/stack/config.sample.json
build/stack/etc/nginx/conf.d/upload.conf
build/stack/etc/nginx/domjudge
build/stack/etc/systemd/system/qoj-fitd.service
build/stack/etc/systemd/system/qojbackup.service
build/stack/etc/systemd/system/qojbackup.timer
build/stack/etc/systemd/system/qojconsole.service
build/stack/etc/systemd/system/qojjudge.service
build/stack/etc/systemd/system/qojofficial.service
build/stack/etc/systemd/system/qojofficial.timer
build/stack/etc/systemd/system/qojportal.service
build/stack/etc/systemd/system/qojregister.service
build/stack/etc/systemd/system/qojregister.timer
build/stack/etc/systemd/system/qojreplay.service
build/stack/etc/systemd/system/qojreplay.timer
build/stack/etc/udev/rules.d/99-no-spice-tablet.rules
build/stack/firstboot.sh
build/stack/overlay/domserver/webapp/public/js/domjudge.js
build/stack/overlay/domserver/webapp/src/Controller/Team/SubmissionController.php
build/stack/overlay/domserver/webapp/src/EventListener/AddContentSecurityPolicyListener.php
build/stack/overlay/domserver/webapp/src/Form/Type/SubmitProblemType.php
build/stack/overlay/domserver/webapp/templates/base.html.twig
build/stack/overlay/domserver/webapp/templates/partials/menu_countdown.html.twig
build/stack/overlay/domserver/webapp/templates/partials/scoreboard.html.twig
build/stack/overlay/domserver/webapp/templates/partials/scoreboard_summary.html.twig
build/stack/overlay/domserver/webapp/templates/partials/scoreboard_table.html.twig
build/stack/overlay/domserver/webapp/templates/team/base.html.twig
build/stack/overlay/domserver/webapp/templates/team/partials/index_content.html.twig
build/stack/overlay/domserver/webapp/templates/team/partials/submit_scripts.html.twig
build/stack/overlay/domserver/webapp/templates/team/submit.html.twig
build/stack/qojcapture/qojcapture.py
build/stack/qojconsole/fetch_official.py
build/stack/qojconsole/qojconsole.py
build/stack/qojconsole/qojswitch.py
build/stack/qojfitd/qoj-fitd.py
build/stack/qojjudge/qojjudge.py
build/stack/qojmirror/mkws.py
build/stack/qojmirror/qojmirror.py
build/stack/qojmirror/qojregister.py
build/stack/qojmirror/qojreplay.py
build/stack/qojmirror/qojstand.py
build/stack/qojmirror/recompute.sql.tpl
build/stack/qojmirror/xcpcio.py
build/stack/qojportal/djimport.py
build/stack/qojportal/qojapi.py
build/stack/qojportal/qojportal.py
build/stack/qojportal/qojsync
build/stack/usr/local/bin/qojbackup
build/stack/usr/local/bin/submit
build/stack/workspace/README.md
tools/reseed-board.sh
tools/board-doctor.sh
tools/fix-timezone.sh
"

# ------------------------------------------------------------------ 1. download
SRC=""
RESEED=""
DOCTOR=""
if [ -n "${ICPC_SRC_DIR:-}" ]; then
  [ -d "$ICPC_SRC_DIR/build/stack" ] || die "ICPC_SRC_DIR=$ICPC_SRC_DIR has no build/stack"
  SRC=$ICPC_SRC_DIR/build/stack
  RESEED=$ICPC_SRC_DIR/tools/reseed-board.sh
  DOCTOR=$ICPC_SRC_DIR/tools/board-doctor.sh
  TZFIX=$ICPC_SRC_DIR/tools/fix-timezone.sh
  [ -f "$RESEED" ] || RESEED=$SRC/tools/reseed-board.sh
  [ -f "$DOCTOR" ] || DOCTOR=$SRC/tools/board-doctor.sh
  [ -f "${TZFIX:-}" ] || TZFIX=$SRC/tools/fix-timezone.sh
  say "source: $ICPC_SRC_DIR (local, no download)"
else
  # raw first: a CDN may serve @main from a cache that is hours old, which
  # silently reinstalls yesterday's tools and makes a fix look like a no-op.
  CB="?v=$(date +%s)"
  BASES=""
  [ -n "${ICPC_RAW_BASE:-}" ] && BASES="$ICPC_RAW_BASE"
  BASES="$BASES
$RAW
https://cdn.jsdelivr.net/gh/$REPO@$BRANCH
https://gh-proxy.com/https://raw.githubusercontent.com/$REPO/$BRANCH
https://ghfast.top/https://raw.githubusercontent.com/$REPO/$BRANCH
https://raw.gitmirror.com/$REPO/$BRANCH"

  probe() {                            # can this base serve one manifest file?
    curl -fsS --connect-timeout 8 --max-time 25 -o /dev/null "$1/build/stack/qojmirror/xcpcio.py$CB" 2>/dev/null
  }
  # A mirror can answer 200 with a file that predates the fix (jsDelivr caches
  # @main for hours and ignores the cache-buster).  The tools carry markers, so
  # a stale mirror is rejected instead of silently reinstalling old behaviour.
  stale() {
    ! grep -q 'RESEED_VERSION="v9"' "$WORK/tools/reseed-board.sh" 2>/dev/null ||
    ! grep -q "no cached runs" "$WORK/build/stack/qojmirror/qojreplay.py" 2>/dev/null ||
    ! grep -q "qojJson" "$WORK/build/stack/overlay/domserver/webapp/templates/base.html.twig" 2>/dev/null ||
    ! grep -q "workspace reset" "$WORK/tools/reseed-board.sh" 2>/dev/null
  }

  pull_from() {                        # $1 = base, mirrors repo layout into $WORK
    local base=$1 f
    for f in $MANIFEST; do
      mkdir -p "$WORK/$(dirname "$f")" || return 1
      curl -fsS --connect-timeout 10 --max-time 120 "$base/$f$CB" -o "$WORK/$f" 2>/dev/null || return 1
      [ -s "$WORK/$f" ] || return 1
    done
    return 0
  }

  say "fetching $REPO@$BRANCH (file by file)"
  for base in $(printf '%s\n' "$BASES" | sed '/^$/d'); do
    if probe "$base"; then
      say "  source reachable: $base"
      if pull_from "$base" && ! stale; then
        SRC=$WORK/build/stack
        RESEED=$WORK/tools/reseed-board.sh
        DOCTOR=$WORK/tools/board-doctor.sh
        TZFIX=$WORK/tools/fix-timezone.sh
        say "  pulled $(printf '%s\n' $MANIFEST | wc -l) files"
        say "  tools: reseed=$(md5sum "$RESEED" 2>/dev/null | cut -c1-8) doctor=$(md5sum "$DOCTOR" 2>/dev/null | cut -c1-8)"
        break
      fi
      if stale; then
        warn "  $base served an outdated copy of the tools, trying the next mirror"
      else
        warn "  $base answered but did not serve every file"
      fi
    else
      say "  unreachable: $base"
    fi
  done

  if [ -z "$SRC" ]; then                      # last resort: the git archive
    for url in "$TGZ" "https://codeload.github.com/$REPO/tar.gz/refs/heads/$BRANCH"; do
      for attempt in 1 2 3; do
        if curl -fsSL --retry 2 --retry-all-errors --retry-delay 2 \
                --connect-timeout 20 --max-time 300 -o "$WORK/src.tgz" "$url" && \
           [ -s "$WORK/src.tgz" ]; then
          tar -xzf "$WORK/src.tgz" -C "$WORK" || break
          SRC=$(find "$WORK" -maxdepth 4 -type d -path "*/build/stack" | head -1)
          RESEED=$(find "$WORK" -maxdepth 4 -name reseed-board.sh | head -1)
          DOCTOR=$(find "$WORK" -maxdepth 4 -name board-doctor.sh | head -1)
          TZFIX=$(find "$WORK" -maxdepth 4 -name fix-timezone.sh | head -1)
          break 2
        fi
        say "  tarball attempt $attempt on $url failed, retrying"
        sleep "$attempt"
      done
    done
  fi

  [ -n "$SRC" ] && [ -d "$SRC" ] || die "could not fetch the stack (no mirror answered and github is unreachable)"
  [ -f "$RESEED" ] || RESEED=$(find "$WORK" -maxdepth 4 -name reseed-board.sh | head -1)
  [ -f "$RESEED" ] || die "could not fetch tools/reseed-board.sh"
  say "source: $SRC"
fi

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

# An installed guest keeps whatever README it got last time; refresh both docs so
# the file and the manual never disagree about where the code lives.
install -d -o accuber -g accuber -m 755 /home/accuber/icpc
install -o accuber -g accuber -m 644 "$WORK/build/stack/workspace/README.md" \
  /home/accuber/icpc/README.md
if [ -f "$WORK/build/stack/workspace/usage.html" ]; then
  install -o accuber -g accuber -m 644 "$WORK/build/stack/workspace/usage.html" \
    "/home/accuber/icpc/ICPC-Local-使用说明.html"
fi
say "workspace docs refreshed"

# ------------------------------------------------------------------- 4. restart
systemctl daemon-reload
systemctl restart qojconsole 2>/dev/null && say "qojconsole restarted"
systemctl restart qojjudge   2>/dev/null && say "qojjudge restarted"
# a .bak-* left in sites-enabled is loaded too, and the duplicate 'upstream
# domjudge' makes nginx -t fail on a stack that is perfectly fine.
for f in /etc/nginx/sites-enabled/*; do
  case "$(basename "$f")" in
    *.bak*|*.old|*.orig|*.save|*~) mkdir -p /root/nginx-backups/deploy && mv "$f" /root/nginx-backups/deploy/ && warn "moved a stray backup out of sites-enabled: $(basename "$f")" ;;
  esac
done
if nginx -t >/tmp/nginx-t.err 2>&1; then systemctl reload nginx && say "nginx reloaded"; else warn "nginx -t failed: $(tail -1 /tmp/nginx-t.err)"; fi
sudo -u www-data /usr/bin/php8.2 "$WEBAPP/bin/console" cache:clear >/dev/null 2>&1 && say "twig cache cleared"

# The badge route lives in the console; a console that came back on old code (or
# not at all) answers 404 through nginx, which used to look like a missing nginx
# rule.  Say which of the two is wrong.
api=$(curl -s -o /dev/null -w '%{http_code}' --max-time 6 http://127.0.0.1:8090/api/starred.json)
say "console /api/starred.json -> $api"
if [ "$api" != 200 ]; then
  warn "the console did not answer its badge endpoint; last log lines:"
  journalctl -u qojconsole -n 12 --no-pager 2>/dev/null | sed 's/^/    /'
fi

# ------------------------------------------------------------------- 5. re-seed
# The source comes from Settings (/etc/qojmirror/config.json), never from this
# script: whatever board the guest is configured with is the one that gets
# filled.
say "re-seeding the configured source with the new code"
# PHP keeps date.timezone = UTC from the base image while the guest clock is in
# the operator's zone, so every displayed contest time sat one offset away.
[ -n "${TZFIX:-}" ] && bash "$TZFIX" || true

bash "$RESEED"
seeded=$?

if [ -f "$DOCTOR" ]; then
  say "diagnosis"
  bash "$DOCTOR"
fi

rm -rf "$WORK"
[ "$seeded" = 0 ] || die "re-seed failed - the board was left as it was (see [sc] above)"
say "done -- reload the scoreboard"
