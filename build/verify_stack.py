#!/usr/bin/env python3
"""Fail-fast checks for the fresh-install contest stack payload."""
from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STACK = ROOT / "stack"


def text(relative: str) -> str:
    return (STACK / relative).read_text(encoding="utf-8")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"stack verification failed: {message}")


def check_line_endings() -> None:
    """Only lf endings.

    These files are written on Windows and read by bash inside the guest; a
    stray carriage return turns "set -o pipefail" into an invalid option and
    takes the whole tool down.
    """
    bad = []
    for root in (ROOT.parent / "tools", ROOT / "stack"):
        for dirpath, dirnames, files in os.walk(root):
            dirnames[:] = [d for d in dirnames if d != "__pycache__"]
            for name in files:
                candidate = os.path.join(dirpath, name)
                if name.endswith(".pyc"):
                    continue
                with open(candidate, "rb") as fh:
                    if b"\r\n" in fh.read():
                        bad.append(candidate)
    require(not bad, "tools and stack files only use lf endings: %r" % (bad[:3],))


def main() -> None:
    hide_unit = (STACK / "etc/systemd/system/qoj-hide-samples.service").read_text(encoding="utf-8")
    require("ExecStart=/usr/local/bin/qoj-hide-samples" in hide_unit,
            "the sample teams are hidden by a boot unit")
    require("Example teamname" in (STACK / "usr/local/bin/qoj-hide-samples").read_text(encoding="utf-8"),
            "the boot unit turns the sample teams off")
    require("qoj-hide-samples" in (STACK / "firstboot.sh").read_text(encoding="utf-8"),
            "firstboot.sh must install and enable the sample-team unit")
    check_line_endings()
    config = json.loads(text("config.sample.json"))
    require(config["source_kind"] == "disabled", "sample source must be disabled")
    require(config["auto_register"] is False, "sample auto-registration must be off")
    _console_cfg = text("qojconsole/qojconsole.py")
    require("xcp_url" not in config
            and 'LEGACY_CFG_KEYS = ("xcp_url",)' in _console_cfg
            and "cfg.pop(_k, None)" in _console_cfg,
            "the retired xcp_url field must stay retired: the sample must not carry it and the "
            "console must scrub it on load, so a stale board URL cannot leak into a new contest")
    _tz = ROOT.parent / "tools" / "fix-timezone.sh"
    if _tz.exists():
        tz = _tz.read_text(encoding="utf-8")
        require("zzzz-qoj-timezone.ini" in tz and "conf.d" in tz and "STILL WRONG" in tz
                and "/etc/php" in tz and "php-v" not in tz,
                "php.ini alone does not decide the zone, and an image can carry several "
                "PHP versions: the fixer must normalise every version, write a conf.d "
                "override, verify each interpreter and fail loudly if one disagrees")
    replay = text("qojmirror/qojreplay.py")
    require("replay idle: no XCPC.io event configured" in replay,
            "fresh installs must keep the replay timer idle until an XCPC.io event is configured")

    firstboot = text("firstboot.sh")
    require("VENV=/home/$USER_NAME/.qojenv/.venv" in firstboot, "venv path must match services")
    require("qojreplay.timer" in firstboot and "systemctl mask qojregister.service qojregister.timer" in firstboot,
            "replay must run while obsolete virtual registration stays disabled")
    require("qojmirror" not in firstboot.split("for u in", 1)[1], "legacy mirror must not be enabled")
    require('chown "$USER_NAME:$USER_NAME" /etc/qojmirror /etc/qojmirror/config.json' in firstboot,
            "config writers need ownership of config and its directory")

    xcpcio = text("qojmirror/xcpcio.py")
    require("DB_PASSWORD = os.environ.get(\"DJ_DB_PASS\")" in xcpcio, "replay password must come from environment")
    require("replay waiting: contest" in xcpcio,
            "a live replay must not seed a contest that has not started yet")
    require("qoj-json/pulse.json" in text("overlay/domserver/webapp/templates/partials/scoreboard.html.twig"),
            "the board must poll a change token instead of reloading every five seconds")
    require("swMQPlRu8gA0afLD" not in xcpcio, "VM database secret leaked into payload")
    require("SELECT starred FROM xcp_meta" not in xcpcio, "replay must not query an undeclared xcp_meta column")
    require("provincial(?:-contest)?" in xcpcio, "XCPC provincial-contest board URLs must be recognized")
    require("def local_text(value):" in xcpcio
            and ("local_text(_strip_star(t.get(\"name\")))" in xcpcio
                 or "local_text(t.get(\"name\"))" in xcpcio),
            "XCPC localized provincial team names must be normalized before database import")
    require("def _strip_star(" in xcpcio
            and 'if starred:' in xcpcio
            and 'team.get("unofficial")' in xcpcio,
            "a starred team must be recognized from '*', official=0 and unofficial=1 alike")
    require('text = (local_text(name) or "").strip()' in xcpcio,
            "localized team names must be flattened before stripping the star "
            "(a dict here aborts the whole import and empties the board)")
    require('cfg.get("organizations")' in xcpcio and "organization_id" in xcpcio
            and "organization mapping unavailable" in xcpcio,
            "XCPC organization-id feeds must resolve school names from organizations.json")
    require("FROM_UNIXTIME(%s)" not in xcpcio and "problemset time buckets" in xcpcio
            and "submit_base = int(due_start)" in xcpcio,
            "XCPC replay timestamps must remain Unix seconds in the local contest window")
    require("if start > 10**11:" in xcpcio and "if end > 10**11:" in xcpcio
            and "start //= 1000" in xcpcio and "end //= 1000" in xcpcio,
            "XCPC millisecond contest endpoints must be normalized before deriving replay duration")
    require("implausible source duration" in xcpcio and "max(duration_s * 2, 120000)" in xcpcio,
            "bad source duration metadata or partial XCPC snapshots must not delay every replayed run")
    require("UNIX_TIMESTAMP(FROM_UNIXTIME(starttime))" in replay,
            "replay must read DOMjudge DECIMAL clock values as Unix timestamps")
    require("def _store(cid, path, cfg, teams, runs):" in xcpcio and "merged_teams, merged_runs" in xcpcio
            and ("local_text(_strip_star(t.get(\"name\")))" in xcpcio
                 or "local_text(t.get(\"name\"))" in xcpcio),
            "XCPC official and unofficial payloads must merge before one atomic source replacement")
    require("externalid LIKE 'xcp:%'" in xcpcio and "dj_teams.get(str(team_id))" in xcpcio,
            "XCPC runs must resolve teams by stable external ID, not display name")
    require('"ACCEPTED": "correct"' in xcpcio and '"CORRECT": "correct"' in xcpcio,
            "XCPC sources that call an accepted run CORRECT must score it as a solve")
    require('source_cfg.get("problems", [])' in xcpcio and 'p.get("label")' in xcpcio
            and "sorting observed run IDs swaps those columns" in xcpcio,
            "XCPC problem labels must follow config order, not numeric source IDs")
    require('legacy_pattern = r"^xcp:[^:]+:[^:]+:[0-9]+$"' in xcpcio,
            "legacy mirrored submissions without a problem ID must be replayed safely")
    require("penalty_seconds" in xcpcio and "rankcache recompute failed" in xcpcio,
            "rankcache penalty and recompute failure must propagate to the replay timer")

    console = text("qojconsole/qojconsole.py")
    require("DJ_DB_PASS is required in /etc/qojbridge.env" in console
            and "KcUZrQeWM5V4Izkd" not in console and "swMQPlRu8gA0afLD" not in console,
            "console must load bridge/API credentials from root-only guest files")
    require('"restart", "qojjudge.service"' in console or '"restart", "qojjudge.service"'.strip('"') in console,
            "a saved contest restarts the judge that caches its id")
    relay = text("etc/nginx/qojconsole-relay") if (ROOT / "stack/etc/nginx/qojconsole-relay").exists() else ""
    require("listen 8091" in relay and "127.0.0.1:8090" in relay,
            "the console relay is shipped so the host can open 18090")
    require("api/cookie.json" in console and "绑定已过期，重新绑定" in console
            and "榜单回放（最近 6 行）" in console,
            "the console shows an expired cookie and the replay failures it caused")
    require("value='reopen'" in console and "撤销结束（恢复计时）" in console
            and "下一场已经开始导入，无法撤销结束。" in console,
            "an accidental 结束该比赛 can be undone from the console")
    require("比赛正在进行（剩余 %d 分钟）" in console and "state_card" in console
            and "def _fmt_ts(ts):" in console,
            "the settings page states the live contest window instead of a cached label")
    require("def cached_event_name(" in console and "SELECT name FROM xcp_meta" in console,
            "a contest without qoj access still gets the cached event name")
    require("re.fullmatch(r\"[A-Z][A-Z0-9_]{0,15}\", letter)" in console
            and "def _sql_text(value):" in console,
            "CLI submission endpoint must validate and encode SQL input")
    require('HOST_DOMJUDGE_URL = os.environ.get("PUBLIC_DOMJUDGE_URL", "http://127.0.0.1:18080")' in console
            and 'GUEST_DOMJUDGE_URL = os.environ.get("GUEST_DOMJUDGE_URL", "http://127.0.0.1")' in console
            and 'def public_domjudge_url():' in console and 'forwarded.endswith(":18090")' in console
            and '@app.route("/login")' in console and 'public_domjudge_url() + "/login"' in console,
            "console links must select a usable DOMjudge URL for host and guest browsers")
    capture = text("qojcapture/qojcapture.py")
    qojapi = text("qojportal/qojapi.py")
    require('j.error || FAIL_TIP' in console and 'if c.get("name") and c.get("value")' in capture
            and 'if c.get("name") and c.get("value")' in qojapi,
            "QOJ binding must show its real error and retain authenticated cookie names")
    require('/statement/en' in qojapi and '(?:/[^"]*)?' in qojapi,
            "contest problem links may carry a /statement/ suffix; parse them all")
    djimport = text("qojportal/djimport.py")
    qojswitch = text("qojconsole/qojswitch.py")
    require("DJ_API_PASS is required in /etc/qojbridge.env" in djimport and "KcUZrQeWM5V4Izkd" not in djimport
            and "def playwright_chromium():" in djimport and "chromium-*/chrome-linux*/chrome" in djimport,
            "contest importer must load the generated API secret and dynamically locate Chromium")
    require("DJ_DB_PASS is required in /etc/qojbridge.env" in qojswitch and "swMQPlRu8gA0afLD" not in qojswitch,
            "contest switcher must not ship a fallback database secret")
    require("def ini_quote(value):" in djimport
            and '"name=%s" % ini_quote(_t)' in djimport
            and "statement_limits(pid, cid_qoj)" in djimport
            and "LIMITS_FAILED" in djimport
            and "ok != len(problems)" in djimport
            and "FINAL_RECONCILIATION_FAILED" in djimport
            and "raise SystemExit(D.main())" in qojswitch
            and "题面导入不完整" in qojswitch
            and "mark_success(target_cid, qoj_cid)" in qojswitch,
            "a partial QOJ import must fail without publishing or overwriting the workspace")
    require("usage: qojswitch.py <qoj_cid> <domjudge_cid>" in qojswitch
            and "Do not reset the contest here" in qojswitch
            and "def reset_contest" not in qojswitch
            and "target contest mismatch" in qojswitch
            and "externalid LIKE 'qoj:%%' AND cid<>%s" in qojswitch
            and "old imported contests archived" in qojswitch
            and "DELETE FROM contestteam WHERE cid=%s" not in qojswitch
            and "SELECT MAX(cid) FROM contest" not in qojswitch
            and "DJ_CID" not in qojswitch,
            "a QOJ switch must target its explicit placeholder and archive old imported contests safely")
    require("initializing_for" in console and "qojswitch.py", "contest settings must mark imports in progress")
    require("还没有绑定 QOJ 账号" in console,
            "saving an event without a QOJ session must say so up front, not fail 40s later")
    require('os.chown(CFG_PATH, _pw.pw_uid, _pw.pw_gid)' in console,
            "the root console must hand the config back to the desktop user, or "
            "the replay dies with PermissionError and no teams ever appear")
    require("cfg.pop(\"initializing_for\", None)" in qojswitch and "_switch_alive()" in console,
            "a failed import must release the initializing lock, or the console "
            "refuses to retry and the board stays empty with no way out")
    require("last_init_error" in console and "上次导入失败" in console,
            "the settings card must say that the previous import failed")
    require("replay waiting: QOJ import is not ready" in replay
            and "QOJ import is still initializing" in replay
            and "initialized_for" in replay,
            "replay must wait for the complete statement-import transaction before replacing an XCPC board")
    require('cfg["replay_all"] = False' in console,
            "a fresh contest must not inherit the previous event's full-board replay mode")
    # a fresh image must not show the two sample teams
    require("firstboot hides the sample teams",
            "UPDATE team SET enabled=0 WHERE name IN ('DOMjudge', 'Example teamname')" in firstboot,
            )
    require("ending an upcoming contest sticks",
            "starttime=LEAST(starttime, UNIX_TIMESTAMP()-60)" in text("qojconsole/qojconsole.py"))
    require("re-saving an event reuses its contest",
            "SELECT cid FROM contest WHERE shortname=%s LIMIT 1" in text("qojconsole/qojconsole.py"))
    require("a failed judging clears its pending flag",
            "recompute after fail" in text("qojjudge/qojjudge.py"))
    require("DJ_API_PASS" in firstboot and "initial_admin_password.secret" in firstboot,
            "firstboot must make the generated API password available only to bridge services")
    require('install -d -o "$USER_NAME" -g "$USER_NAME" -m 700 "/home/$USER_NAME/.qoj"' in firstboot
            and 'os.chown(qojdir, 1000, 1000)' in console,
            "QOJ capture must own its complete private state directory before binding")

    replay_unit = text("etc/systemd/system/qojreplay.service")
    require("EnvironmentFile=/etc/qojbridge.env" in replay_unit, "replay service misses bridge environment")
    register_unit = text("etc/systemd/system/qojregister.service")
    require("EnvironmentFile=/etc/qojbridge.env" in register_unit, "register service misses bridge environment")
    require("def enroll_team_in_current_contest(teamid, cid=None):" in console
            and "INSERT IGNORE INTO contestteam" in console
            and "INSERT IGNORE INTO rankcache" in console,
            "bound local teams must be enrolled and scored in the active contest")

    mkws = text("qojmirror/mkws.py")
    judge = text("qojjudge/qojjudge.py")
    require("--defaults-file=/opt/qojjudge/.my.cnf" in mkws, "workspace builder misses DB credentials")
    require("refusing to replace complete QOJ manifest" in mkws
            and "os.replace(manifest_tmp, manifest_path)" in mkws,
            "workspace rebuild must preserve the authoritative full QOJ manifest atomically")
    require('"pid": pid' in mkws and "def qoj_problem_id(probid):" in judge
            and "qoj_problem_map().get(letter)" in judge and 'DJ_STALE", "3"' in judge
            and "def _penalty_seconds():" in judge,
            "QOJ problem IDs must survive workspace imports and the judge bridge must "
            "read the source penalty (xcp_meta), not a hardcoded 1200")
    require("sc.pending_public=1, sc.pending_restricted=1" in judge
            and "UPDATE scorecache sc JOIN submission" in judge,
            "QOJ judge bridge must mark active submissions pending in both scoreboards")
    require("wait = 1" in judge and "wait = 3" in judge and "wait = POLL" in judge,
            "verdict polling must adapt: 1s up front (fast verdict = fast board), "
            "3s through the first minute, POLL for the long tail")
    require("submit-all-wave" not in mkws, "unsafe bulk submit task remains")

    rootfs = (ROOT / "rootfs.sh").read_text(encoding="utf-8")
    # a qemu guest has no DRM node, so GDM needs the setuid wrapper
    require("firstboot lets xorg keep root rights",
            "needs_root_rights=yes" in firstboot and "xserver-xorg-legacy" in firstboot,
            )
    # the image must install Xorg.wrap and allow root rights
    require("rootfs ships the xorg wrapper",
            "xserver-xorg-legacy" in rootfs and "needs_root_rights=yes" in rootfs,
            )
    require("firstboot deferred" not in rootfs, "rootfs must not hide firstboot failure")
    require("dj_setup_database -s install || true" not in rootfs, "rootfs must not hide database setup failure")
    require("REL=noble" in rootfs and "ubuntu-desktop-minimal gdm3 gnome-shell gnome-session" in rootfs,
            "release image must match the source Ubuntu 24.04 GNOME desktop")
    require("/usr/share/zoneinfo/Asia/Shanghai" in rootfs and "echo Asia/Shanghai > /etc/timezone" in rootfs,
            "release image must use the host Asia/Shanghai timezone")
    require("linux-image-generic" in rootfs and "linux-image-amd64" not in rootfs,
            "Ubuntu image must install its generic kernel")
    require("ppa:mozillateam/ppa" in rootfs and "FIREFOX_VERSION" in rootfs
            and '"firefox=$FIREFOX_VERSION"' in rootfs,
            "release image must contain the exact DEB Firefox PPA version, not Noble's snap transition")
    require("icpc-firefox.desktop" in rootfs and "icpc-sample.desktop" in rootfs
            and "icpc-local-help.desktop" in rootfs and "/etc/dconf/db/local.d/00-icpc" in rootfs
            and "dconf update" in rootfs,
            "release image must pin Firefox, ICPC samples, Code and system help in GNOME's dash")
    require('Prompt=never' in rootfs and 'APT::Periodic::Unattended-Upgrade "0"' in rootfs,
            "release image must suppress disruptive upgrade and unattended-update prompts")
    require('idle-delay=uint32 0' in rootfs and 'lock-enabled=false' in rootfs,
            "contest desktop must not blank or lock during an event")
    require('qojconsole-relay.conf' in rootfs and 'listen 0.0.0.0:8091;' in rootfs
            and 'proxy_pass http://127.0.0.1:8090;' in rootfs and 'X-Forwarded-Host $http_host' in rootfs,
            "release image must relay QEMU host 18090 into the local console with its original host")
    require("openssh-server" in rootfs and "systemctl enable NetworkManager gdm3 nginx mariadb ssh" in rootfs,
            "host SSH forwarding requires enabled guest SSH and network services")
    require("WaylandEnable=false" in rootfs,
            "GDM must use Xorg so qemu-vdagent clipboard sharing works reliably")
    require("01-qemu-dhcp.yaml" in rootfs and 'name: "en*"' in rootfs and "dhcp4: true" in rootfs
            and "223.5.5.5" in rootfs and "1.1.1.1" in rootfs
            and "chmod 600 /etc/netplan/01-qemu-dhcp.yaml" in rootfs,
            "QEMU virtio networking must retain DHCP routing and use reliable public DNS")
    require("usermod -aG sudo accuber" in rootfs and "accuber:icpc-local" in rootfs,
            "guest SSH validation requires a documented login-capable accuber account")
    require("install_vscode_extension formulahendry.code-runner" in rootfs
            and "install_vscode_extension jamal-alhneidi.cph-jamal" in rootfs
            and "install_vscode_extension ms-vscode.cpptools-extension-pack" in rootfs
            and "runuser -l accuber" in rootfs and "XDG_CONFIG_HOME=/home/accuber/.config" in rootfs,
            "release image must preload Code extensions under accuber rather than the runner home")
    firstboot = text("firstboot.sh")
    require("timeout 900 runuser" in firstboot, "playwright download is capped")
    require("https://pypi.org/simple" in firstboot,
            "python packages fall back to the public index")
    require("playwright install chromium" in firstboot and "PLAYWRIGHT_BROWSERS_PATH" in firstboot
            and "def chrome_binary():" in capture and "PLAYWRIGHT_CACHE" in capture,
            "first boot must preload and dynamically locate Playwright Chromium for /register")
    require("rm -f /usr/sbin/policy-rc.d" in rootfs and "systemctl enable php8.2-fpm" in rootfs
            and "domjudge-fpm.conf /etc/php/8.2/fpm/pool.d/domjudge.conf" in rootfs
            and "php-fpm8.2 -t" in rootfs,
            "released DOMjudge image must activate and boot its dedicated PHP-FPM pool")
    require('rm -rf "$ROOT"' in rootfs and 'umount -l "$ROOT/proc"' in rootfs,
            "rootfs directory must be unmounted and removed before release-part splitting")
    require('chmod a+r "$IMG" build/vmlinuz build/initrd.img' in rootfs,
            "non-root split step must be able to read every release asset")
    workflow = (ROOT.parent / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8")
    require('if [ "$rc" -ne 0 ]; then' in workflow,
            "successful rootfs builds must not emit a failing GitHub Actions annotation")

    overlays = sorted((STACK / "overlay" / "domserver" / "webapp").rglob("*"))
    files = [p for p in overlays if p.is_file()]
    names = {p.name for p in files}
    require(len(files) >= 11, f"expected at least 11 DOMjudge overlay files, found {len(files)}")
    require({"SubmitProblemType.php", "submit.html.twig", "submit_modal.html.twig", "SubmissionController.php"} <= names,
            "the submit page overlay must ship the form type, both paste-enabled templates and the "
            "controller whose /team/submit route tolerates a missing problem segment")
    submit_modal = text("overlay/domserver/webapp/templates/team/submit_modal.html.twig")
    require('id="submit-mode-switch"' in submit_modal and 'id="paste-code"' in submit_modal
            and 'data-mode="paste"' in submit_modal and 'form_row(form.code)' in submit_modal,
            "the AJAX submit modal must offer both paste-code and upload-file modes")
    countdown = text("overlay/domserver/webapp/templates/partials/menu_countdown.html.twig")
    require("qoj-countdown-int" in countdown and "countdownString" not in countdown,
            "the navbar countdown must print whole seconds; Utils::printtimediff leaks a float")
    require("window.updateClock = tick" in countdown and 'id="timeleft"' in countdown,
            "the countdown must run its own whole-second ticker; a stock domjudge.js paints fractions back")
    clock_js = text("overlay/domserver/webapp/public/js/domjudge.js")
    require("left = Math.round(left)" in clock_js and "timeleft.innerHTML" not in clock_js,
            "updateClock must round its remaining seconds and stop dereferencing an undeclared timeleft")
    scoreboard = text("overlay/domserver/webapp/templates/partials/scoreboard_table.html.twig")
    require("qojOfficialScores" not in scoreboard
            and "qojmedal-gold" not in scoreboard
            and "qojmedal-silver" not in scoreboard
            and "qojmedal-bronze" not in scoreboard,
            "server rendering must not flash speculative medal bands before database lookup")
    require("{{ score.rank }}" in scoreboard and "{{ loop.index }}" not in scoreboard,
            "team scoreboard must use each score's actual rank, not its one-row loop index")
    summary = text("overlay/domserver/webapp/templates/partials/scoreboard_summary.html.twig")
    require("/qoj-json/first-ac.json" in summary and "qoj-first-ac" in summary
            and "Math.floor(seconds / 60) + 'min'" in summary
            and "n/a is the truthful fallback" in summary,
            "scoreboard summary must render only authoritative scorecache first-AC minutes")
    console = text("qojconsole/qojconsole.py")
    nginx_domjudge = text("etc/nginx/domjudge")
    require('def api_first_ac()' in console and 'MIN(solvetime_public)' in console
            and 'is_correct_public=1' in console and 'first_ac_seconds' in console
            and '/qoj-first-ac.json' in nginx_domjudge and '/api/first-ac.json' in nginx_domjudge,
            "scorecache first-AC API must be exposed through DOMjudge nginx")
    scoreboard_page = text("overlay/domserver/webapp/templates/partials/scoreboard.html.twig")
    require("qoj-starred-filter" in scoreboard_page
            and "searchParams.get('all') === '0'" in scoreboard_page
            and "function setRank(row, rank, compact)" in scoreboard_page
            and "cell.dataset.qojOriginalRank" in scoreboard_page
            and "qojmedals-ready" in scoreboard_page
            and "Idempotent: only touch the DOM" in scoreboard_page,
            "the scoreboard hides starred teams unless the box is checked and compacts "
            "visible ranks; medal repaint must be idempotent and pre-paint safe "
            "(the first-place band flickered on every re-render)")
    submission_list = text("overlay/domserver/webapp/templates/team/partials/submission_list.html.twig")
    require("_elapsed = _start ? (submission.submittime - _start) : 0" in submission_list
            and "(_elapsed / 3600) | round(0, 'floor')" in submission_list,
            "the team's own submission list must show elapsed time (0:09), not the wall clock")
    require("icpc-version" in firstboot and 'product_version()' in console,
            "the console must name the release the image was built from")
    require("比赛已开始，榜单数据正在写入" in scoreboard_page and "data-end=" in scoreboard_page,
            "an empty board tells the operator whether the round has started")
    require('id="qojscoreboard-refresh"' in scoreboard_page and "window.location.reload()" in scoreboard_page,
            "public scoreboard must refresh after asynchronous replay and rankcache updates")
    require('id="qojstar-persist"' in scoreboard_page and "qoj-scoreboard-stars" in scoreboard_page
            and 'url.searchParams.set("all", "0")' in scoreboard_page
            and 'id="qojstar-auto"' not in scoreboard_page
            and 'id="qoj-medal-bands"' in scoreboard_page
            and "Math.ceil(total * 0.1)" in scoreboard_page
            and "function playing(row)" in scoreboard_page
            and 'id="qoj-importing"' in scoreboard_page
            and 'qoj-importing-gate' in scoreboard_page
            and ".card-deck" in scoreboard_page
            and "new MutationObserver(schedule)" in scoreboard_page
            and 'tr[id^="team:"]' in scoreboard_page
            and "qojOfficialScores" not in scoreboard
            and "def api_medal_bands()" in console
            and "team_category tc" in console
            and "/qoj-json/" in nginx_domjudge,
            "starred-team visibility and official medal bands must persist through navigation and refresh")
    require("pending ? 1500 : 5000" in scoreboard_page
            and "score_pending" in scoreboard_page,
            "the board must poll every 1.5s while a pending cell is on it "
            "(a verdict can land any second), 5s when quiet")
    require("td.scorepl.qojmedal-gold" in scoreboard_page and "td.scorepl.qojmedal-silver" in scoreboard_page
            and "td.scorepl.qojmedal-bronze" in scoreboard_page,
            "public scoreboard must style all three unstarred medal bands")
    team_index = text("overlay/domserver/webapp/templates/team/partials/index_content.html.twig")
    require("qoj-submission-auto-refresh" in team_index and "enableRefresh(window.location.pathname" in team_index,
            "team submissions must refresh verdicts automatically")
    team_base = text("overlay/domserver/webapp/templates/team/base.html.twig")
    require("qoj-team-refresh" in team_base,
            "the team page must refresh itself while a verdict is pending")
    require("pendingOnPage() ? 1500 : 10000" in team_base
            and "data.token !== seen" in team_base,
            "the team page must poll 1.5s while pending and reload on any "
            "standings-digest change")
    submit_scripts = text("overlay/domserver/webapp/templates/team/partials/submit_scripts.html.twig")
    require("qojInitMode" in submit_scripts and "粘贴框是空的" in submit_scripts,
            "paste mode starts with the hidden file input no longer required")
    require("var formelt = this;" in submit_scripts,
            "the submit summary must not reference an undefined form")
    require("ajaxComplete shown.bs.modal" in submit_scripts
            and "if ($paste.length && $paste.css('display') !== 'none') { qojSetSubmitMode(true); }"
            in submit_scripts,
            "the AJAX submit dialog must switch to paste mode, or its hidden "
            "required file input silently blocks every submit")
    require("请先选择语言" in submit_scripts and "请先选择题目" in submit_scripts,
            "a paste submit without a language or problem must say what is missing "
            "instead of doing nothing")
    nginx_site = text("etc/nginx/domjudge")
    base_twig = text("overlay/domserver/webapp/templates/base.html.twig")
    require("location ^~ /qoj-json/" in nginx_site
            and "qoj-json-helper" in base_twig
            and ':8090/api/' in base_twig
            and 'qoj-star-labels' not in base_twig
            and 'qojcat' in text("overlay/domserver/webapp/templates/partials/scoreboard_table.html.twig")
            and "connect-src 'self' http://*:8090" in
            text("overlay/domserver/webapp/src/EventListener/AddContentSecurityPolicyListener.php"),
            "one prefix rule must carry every qoj-* json endpoint")
    xcpcio = text("qojmirror/xcpcio.py")
    require("_cat = 4" in xcpcio and "UPDATE team_category SET sortorder=0" in xcpcio,
            "starred teams keep category 4 and both categories share one sortorder, "
            "so the board is one table that still distinguishes official from starred")
    require("stale team purge" in xcpcio,
            "a mirrored team from another event is removed with this source")
    require("t.externalid NOT IN" in xcpcio, "the purge keys on the current source")
    require("anchoring runs to contest" in xcpcio,
            "replay anchors runs to the local contest clock")
    require("without a problem" in xcpcio,
            "runs that cannot be mapped must be counted and reported, never dropped silently")
    _qc = text("qojconsole/qojconsole.py")
    require("UPDATE submission SET submittime=submittime+%s" in _qc and "def recompute_cache" in _qc,
            "moving the contest window must move the seeded runs too, or every cell "
            "keeps the old minute")
    require("UPDATE contest SET open_to_all_teams=0, public=1 WHERE cid=%s" in xcpcio
            and "open_to_all_teams=0, public=1, " in _qc
            and "UNIX_TIMESTAMP()+7*86400,1,0,0,0,1," in _qc,
            "a mirrored contest must stay closed to all teams: otherwise every enabled "
            "account (leftover demo teams) is ranked on the board and may submit into it")
    require("public { return 302 /login;" not in text("etc/nginx/domjudge")
            and "public { return 404;" not in text("etc/nginx/domjudge"),
            "the nginx site must not shadow /public: the mirror's front end and the "
            "team page's authoritative-row fetch both live there")
    _fs = ROOT.parent / "tools" / "reseed-board.sh"
    fix_sichuan = _fs.read_text(encoding="utf-8") if _fs.exists() else ""
    require(bool(fix_sichuan), "tools/reseed-board.sh must ship: it is what refills a board")
    if fix_sichuan:
        require("cfg.get(\"xcp_cid\")" in fix_sichuan and "sichuan" not in fix_sichuan.lower(),
                "the re-seed must follow the source in Settings, never a hard-coded event")
        _fetch_at = fix_sichuan.find("xcpcio.fetch_both")
        _wipe_at = fix_sichuan.find("DELETE FROM submission  WHERE cid")
        require(0 <= _fetch_at < _wipe_at,
                "the source must be cached before the board is wiped; otherwise a "
                "failed pull leaves a contest with no runs at all")
        require("update team set categoryid=4 where externalid not like 'xcp:%'" in fix_sichuan,
                "our own team plays as a starred entry, not as an official team")
        require("unfreezetime=$((START + DUR * 60))" in fix_sichuan,
                "a seeded contest that leaves unfreezetime in the past is reported as "
                "'preliminary results - not final' instead of a running clock")
        require('cfg["initialized_for"] = int(cfg["qoj_cid"])' in fix_sichuan,
                "seeding is the moment the replay gate matches, so stamp initialized_for "
                "there instead of leaving it at 0")
    replay = text("qojmirror/qojreplay.py")
    require("no cached runs" in replay,
            "a replay that releases nothing must exit loudly instead of leaving an "
            "empty board")
    if fix_sichuan:
        require("DELETE FROM submission  WHERE cid = $CUR" in fix_sichuan,
                "switching the source must clear every submission of the contest, "
                "including a team's own attempts")
    require("filterMenu" not in team_base and "function label()" in team_base
            and team_base.count("})();") >= 2,
            "the scoreboard filter label script must stay syntactically whole")
    scoreboard_table = text("overlay/domserver/webapp/templates/partials/scoreboard_table.html.twig")
    require("table.scoreboard .score_pending" in team_base and "#6f42c1" in team_base
            and "qoj-pending-scoreboard-bridge" in team_base
            and "box.className = 'score_incorrect score_pending qoj-pending-bridge'" in team_base
            and "box.innerHTML = '&nbsp;<span>1 try</span>';" in team_base
            and "function copyOwnRowFromPublic()" in team_base
            and "fetch('/public'" in team_base
            and "'/public/scoreboard'" not in team_base
            and "ownRow.innerHTML = publicRow.innerHTML" in team_base
            and "authoritative for every score" in team_base
            and "var publicRowReady = false" in team_base
            and "Never manufacture local pending cells" in team_base
            and "publicRowReady = true;" in team_base
            and ".score_incorrect.score_pending" in team_base
            and "labelsInHeader.indexOf(label)" in team_base
            and ".sol_pending, .sol_running" in team_base
            and "PENDING|QUEUED|RUNNING|JUDGING" in team_base
            and "scoreCells[index]" in team_base
            and "cell.classList.add('qoj-pending-cell')" in team_base
            and "td.qoj-pending-cell" in team_base
            and "!box.classList.contains('qoj-pending-bridge')" in team_base
            and "box.classList.contains('score_pending')" in team_base
            and "local fallback must never overwrite it" in team_base
            and "elseif matrixItem.numSubmissionsPending > 0" in scoreboard_table
            and "score_incorrect score_pending" in scoreboard_table
            and ("or matrixItem.numSubmissionsPending > 0" in scoreboard_table
                 or "numSubmissions > 0 or numPending > 0" in scoreboard_table)
            and "qojFirstAcTimes" not in scoreboard_table
            and "score_incorrect.score_pending" in scoreboard_page
            and "elseif showPending and matrixItem.numSubmissionsPending > 0" not in scoreboard_table,
            "pending scoreboard cells must retain native geometry and be purple regardless of count visibility")

    installer = (ROOT.parent / "installer" / "installer.py").read_text(encoding="utf-8")
    # an old kernel from a previous release boots against this image's modules
    require("installer replaces an outdated asset",
            "replacing an outdated copy" in installer
            and "checksum still wrong after two attempts" in installer,
            )
    require("rootfs refuses a kernel that does not match its modules",
            "does not match modules" in rootfs,
            )
    AUTOFIT_SOURCE = (ROOT.parent / "host" / "autofit.ps1").read_text(encoding="utf-8")
    require("assemble(parts, IMAGES / \"icpc.qcow2\")" in installer, "installer disk must be next to boot assets")
    require("DISK = ROOT" not in installer, "installer retains an unbootable disk location")
    require('not meta.get("url") or not meta.get("sha256")' in installer,
            "installer must reject unhashed release assets")
    require("def desktop_dir(" in installer and "SHGetKnownFolderPath" in installer,
            "the shortcut follows a redirected desktop")
    require("启动 ICPC Local.vbs" in installer and "LAUNCH_VBS" in installer
            and "qemu-system-x86_64w.exe" in installer and "CREATE_NO_WINDOW" in installer,
            "launching must never leave a black cmd console in front of the VM")
    require("def human_bytes(" in installer and "MB/s" in installer
            and "{human_bytes(done)} / {human_bytes(total)}" in installer,
            "the installer progress line must show megabytes per second and downloaded size")
    require("README_B64" in installer and 'ROOT / "README.txt"' in installer
            and "write_readme()" in installer,
            "installer drops a README in the install root")
    require("_forget_running_vm" in installer and "is busy, retrying" in installer,
            "installer replaces a disk a running guest may still hold")
    require('with_name(f"{out.name}.bak-{stamp}")' in installer
            and "previous disk kept as" in installer,
            "upgrading must keep the previous disk instead of destroying its contests")
    require('assembling verified {out.name}' in installer and 'image already assembled' not in installer,
            "installer must rebuild the disk from verified release parts")
    require("max_attempts = 100" in installer and 'incomplete response ({done}/{total} bytes)' in installer
            and "def curl_resume" in installer and '"--retry-all-errors"' in installer
            and '"--speed-time", "60"' in installer and "if _attempt == 0 and curl_resume(url, part):" in installer,
            "installer must promptly fall back to stalled-transfer-aware curl downloads")
    require("-machine q35,accel=whpx:tcg" in installer and "-accel whpx:tcg" not in installer,
            "installer must emit valid QEMU accelerator fallback syntax")
    # v0.2.1-v0.2.5 shipped an installer that died with "NameError: NL" before
    # it did anything; the generated helpers must keep defining that constant.
    require('NL = "\\r\\n"' in installer and "AUTOFIT_VBS" in installer,
            "installer must define the NL constant its autofit helpers use")
    require("-device virtio-vga -device virtio-tablet-pci -vnc 127.0.0.1:0" in installer
            and "virtio-vga-gl" not in installer and "-display gtk" not in installer,
            "installer must use a loopback VNC display path with enough framebuffer for dynamic resizing")
    require("qemu-vdagent,id=vd0,name=vdagent,clipboard=on,mouse=off" in installer,
            "installer must keep the SPICE agent off the pointer device so VNC sees one cursor")
    # Pure loopback: bandwidth is free, CPU is not, so trade compression for
    # frames (measured: dropping zlib cut idle qemu CPU from 152% to 88%).
    require("-PreferredEncoding Tight -AutoSelect=0 -FullColor=1 -QualityLevel=6" in installer
            and "-CustomCompressLevel=1 -CompressLevel=0 -PointerEventInterval=8" in installer
            and "-AlwaysCursor=1" in installer and "-RemoteResize=0" in installer
            # TigerVNC 1.15 on Windows rejects -Scaling outright ("Unrecognized
            # option"), and a rejected option during Start-Process means no window
            # at all, so the launcher must not pass it; F12 menu handles scaling.
            and "-Scaling" not in installer and "-MenuKey F12" in installer
            and "-FullScreen=0 -Maximize=1" in installer,
            "installer must use a sharp responsive VNC view without duplicate cursors or inaccessible fullscreen")
    require("hostfwd=tcp:127.0.0.1:18080-:80,hostfwd=tcp:127.0.0.1:18022-:22,"
            "hostfwd=tcp:127.0.0.1:18090-:8091,hostfwd=tcp:127.0.0.1:18099-:8099" in installer,
            "installer must expose HTTP, SSH, console and the screen-fit endpoint only on host loopback")
    # The guest cannot be resized through VNC on stdvga, so the host measures the
    # viewer window and asks qoj-fitd for the matching mode instead.
    require("AUTOFIT_PS1" in installer and "autofit.vbs" in installer
            and "127.0.0.1:18099/fit?w=$w&h=$hh" in (installer + AUTOFIT_SOURCE),
            "installer must ship the window-size watcher that keeps the guest screen 1:1")
    require("qoj-fitd.py" in firstboot and "/usr/local/lib/qoj-fitd.py" in firstboot
            and "qoj-fitd" in firstboot,
            "firstboot must install and enable the screen-fit daemon")
    # Desktop repairs: statement import and scoreboard re-seed.  Both ship as a
    # user-facing zenity wrapper plus a fixed passwordless root core.
    require("qoj-reimport-core" in firstboot and "qoj-reimport-board-core" in firstboot
            and "NOPASSWD: /usr/local/bin/qoj-reimport-core" in firstboot
            and "NOPASSWD: /usr/local/bin/qoj-reimport-board-core" in firstboot
            and "visudo -cf /etc/sudoers.d/qoj-reimport" in firstboot,
            "firstboot must install both one-click re-import cores and their passwordless rules")
    require("重新导入题面.desktop" in firstboot and "重新导入排名榜.desktop" in firstboot
            and "Exec=/usr/local/bin/qoj-reimport\n" in firstboot
            and "Exec=/usr/local/bin/qoj-reimport-board\n" in firstboot
            and "Terminal=false" in firstboot,
            "firstboot must ship both desktop launchers without a terminal window")
    # GNOME shows an unmarked launcher as "Untrusted Desktop File" and refuses to
    # run it; trust is per-user gvfs metadata, so a login helper does the marking.
    trust = (STACK / "usr/local/bin/qoj-desktop-trust").read_text(encoding="utf-8")
    require("qoj-desktop-trust" in firstboot and "qoj-desktop-trust.desktop" in firstboot
            and "metadata::trusted" in trust,
            "firstboot must install the login helper that marks the desktop launchers trusted")
    reimport = (STACK / "usr/local/bin/qoj-reimport").read_text(encoding="utf-8")
    core = (STACK / "usr/local/bin/qoj-reimport-core").read_text(encoding="utf-8")
    require("zenity --progress" in reimport and "--text-info" in reimport
            and "sudo -n" in reimport and "qoj-reimport.log" in reimport,
            "the statement wrapper must run the core and report through zenity dialogs and a log")
    require("QOJ_WS" in core and "djimport" in core and "contestproblem" in core
            and "contest_problem" not in core,
            "the statement core must reuse the cached workspace and query contestproblem")
    board = (STACK / "usr/local/bin/qoj-reimport-board").read_text(encoding="utf-8")
    seed = (STACK / "usr/local/lib/qoj-reimport-board.py").read_text(encoding="utf-8")
    require("zenity --progress" in board and "qoj-reimport-board.log" in board,
            "the standings wrapper must report through zenity dialogs and a log")
    require("set_contest_window" in seed and "due=False" in seed and "终榜" in seed
            and "deactivatetime" in seed and "practice" in seed
            and 'source_kind' in seed,
            "the standings core must align the Settings window, seed the final board "
            "past the end, respect practice deadlines, and dispatch by source kind")
    require("-cpu qemu64,+ssse3,+sse4.1,+sse4.2,+popcnt -smp 6 -m 8192" in installer
            # -no-reboot made a guest reboot look like a VM crash; it must stay out
            and "-no-reboot" not in installer,
            "installer must expose vectored CPU features WHPX accepts, keep guest reboots alive, and allocate 6 vCPU / 8 GB")
    require("def probe_size(url: str)" in installer and "def parallel_download(" in installer
            and "ThreadPoolExecutor" in installer and ".c{index}.part" in installer
            and 'server stopped honouring Range' in installer,
            "installer must pull large image parts over parallel ranged requests")
    require('os.environ.get("ICPC_HOME")' in installer,
            "installer must allow an alternate install root for clean-room testing")
    require("def require_whpx()" in installer and "WHPX hardware acceleration is unavailable" in installer,
            "installer must reject software-emulated QEMU before downloading the image")
    require("Stage 1/8" in installer and "Stage 8/8" in installer and "root.after(0" in installer,
            "installer must show named phases and marshal worker UI updates onto Tk's main thread")
    require('setup.stat().st_size < 1_000_000' in installer and 'setup.read_bytes()[:2] != b"MZ"' in installer,
            "installer must refuse an HTML error page masquerading as a QEMU setup executable")
    require("def fetch_manifest()" in installer and "releases/latest" in installer and 'a.get("name") == "release.json"' in installer,
            "installer must fall back to the concrete GitHub release asset when the latest manifest alias is stale")
    require("def install_qemu(meta: dict | str)" in installer and "download(url, setup, want)" in installer
            and "QEMU installer sha256" in installer and "def install_vnc_viewer(meta: dict)" in installer
            and "VNC viewer download is not a valid Windows executable" in installer,
            "installer must SHA-256 verify bundled QEMU and VNC executables")
    manifest_builder = (ROOT / "make_release_manifest.py").read_text(encoding="utf-8")
    require('QEMU_ASSET = "qemu-w64-setup-20260811.exe"' in manifest_builder
            and 'VNC_VIEWER_ASSET = "vncviewer64-1.15.0.exe"' in manifest_builder
            and '"sha256": digest(release_dir / QEMU_ASSET)' in manifest_builder
            and '"sha256": digest(release_dir / VNC_VIEWER_ASSET)' in manifest_builder,
            "release manifests must contain bundled QEMU and VNC viewer hashes")
    require("Fetch bundled QEMU installer" in workflow and "qemu-w64-setup-20260811.exe" in workflow
            and "releases/download/$tag/qemu-w64-setup-20260811.exe" in workflow
            and "for tag in v0.3.3 v0.3.2" in workflow
            and "qemu.weilnetz.de" not in workflow
            and "--max-time 600" in workflow
            and "f98a8aeb5f7faea9765b6dee28316c266cd179d80354a2fed8e50176f9a2e59f" in workflow
            and "Fetch bundled local VNC viewer" in workflow and "vncviewer64-1.15.0.exe" in workflow
            and "fe55c1a0ff15c6ee8aa3f77ac98318504b6ab50257182f7df6a12f9b2d90e1f3" in workflow
            and "Remove obsolete GTK launcher asset" in workflow and 'select(.name == "ICPC-Local.exe")' in workflow
            and "launcher:" not in workflow,
            "release workflow must pin QEMU, attach a verified local VNC viewer, and avoid the obsolete launcher")
    require(not (ROOT.parent / "release.json").exists(), "stale unhashed root release.json must not ship")
    # One document per workspace: the manual mkws.py writes names the contest, the
    # account and the folder, so nothing else may teach a different cd command.
    manual_source = (STACK / "qojmirror/mkws.py").read_text(encoding="utf-8")
    usage = STACK / "workspace/usage.html"
    require(usage.exists(), "build/stack/workspace/usage.html is missing")
    page = usage.read_text(encoding="utf-8")
    for needle in ("cd {wsrel}", "/usr/local/bin/submit --problem", "src/A.cpp"):
        require(needle in manual_source, "qojmirror/mkws.py must mention %r" % needle)
    for needle in ("cd ~/icpc/c", "submit --problem A src/A.cpp"):
        require(needle in page, "workspace/usage.html must mention %r" % needle)
    require(not (STACK / "workspace/README.md").exists(),
            "the workspace README was folded into the generated manual")
    require("workspace/README.md" not in (ROOT.parent / "tools" / "deploy-stack.sh").read_text(encoding="utf-8"),
            "the deploy manifest must not fetch a README that no longer ships with the stack")
    require("使用手册.md" in manual_source,
            "mkws.py must keep writing 使用手册.md")
    require("README.md" in manual_source,
            "mkws.py must remove a stale README.md")
    require("workspace/usage.html" in (ROOT / "rootfs.sh").read_text(encoding="utf-8"),
            "rootfs.sh must install the shared usage.html")
    rootfs_text = (ROOT / "rootfs.sh").read_text(encoding="utf-8")
    require(rootfs_text.index('cp -a build/stack "$ROOT/tmp/stack"') < rootfs_text.index("chroot \"$ROOT\" /bin/bash /tmp/setup.sh"),
            "the stack must be inside the image before setup.sh installs the manual")
    require("compression_type=zstd" in rootfs_text,
            "rootfs.sh must write a zstd-compressed qcow2 or releases regrow by gigabytes")
    require(rootfs_text.index('rm -rf "$ROOT/var/lib/apt/lists"/*') < rootfs_text.index("mkfs.ext4 -q -F -L ICPC"),
            "rootfs.sh must purge apt caches, logs, tmp and extra locales before mkfs bakes the tree")
    require('find "$ROOT/var/log" -mindepth 1 ! -type d -delete' in rootfs_text,
            "rootfs.sh must empty /var/log without deleting its directories "
            "(nginx ships /var/log/nginx and fails at boot without it)")
    require('"$ROOT/var/log"/*' not in rootfs_text,
            "rootfs.sh must not remove the /var/log directory tree itself")
    require(workflow.count("compression-level: 0") >= 2 and "timeout-minutes: 45" in workflow,
            "release workflow must bound both jobs and stop re-compressing already compressed artifacts")
    require('"$HERE/workspace/usage.html"' in (STACK / "firstboot.sh").read_text(encoding="utf-8"),
            "firstboot.sh must install the manual too, for a guest that already booted")
    require("workspace docs refreshed" in (ROOT.parent / "tools" / "deploy-stack.sh").read_text(encoding="utf-8"),
            "deploy-stack.sh must refresh the workspace docs")
    require("def repair_statements(" in djimport and "still no statement for" in djimport,
            "djimport repairs and reports missing statements")
    tzfix = (STACK / "usr" / "local" / "bin" / "qoj-fix-timezone").read_text(encoding="utf-8")
    require("zzzz-qoj-timezone.ini" in tzfix and "date.timezone" in tzfix and
            "qoj-fix-timezone" in firstboot,
            "the image keeps php on the guest clock")
    require("submittime = submittime + %s" in console and
            "the operator's start rebuilds the rows" in console,
            "a saved start re-anchors the board instead of moving the window")
    require("def _reset_workspace(" in console and "DELETE FROM submission WHERE cid=%s" in console,
            "a restart clears the round and its workspace")

    print("stack verification passed: safe config, credentials, timers, overlay, installer integrity")


if __name__ == "__main__":
    main()
