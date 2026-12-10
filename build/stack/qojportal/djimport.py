#!/home/accuber/.qojenv/.venv/bin/python
"""Import/sync QOJ contest into DOMjudge (contest + problems with PDF statements)."""
import datetime
import glob
import io
import json
import os
import re
import sys
import zipfile
import traceback
import time

import requests

BASE = "http://localhost/api/v4"
DJ_API_PASSWORD = os.environ.get("DJ_API_PASS")
if not DJ_API_PASSWORD:
    raise RuntimeError("DJ_API_PASS is required in /etc/qojbridge.env")
AUTH = (os.environ.get("DJ_API_USER", "admin"), DJ_API_PASSWORD)
try:
    _cfg0 = json.load(open("/etc/qojmirror/config.json"))
    WS = os.environ.get("QOJ_WS") or "/home/accuber/icpc/c%s" % _cfg0.get("qoj_cid")
except Exception:
    WS = "/home/accuber/icpc/wuhan"
STMT_DIR = "/home/accuber/.qojenv/statements"

S = requests.Session()
S.auth = AUTH
S.headers["Accept"] = "application/json"

COLORS = ["#e6194b", "#3cb44b", "#ffe119", "#4363d8", "#f58231", "#911eb4",
          "#46f0f0", "#f032e6", "#bcf60c", "#fabebe", "#008080", "#e6beff",
          "#9a6324"]


def call(method, path, **kw):
    if "json" in kw:
        payload = kw.pop("json")
        kw["data"] = {"json": json.dumps(payload)}
    r = S.request(method, BASE + path, **kw)
    if r.status_code >= 300:
        return {"__error__": "%s %s -> %s %s" % (method, path, r.status_code, r.text[:1200])}
    txt = r.text.strip()
    if not txt:
        return {}
    try:
        return r.json()
    except Exception:
        return {"__text__": txt}


def playwright_chromium():
    """Locate the revision installed by Playwright during first boot."""
    candidates = sorted(glob.glob("/home/accuber/.cache/ms-playwright/chromium-*/chrome-linux*/chrome"))
    return candidates[-1] if candidates else None


CHROME = playwright_chromium()


def html_to_pdf(cid, pid, letter, browser=None):
    """Render just the statement article to PDF (MathJax via CDN)."""
    import json
    import tempfile
    import urllib.parse

    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", "/home/accuber/.cache/ms-playwright")
    from playwright.sync_api import sync_playwright

    url = ("https://qoj.ac/contest/%d/problem/%d/statement/zh_cn" % (int(cid), int(pid)))
    html = None
    try:
        import json as _json
        from curl_cffi import requests as _creq
        ss = _creq.Session(impersonate="chrome")
        ss.headers.update({"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) "
                                         "AppleWebKit/537.36 (KHTML, like Gecko) "
                                         "Chrome/131.0.0.0 Safari/537.36"})
        try:
            ck = _json.load(open("/home/accuber/.qoj/cookies.json"))
            if isinstance(ck, dict):
                ck = [ck]
            for c in ck:
                ss.cookies.set(c.get("name"), c.get("value"))
        except Exception:
            pass
        for lang in ("zh_cn", "default"):
            _qc = cid
            try:
                import json as _json
                with open("/etc/qojmirror/config.json") as _f:
                    _qc = int(_json.load(_f).get("qoj_cid") or cid)
            except Exception:
                pass
            r = ss.get("https://qoj.ac/contest/%d/problem/%d/statement/%s"
                       % (int(_qc), int(pid), lang), timeout=40)
            print("%s: %s -> %s len=%d article=%s" % (
                letter, lang, r.status_code, len(r.text),
                "uoj-article" in r.text), flush=True)
            if r.status_code == 200 and "uoj-article" in r.text:
                html = r.text
                break
    except Exception as exc:  # noqa: BLE001
        print("%s: fetch failed: %s" % (letter, str(exc)[:150]), flush=True)

    if not html:
        print("%s: no statement html" % letter, flush=True)
        traceback.print_exc()
        return None

    # keep only the article body
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, "lxml")
        art = soup.select_one(".uoj-article")
        if art is None:
            print("%s: no .uoj-article in html" % letter, flush=True)
            return None
        inner = art.decode_contents()
        title_el = soup.select_one("title")
        title = title_el.get_text() if title_el else letter
    except Exception as exc:  # noqa: BLE001
        print("%s: parse failed: %s" % (letter, str(exc)[:150]), flush=True)
        return None

    page_html = """<!doctype html><html><head><meta charset="utf-8">
<base href="https://qoj.ac/">
<title>%(title)s</title>
<style>
body{font-family:"Noto Serif CJK SC","DejaVu Serif",serif;font-size:15px;line-height:1.7;
     margin:0;padding:0;color:#000}
h1,h2,h3{font-family:"Noto Sans CJK SC",sans-serif}
pre{background:#f6f8fa;border:1px solid #d0d7de;border-radius:4px;padding:8px 10px;
    white-space:pre-wrap;word-break:break-word;font-size:13px}
code{font-family:"DejaVu Sans Mono",monospace}
table{border-collapse:collapse;margin:8px 0}
table td,table th{border:1px solid #999;padding:3px 8px}
img{max-width:100%%}
</style>
<script>
window.MathJax = {tex:{inlineMath:[['$','$'],['\\\\(','\\\\)']],displayMath:[['$$','$$'],['\\\\[','\\\\]']]},
                  svg:{fontCache:'local'}, startup:{typeset:true}};
</script>
<script src="http://127.0.0.1:8090/mj.js"></script>
</head><body>%(body)s</body></html>""" % {"title": title, "body": inner}

    tmp = tempfile.mkdtemp(prefix="stmt")
    src = os.path.join(tmp, "p.html")
    with open(src, "w", encoding="utf-8") as f:
        f.write(page_html)
    out = os.path.join(tmp, "%s.pdf" % letter)

    try:
        br = browser
        _pw = None
        if br is None:
            _pw = sync_playwright().start()
            br = _pw.chromium.launch(headless=True, args=["--no-sandbox"])
        if True:
            page = br.new_page()
            page.goto("file://" + src, wait_until="load", timeout=60000)
            try:
                page.wait_for_function(
                    "window.MathJax && MathJax.typesetPromise ? true : false",
                    timeout=30000)
                page.evaluate("async () => { await MathJax.typesetPromise(); }")
            except Exception as _e:
                print("%s: mathjax not ready: %s" % (letter, str(_e)[:80]))
            try:
                page.wait_for_function(
                    "() => !document.body.innerText.includes('$')", timeout=30000)
            except Exception:
                pass
            if page.evaluate("document.body.innerText.includes('$')"):
                raise RuntimeError("statement still has bare $ (mathjax failed)")
            page.pdf(path=out, format="A4", print_background=True,
                     margin={"top": "14mm", "bottom": "14mm",
                             "left": "12mm", "right": "12mm"})
            page.close()
            if _pw is not None:
                br.close()
                _pw.stop()
        if os.path.getsize(out) > 1000:
            print("%s: PDF_FROM_PAGE (%d bytes, article+mathjax)"
                  % (letter, os.path.getsize(out)), flush=True)
            return out
    except Exception as exc:  # noqa: BLE001
        print("%s: playwright pdf failed: %s" % (letter, str(exc)[:200]), flush=True)
    return None


def _limits_from_html(h):
    tl = re.search(r"Time Limit:\s*([0-9]+(?:\.[0-9]+)?)\s*s", h)
    ml = re.search(r"Memory Limit:\s*([0-9]+)\s*MB", h)
    values = (float(tl.group(1)) if tl else None,
              int(ml.group(1)) if ml else None)
    return values if all(value and value > 0 for value in values) else (None, None)


def statement_limits(pid, cid):
    """Read exact QOJ limits, caching the statement HTML beside the workspace.

    The workspace statements directory normally contains A.pdf, B.pdf, ...;
    treating it as a cache of <pid>.html silently produced 1s/1024MB defaults.
    Fetching the public statement page is cheap and lets a temporary QOJ error
    fail the import instead of publishing a contest with invented limits.
    """
    cache = os.path.join(WS, ".statement-html")
    path = os.path.join(cache, "%d.html" % pid)
    if os.path.exists(path):
        h = open(path, encoding="utf-8", errors="ignore").read()
        limits = _limits_from_html(h)
        if all(limits):
            return limits
    try:
        from curl_cffi import requests as _creq
        ss = _creq.Session(impersonate="chrome")
        try:
            cookies = json.load(open("/home/accuber/.qoj/cookies.json"))
            if isinstance(cookies, dict):
                cookies = [cookies]
            for cookie in cookies:
                if cookie.get("name") and cookie.get("value"):
                    ss.cookies.set(cookie["name"], cookie["value"])
        except Exception:
            pass
        for lang in ("default", "zh_cn"):
            url = ("https://qoj.ac/contest/%d/problem/%d/statement/%s"
                   % (int(cid), int(pid), lang))
            response = ss.get(url, timeout=40)
            if response.status_code != 200 or "uoj-article" not in response.text:
                continue
            limits = _limits_from_html(response.text)
            if all(limits):
                os.makedirs(cache, exist_ok=True)
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(response.text)
                return limits
    except Exception as exc:  # noqa: BLE001
        print("limits fetch failed for pid %s: %s" % (pid, str(exc)[:160]))
    return None, None


def ini_quote(value):
    """Quote a PHP INI value (apostrophes, ! and words like 'on' are special)."""
    return '"%s"' % str(value).replace("\\", "\\\\").replace('"', '\\"')


def make_zip(letter, pid, title, timelimit, memlimit, pdf_path):
    buf = io.BytesIO()
    _t = " ".join(str(title).split())
    ini = "\n".join([
        "name=%s" % ini_quote(_t),
        "timelimit=%s" % ("%g" % float(timelimit)),
        "externalid=%s" % ini_quote("qoj-%d" % pid),
        "short-name=%s" % ini_quote(letter),
        "color=%s" % ini_quote(COLORS[(ord(letter) - 65) % len(COLORS)]),
        "points=1",
        "allow_submit=true",
        "allow_judge=true",
        "",
    ])
    yaml = "\n".join([
        "name: %s" % json.dumps(str(title), ensure_ascii=False),
        "limits:",
        "  memory: %d" % memlimit,
        "validation: default",
        "",
    ])
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("domjudge-problem.ini", ini)
        z.writestr("problem.yaml", yaml)
        if pdf_path:
            with open(pdf_path, "rb") as f:
                z.writestr("problem_statement/problem.pdf", f.read())
    buf.seek(0)
    return buf


def repair_statements(cid, ws):
    """Fill in statements the API import left empty, straight from the workspace PDFs.

    DOMjudge keeps the statement in problem.problemtext; a problem created through
    another path (an older placeholder, a manual insert) stays text-less and the
    team page simply shows no 'text' button, which looks like 'the problems never
    finished downloading'.  Anything still empty gets the PDF we already fetched.
    """
    import subprocess as _sp
    q = ("SELECT cp.shortname, cp.probid, COALESCE(LENGTH(p.problemtext), 0) "
         "FROM contestproblem cp JOIN problem p ON p.probid = cp.probid "
         "WHERE cp.cid = %d ORDER BY cp.shortname" % int(cid))
    probe = _sp.run(["mysql", "-N", "-B", "domjudge", "-e", q],
                    capture_output=True, text=True)
    if probe.returncode != 0:
        print("statement database query failed: %s" % probe.stderr.strip()[:300])
        return 0, ["database-query-failed"]
    attempted = []
    for line in probe.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        letter, probid, length = parts[0], parts[1], int(parts[2] or 0)
        if length:
            continue
        pdf = os.path.join(ws, "statements", "%s.pdf" % letter)
        if not os.path.exists(pdf):
            continue
        sql = ("UPDATE problem SET problemtext = LOAD_FILE('%s'), problemtext_type = 'pdf' "
               "WHERE probid = %s" % (pdf.replace("'", "''"), probid))
        update = _sp.run(["mysql", "domjudge", "-e", sql], capture_output=True, text=True)
        if update.returncode != 0:
            print("statement repair failed for %s: %s" % (letter, update.stderr.strip()[:200]))
            continue
        attempted.append(letter)
    verify = _sp.run(["mysql", "-N", "-B", "domjudge", "-e", q],
                     capture_output=True, text=True)
    if verify.returncode != 0:
        print("statement verification failed: %s" % verify.stderr.strip()[:300])
        return 0, ["database-verify-failed"]
    missing = []
    for line in verify.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) >= 3 and not int(parts[2] or 0):
            missing.append(parts[0])
    fixed = [letter for letter in attempted if letter not in missing]
    if fixed:
        print("statements repaired from the workspace: %s" % " ".join(fixed))
    if missing:
        print("!! still no statement for: %s (QOJ download or database repair failed)" % " ".join(missing))
    return len(fixed), missing

def main():
    cfg = json.load(open(os.path.join(WS, "contest.json")))
    cid_qoj = cfg["cid"]
    shortname = "qoj%d" % cid_qoj
    problems = cfg["problems"]
    letters = [p.get("letter") for p in problems]
    if (not problems or any(not p.get("letter") or not p.get("pid") for p in problems)
            or len(set(letters)) != len(letters)):
        print("MANIFEST_INVALID: every problem needs a unique letter and QOJ pid")
        return 1

    cid = None
    for c in call("GET", "/contests") or []:
        if isinstance(c, dict) and c.get("shortname") == shortname:
            cid = c["id"]
    if cid is None:
        start = (datetime.datetime.now().astimezone()
                 - datetime.timedelta(minutes=5)).isoformat(timespec="seconds")
        body = {
            "formal_name": cfg.get("name") or shortname,
            "name": cfg.get("name") or shortname,
            "shortname": shortname,
            "id": shortname,
            "start_time": start,
            "duration": "5:00:00.000",
            "penalty_time": 20,
            "scoreboard_freeze_duration": "1:00:00.000",
        }
        res = call("POST", "/contests",
                   files={"json": ("contest.json", json.dumps(body).encode(), "application/json")})
        if isinstance(res, dict) and "__error__" in res:
            print("CREATE CONTEST FAILED:", res["__error__"])
            return 1
        for c in call("GET", "/contests") or []:
            if isinstance(c, dict) and c.get("shortname") == shortname:
                cid = c["id"]
        print("contest created: cid=%s" % cid)
    else:
        print("contest exists: cid=%s" % cid)

    have = {}
    for cp in call("GET", "/contests/%s/problems" % cid) or []:
        if isinstance(cp, dict):
            have[cp.get("short_name") or cp.get("label")] = cp.get("id")

    ok = 0
    failed = []
    print("FN", html_to_pdf.__module__, html_to_pdf.__code__.co_firstlineno, flush=True)
    for p in problems:
        time.sleep(3)  # QOJ rate limit
        letter, title = p["letter"], p["title"]
        pid = p.get("pid")
        if not pid:
            try:
                import subprocess as _sp
                _q = ("SELECT pr.externalid FROM contestproblem cp JOIN problem pr "
                      "ON pr.probid = cp.probid WHERE cp.cid = %d AND cp.shortname = '%s'"
                      % (int(cid), letter))
                _out = _sp.run(["mysql", "-N", "-B", "domjudge", "-e", _q],
                               capture_output=True, text=True).stdout.strip()
                if _out:
                    pid = int(re.sub(r"\D", "", _out.splitlines()[0]))
            except Exception as _e:
                print("DBG pid lookup failed %s: %s" % (letter, _e))
        if not pid:
            print("%s: cannot resolve qoj pid, skipped" % letter)
            failed.append(letter)
            continue
        pdf = os.path.join(WS, "statements", "%s.pdf" % letter)
        print("DBG WS=%s %s pid=%s exists=%s" % (WS, letter, pid, os.path.exists(pdf)))
        if not os.path.exists(pdf):
            pdf = html_to_pdf(cid, pid, letter)
            if not pdf:
                print("%s: NO_PDF (page fallback failed) -> importing without statement" % letter)
        tl, ml = statement_limits(pid, cid_qoj)
        if not tl or not ml:
            print("%s LIMITS_FAILED: refusing to invent time/memory limits" % letter)
            failed.append(letter)
            continue
        buf = make_zip(letter, pid, title, tl, ml, pdf)
        data = {}
        if letter in have:
            data["problem"] = str(have[letter])
        res = call("POST", "/contests/%s/problems" % cid, data=data,
                   files={"zip": ("%s.zip" % letter, buf.getvalue(), "application/zip")})
        if isinstance(res, dict) and "__error__" in res:
            print("%s FAILED: %s" % (letter, res["__error__"][:1200]))
            failed.append(letter)
            continue
        ok += 1
        print("%s ok (tl=%ss ml=%sMB) probid=%s" % (letter, tl, ml, res.get("problem_id")))

    print("\n=== %d/%d problems in contest %s ===" % (ok, len(problems), cid))
    final_letters = set()
    final_problems = call("GET", "/contests/%s/problems" % cid)
    if not isinstance(final_problems, list):
        print("FINAL_RECONCILIATION_FAILED: %s" % final_problems)
        failed.append("final-reconciliation")
        final_problems = []
    for cp in final_problems:
        if isinstance(cp, dict):
            final_letter = cp.get("short_name") or cp.get("label")
            final_letters.add(final_letter)
            print("  %s  %-55s tl=%s" % (final_letter,
                                         (cp.get("name") or "")[:55], cp.get("time_limit")))
    missing_cards = sorted({p["letter"] for p in problems} - final_letters)
    if missing_cards:
        print("MISSING_PROBLEMS: %s" % " ".join(missing_cards))
    repaired, still_missing = repair_statements(cid, WS)
    print("statements: %d repaired, %d still missing" % (repaired, len(still_missing)))
    print("\nteam UI: http://localhost/team   jury UI: http://localhost/jury")
    incomplete = bool(failed or missing_cards or still_missing or ok != len(problems))
    return 1 if incomplete else 0


if __name__ == "__main__":
    sys.exit(main())
