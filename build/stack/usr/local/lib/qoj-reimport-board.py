#!/home/accuber/.qojenv/.venv/bin/python
"""Re-seed the local scoreboard from the configured board source.

Runs as root from the desktop wrapper qoj-reimport-board (the wrapper shows the
terminal output in a dialog).  The rules follow the contest clock in Settings:

* contest in the future   -> refuse; seeding early would spoil the round.
* contest still running   -> release only the runs the local clock has reached
                             and leave the Settings window alone.
* contest already finished -> align the local window to Settings, lift the
                             freeze (unfreezetime = end) and seed the whole
                             ranking, i.e. the final board (终榜).
* practice mode (补题)    -> its extra deadline is never shortened; practice
                             submissions stay out of the official board because
                             DOMjudge scores only submittime <= endtime.
"""

import json
import os
import subprocess
import sys
import time

sys.path.insert(0, "/opt/qojmirror")
import xcpcio  # noqa: E402  (needs DJ_DB_PASS from the core wrapper)

CFG = "/etc/qojmirror/config.json"
PY = "/home/accuber/.qojenv/.venv/bin/python"


def fail(message, code=1):
    print("错误: " + message)
    raise SystemExit(code)


def contest_window(dj_cid):
    con = xcpcio.conn()
    try:
        with con.cursor() as cur:
            cur.execute(
                "SELECT UNIX_TIMESTAMP(FROM_UNIXTIME(starttime)), "
                "UNIX_TIMESTAMP(FROM_UNIXTIME(endtime)), "
                "UNIX_TIMESTAMP(FROM_UNIXTIME(deactivatetime)) "
                "FROM contest WHERE cid=%s", (dj_cid,))
            return cur.fetchone()
    finally:
        con.close()


def board_counts(dj_cid):
    con = xcpcio.conn()
    try:
        with con.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM contestproblem WHERE cid=%s", (dj_cid,))
            problems = int(cur.fetchone()[0])
            cur.execute("SELECT COUNT(*) FROM contestteam WHERE cid=%s", (dj_cid,))
            teams = int(cur.fetchone()[0])
            cur.execute("SELECT COUNT(*) FROM submission WHERE cid=%s", (dj_cid,))
            subs = int(cur.fetchone()[0])
            cur.execute("SELECT shortname FROM contestproblem WHERE cid=%s", (dj_cid,))
            local = {str(row[0]).strip() for row in cur.fetchall()}
    finally:
        con.close()
    return problems, teams, subs, local


def source_labels(xcp_cid):
    """Problem labels the board source declares (A..M), best effort."""
    try:
        cfg = xcpcio.get(xcpcio.DATA % (xcp_cid, "config"))
        return [str(p.get("label")).strip() for p in cfg.get("problems", [])
                if p.get("label")]
    except Exception:  # noqa: BLE001 - a warning only
        return []


def main():
    try:
        cfg = json.load(open(CFG, encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        fail("读取 %s 失败: %s" % (CFG, exc))
    kind = (cfg.get("source_kind") or "").strip()
    if kind == "qoj":
        # A QOJ results page is display-only: there is no run feed to seed, so
        # refresh the cached official table the console shows on /official.
        print("榜单来源是 QOJ 结果页：刷新官方榜单缓存（不改本地成绩）。")
        env = dict(os.environ, HOME="/home/accuber",
                   PLAYWRIGHT_BROWSERS_PATH="/home/accuber/.cache/ms-playwright")
        result = subprocess.run([PY, "/opt/qojconsole/fetch_official.py"], env=env,
                                capture_output=True, text=True)
        if result.returncode != 0:
            fail("刷新官方榜单缓存失败（返回码 %d）：%s"
                 % (result.returncode, (result.stderr or result.stdout or "").strip()[-300:]))
        print("官方榜单缓存已刷新: /var/lib/qojconsole/official.json")
        return 0
    if kind != "xcpcio":
        fail("当前比赛还没有配置可导入的榜单来源（source_kind=%r）。" % kind)

    dj = int(cfg.get("cid") or 0)
    xcp = (cfg.get("xcp_cid") or "").strip()
    url = (cfg.get("official_url") or "").strip()
    start_text = (cfg.get("start") or "").strip()
    if not dj or not xcp or not url or not start_text:
        fail("比赛配置不完整：需要 cid、开始时间和 XCPC.io 榜单链接。")

    duration_s = int(cfg.get("duration_min") or 300) * 60
    start_ts = int(time.mktime(time.strptime(start_text, "%Y-%m-%d %H:%M")))
    end_ts = start_ts + duration_s
    now = time.time()

    row = contest_window(dj)
    if not row or row[0] is None:
        fail("DOMjudge 里找不到比赛 cid=%d。" % dj)
    cur_start, cur_end = float(row[0]), float(row[1])
    deactivate = float(row[2]) if row[2] is not None else 0.0
    practice = deactivate > end_ts + 120 and deactivate > now

    print("比赛 cid=%d，设置时间 %s ~ %s（%d 分钟）%s"
          % (dj, time.strftime("%F %H:%M", time.localtime(start_ts)),
             time.strftime("%F %H:%M", time.localtime(end_ts)),
             duration_s // 60, "，补题模式开启" if practice else ""))

    if now < start_ts - 60:
        fail("比赛还没开始（%s 开始）；整榜导入会提前泄露结果，已取消。"
             % time.strftime("%F %H:%M", time.localtime(start_ts)), 3)

    if now < end_ts:
        # Live round: Settings is authoritative.  A reference-board seating
        # (whole ranking seeded at once) is deliberately back-dated; mixing that
        # window with Settings would move every already-seeded solve time.
        if abs(cur_start - start_ts) > 1 or abs(cur_end - end_ts) > 1:
            fail("本地比赛时间与设置不一致（本地 %s ~ %s）。为避免冲突，请先在设置页"
                 "重新保存一次，或等比赛结束后再导入终榜。"
                 % (time.strftime("%F %H:%M", time.localtime(cur_start)),
                    time.strftime("%F %H:%M", time.localtime(cur_end))))
        mode = "live"
    else:
        mode = "final"

    try:
        teams, runs = xcpcio.fetch_both(url, xcp)
        print("榜单源已刷新：队伍 %d，提交 %d" % (teams, runs))
    except Exception as exc:  # noqa: BLE001
        print("榜单源刷新失败（%s），改用本机缓存。" % exc)

    if mode == "final":
        # Align the window to Settings so every official run lands inside it,
        # and lift the freeze (unfreezetime = end) so the board is the final one.
        # Already-seeded mirrored rows are shifted together with the window; the
        # practice deadline (deactivatetime) is left untouched.
        xcpcio.set_contest_window(dj, start_ts, duration_s, 3600)
        print("已按设置对齐比赛时间并取消封榜（终榜）。")
        if practice:
            print("补题模式保持开启：比赛时间与补题截止时间不变，补题提交不计入榜单。")
        made = xcpcio.push(xcp, dj, due_start=start_ts, due=False)
    else:
        made = xcpcio.push(xcp, dj, due_start=cur_start, due=True)
        print("比赛进行中：只导入本地时钟已到达的提交，不会提前泄露结果。")

    problems, team_count, subs, local_labels = board_counts(dj)
    print("本次新增 %d 条；当前榜单：题目 %d，队伍 %d，提交 %d"
          % (made, problems, team_count, subs))

    labels = source_labels(xcp)
    missing = [label for label in labels if label not in local_labels]
    if missing:
        print("注意：来源榜单题号 %s 在本地没有对应题目；这些题的提交不会进入本地榜单，"
              "请核对榜单链接与 QOJ 比赛是否同一场。" % "、".join(missing))
    if mode == "final":
        print("榜单已按终榜显示（封榜已解除）。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
