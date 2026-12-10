#!/usr/bin/python3
# -*- coding: utf-8 -*-
"""Build (or rebuild) the contest workspace + 使用手册 for the current contest.

Run as root (it chowns the result to the contest user). Safe to run repeatedly.

  python3 /opt/qojmirror/mkws.py            # uses /etc/qojmirror/config.json
  python3 /opt/qojmirror/mkws.py --keep-old # do not delete other contest dirs
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time

CFG = "/etc/qojmirror/config.json"
ICPC = "/home/accuber/icpc"
USER = "accuber"
UID = 1000
GID = 1000
DJ_URL = "http://localhost"
LOGIN_URL = "http://localhost/login"


def sh(cmd):
    p = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    return p.returncode, p.stdout.strip(), p.stderr.strip()


def load_cfg():
    with open(CFG, encoding="utf-8") as f:
        return json.load(f)


def q(sql):
    rc, out, err = sh('mysql --defaults-file=/opt/qojjudge/.my.cnf -N -B domjudge -e %s' % shlex_quote(sql))
    if rc != 0:
        raise SystemExit("mysql failed: " + err)
    rows = []
    for line in out.splitlines():
        rows.append(line.split("\t"))
    return rows


def shlex_quote(s):
    return "'" + s.replace("'", "'\\''") + "'"


def contest_info(cid):
    rows = q("select name, shortname, starttime, endtime, freezetime from contest where cid=%d" % cid)
    def num(x):
        try:
            return int(float(x))
        except Exception:
            return 0

    name, shortname, start, end, freeze = rows[0]
    probs = q(
        "select cp.shortname, p.name, p.externalid from contestproblem cp "
        "join problem p on p.probid=cp.probid where cp.cid=%d order by cp.shortname" % cid
    )
    return name, shortname, num(start), num(end), num(freeze), probs


def fmt(ts):
    if not ts:
        return "-"
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


def acct(cid):
    """Plaintext password: prefer ~/.qoj/creds.json (what the user typed at capture),
    fall back to the local accounts db, never the bcrypt hash in domjudge.user."""
    cfg = load_cfg()
    user = cfg.get("our_team") or USER
    pw = ""
    try:
        with open("/home/accuber/.qoj/creds.json", encoding="utf-8") as f:
            c = json.load(f)
        if (c.get("user") or "").lower() == user.lower():
            pw = c.get("password", "")
    except Exception:
        pass
    if not pw:
        try:
            rc, out, _ = sh("sqlite3 /var/lib/qojconsole/accounts.db \"select password from accounts where username='%s'\"" % user)
            if rc == 0 and out and not out.startswith("$"):
                pw = out
        except Exception:
            pass
    if not pw:
        pw = "(与你的 qoj.ac 账号密码相同)"
    return user, pw


def ensure_tasks(ws, letter_list):
    d = os.path.join(ws, ".vscode")
    os.makedirs(d, exist_ok=True)
    tasks = {
        "version": "2.0.0",
        "tasks": [
            {
                "label": "build",
                "type": "shell",
                "command": "g++ -std=c++17 -O2 -Wall -Wextra -o /tmp/${fileBasenameNoExtension} ${file}",
                "group": {"kind": "build", "isDefault": True},
                "problemMatcher": ["$gcc"],
            },
            {
                "label": "run",
                "type": "shell",
                "command": "/tmp/${fileBasenameNoExtension}",
                "dependsOn": "build",
                "group": "test",
                "presentation": {"reveal": "always", "panel": "shared"},
            },
            {
                "label": "run-file",
                "type": "shell",
                "command": "/tmp/${fileBasenameNoExtension} < ${fileDirname}/${fileBasenameNoExtension}.in",
                "dependsOn": "build",
                "group": "test",
                "presentation": {"reveal": "always", "panel": "shared"},
            },
            {
                "label": "submit",
                "type": "shell",
                "command": "/usr/local/bin/submit --problem ${fileBasenameNoExtension} --language=cpp ${file}",
                "dependsOn": "build",
                "presentation": {"reveal": "always", "panel": "shared", "clear": True},
                "problemMatcher": [],
            },
        ],
    }
    with open(os.path.join(d, "tasks.json"), "w", encoding="utf-8") as f:
        json.dump(tasks, f, ensure_ascii=False, indent=4)
    settings = {
        "files.associations": {"*.cpp": "cpp"},
        "C_Cpp.default.cppStandard": "c++17",
        "editor.tabSize": 4,
        "files.exclude": {"**/__pycache__": True},
    }
    with open(os.path.join(d, "settings.json"), "w", encoding="utf-8") as f:
        json.dump(settings, f, ensure_ascii=False, indent=4)


TPL = """#include <bits/stdc++.h>
using namespace std;

int main() {
    ios::sync_with_stdio(false);
    cin.tie(nullptr);

    return 0;
}
"""


def build_workspace(cfg, cid):
    name, shortname, start, end, freeze, probs = contest_info(cid)
    ws = os.path.join(ICPC, "c%d" % cfg.get("qoj_cid", cid))
    os.makedirs(ws, exist_ok=True)
    for sub in ("src", "statements"):
        os.makedirs(os.path.join(ws, sub), exist_ok=True)
    letters = []
    for letter, pname, ext in probs:
        # Preserve the upstream QOJ problem id in contest.json.  djimport
        # needs it to repair/re-import an existing DOMjudge problem whose
        # historical externalid may contain only a display letter.
        pid_match = re.search(r"(\d+)\s*$", str(ext or ""))
        letters.append((letter, pname, int(pid_match.group(1)) if pid_match else None))
        src = os.path.join(ws, "src", letter + ".cpp")
        if not os.path.exists(src) or os.path.getsize(src) == 0:
            with open(src, "w", encoding="utf-8") as f:
                f.write(TPL)
        # 不预置 .in：选手自己在终端里敲输入或用自己建的输入文件
        ini = os.path.join(ws, "src", letter + ".in")
        if os.path.exists(ini):
            try:
                os.remove(ini)
            except OSError:
                pass
    ensure_tasks(ws, [(letter, title) for letter, title, _pid in letters])

    # qojsync's manifest is the authoritative upstream problem list.  Never
    # replace it with a partial or stale database projection after an import.
    manifest_path = os.path.join(ws, "contest.json")
    try:
        with open(manifest_path, encoding="utf-8") as f:
            upstream = json.load(f)
        if int(upstream.get("cid") or 0) == int(cfg.get("qoj_cid") or 0):
            upstream_pairs = {
                (p.get("letter"), int(p["pid"]))
                for p in upstream.get("problems", []) if p.get("letter") and p.get("pid")
            }
            database_pairs = {(letter, pid) for letter, _title, pid in letters if pid}
            if upstream_pairs and upstream_pairs != database_pairs:
                raise RuntimeError(
                    "refusing to replace complete QOJ manifest: upstream=%s database=%s"
                    % (sorted(upstream_pairs), sorted(database_pairs)))
    except FileNotFoundError:
        pass

    contest = {
        "cid": cfg.get("qoj_cid"),
        "alias": cfg.get("alias"),
        "name": name,
        "url": "https://qoj.ac/contest/%s" % cfg.get("qoj_cid"),
        "results": "https://qoj.ac/results/%s" % cfg.get("alias"),
        "start": fmt(start),
        "end": fmt(end),
        "freeze": fmt(freeze),
        "synced": time.strftime("%Y-%m-%d %H:%M:%S"),
        "problems": [
            {"letter": l, "title": t, "pid": pid, "pdf": "statements/%s.pdf" % l}
            for l, t, pid in letters
        ],
    }
    manifest_tmp = manifest_path + ".tmp"
    with open(manifest_tmp, "w", encoding="utf-8") as f:
        json.dump(contest, f, ensure_ascii=False, indent=1)
    os.replace(manifest_tmp, manifest_path)

    user, pw = acct(cid)
    first = letters[0][0] if letters else "A"
    last = letters[-1][0] if letters else "A"
    rows = "\n".join(
        "| %s | %s | `statements/%s.pdf` | `src/%s.cpp` |" % (l, t, l, l)
        for l, t, _pid in letters
    )
    wsrel = "~/icpc/" + os.path.basename(ws)
    manual = f"""# ICPC 比赛使用手册

## 比赛

- 名称：**{name}**
- 时间：{fmt(start)} ～ {fmt(end)}（{fmt(freeze)} 封榜）

## DOMJudge平台登录

| 项目 | 值 |
| ---- | ---- |
| 地址 | {LOGIN_URL} |
| 账号 | `{user}` |
| 密码 | `{pw}` |

## 文件位置

- 工作区根目录（用 VS Code 打开这个）：`{wsrel}`
- 代码目录：`{wsrel}/src/`（`{first}.cpp … {last}.cpp` 已就位）
- 题目 PDF：`{wsrel}/statements/`
- 本手册：`{wsrel}/使用手册.md`，桌面也有一份（`~/桌面/使用手册.md`）

## 终端编译 / 运行 / 提交

先进入工作目录（每次新开终端都要先做这一步）：

```bash
cd {wsrel}
```

### 1. 编译

```bash
g++ -std=c++17 -O2 -Wall -Wextra -o A src/A.cpp
```

把 `A` 换成你正在做的题号（B、C、…、J）。

### 2. 运行

**方式一：直接在终端里敲输入**（敲完按 `Ctrl+D` 结束输入）

```bash
./A
```

**方式二：自己写一个输入文件，再喂进去**（文件名随意，仓库里不预置 `.in`）

```bash
nano my.in          # 或 gedit my.in / vim my.in，写完保存
A < my.in
```

### 3. 提交

```bash
/usr/local/bin/submit --problem a --language=cpp src/A.cpp
```

`--problem` 用题号（a…j），`--language` 可用 `cpp` / `c` / `java` / `py3`。
提交只需等待一行 `submitted to DOMjudge: submission N` 的输出，命令立刻返回；
判决请到 DOMjudge 的 `Home`（Submissions 表）查看，10–20 秒出结果。
终端提交与网页提交是同一个身份（当前绑定的账号），不需要任何密码。

## VS Code

```bash
cd {wsrel}
code .
```

- `Ctrl+Shift+B` → 编译当前文件（build）
- `Ctrl+Shift+P` → `Run Task` → `run`（终端里敲输入）/ `run-file`（读你自己建的 `src/X.in`）/ `submit` 提交
- 代码模板已放在 `src/A.cpp … src/J.cpp`，直接改

## 注意

- 每题只能看到自己的提交，排名在 `Scoreboard`。
- 比赛结束前 1 小时封榜
- 提交会真实发到 qoj.ac，计入你的比赛记录，别拿它当调试。
"""
    with open(os.path.join(ws, "使用手册.md"), "w", encoding="utf-8") as f:
        f.write(manual)
    with open(os.path.join(ICPC, "使用手册.md"), "w", encoding="utf-8") as f:
        f.write(manual)
    desk = desktop_dir()
    os.makedirs(desk, exist_ok=True)
    with open(os.path.join(desk, "使用手册.md"), "w", encoding="utf-8") as f:
        f.write(manual)
    html = ("<!doctype html><meta charset='utf-8'><title>ICPC 使用手册</title>"
            "<style>body{font-family:system-ui,'Noto Sans CJK SC',sans-serif;max-width:900px;"
            "margin:40px auto;padding:0 20px;line-height:1.7;color:#222}"
            "code,pre{background:#f4f4f4;border-radius:4px}pre{padding:12px;overflow:auto}"
            "code{padding:2px 5px}table{border-collapse:collapse}td,th{border:1px solid #ccc;"
            "padding:4px 10px}</style><body>")
    for line in manual.splitlines():
        if line.startswith("# "):
            html += "<h1>%s</h1>" % line[2:]
        elif line.startswith("## "):
            html += "<h2>%s</h2>" % line[3:]
        elif line.startswith("```"):
            html += "" if line.strip() == "```" else "<pre>"
        elif line.startswith("|"):
            html += "<p><code>%s</code></p>" % line.replace("|", " ")
        elif not line.strip():
            html += ""
        else:
            html += "<p>%s</p>" % line
    html += "</body>"
    with open(os.path.join(desk, "使用手册.html"), "w", encoding="utf-8") as f:
        f.write(html)
    # Only the manual lives in the workspace: a second README next to it kept
    # drifting out of date and told people the same thing with different words.
    for stale in (os.path.join(ws, "README.md"), os.path.join(ICPC, "README.md")):
        try:
            os.unlink(stale)
        except FileNotFoundError:
            pass
    return ws, len(letters)


def desktop_dir():
    """Real XDG desktop (Chinese locale -> ~/桌面, not ~/Desktop)."""
    try:
        rc, out, _ = sh("sudo -u %s xdg-user-dir DESKTOP" % USER)
        if rc == 0 and out.startswith("/"):
            return out
    except Exception:
        pass
    for cand in ("/home/accuber/桌面", "/home/accuber/Desktop"):
        if os.path.isdir(cand):
            return cand
    return "/home/accuber/桌面"


def clean_old(ws, keep_old=False):
    if keep_old:
        return []
    removed = []
    for name in os.listdir(ICPC):
        p = os.path.join(ICPC, name)
        if not os.path.isdir(p) or os.path.abspath(p) == os.path.abspath(ws):
            continue
        shutil.rmtree(p, ignore_errors=True)
        removed.append(name)
    return removed


def chown_all():
    sh("chown -R %d:%d %s" % (UID, GID, ICPC))
    for p in (desktop_dir(), "/home/accuber/Desktop"):
        if os.path.isdir(p):
            sh("chown -R %d:%d %s" % (UID, GID, p))


def main():
    keep_old = "--keep-old" in sys.argv
    cfg = load_cfg()
    cid = cfg.get("cid")
    if not cid:
        raise SystemExit("no cid in config")
    ws, n = build_workspace(cfg, cid)
    removed = clean_old(ws, keep_old)
    chown_all()
    print("workspace: %s (%d problems)" % (ws, n))
    print("removed old: %s" % (", ".join(removed) if removed else "-"))
    print("manual: %s/使用手册.md + %s/使用手册.md" % (ws, desktop_dir()))


if __name__ == "__main__":
    main()
