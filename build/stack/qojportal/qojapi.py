"""QOJ bridge core library — session, contest sync, submit, standings.

Works against qoj.ac with the long-lived __Host-UOJREMEMBER cookie produced
by one interactive login (see ~/.qoj/cookies.json).
"""
import json
import os
import re
import sys
import time

from curl_cffi import CurlMime, requests as creq

QOJ = "https://qoj.ac"
HOME = os.path.expanduser("~")
COOKIE_FILE = os.path.join(HOME, ".qoj", "cookies.json")
WORKROOT = os.path.join(HOME, "icpc")

_LAST_REQ = [0.0]
MIN_INTERVAL = 3.5


class QOJError(RuntimeError):
    pass


def _throttle():
    dt = time.time() - _LAST_REQ[0]
    if dt < MIN_INTERVAL:
        time.sleep(MIN_INTERVAL - dt)
    _LAST_REQ[0] = time.time()


def session():
    if not os.path.exists(COOKIE_FILE):
        raise QOJError("no cookie file; run `qojsync login` first")
    with open(COOKIE_FILE) as f:
        ck = json.load(f)
    # cookies.json contains only cookies captured for qoj.ac.  Keep every
    # non-empty cookie: QOJ can rename its authenticated session cookie, and
    # filtering to legacy __Host-UOJ* names makes a successful bind unusable.
    jar = {c["name"]: c["value"] for c in ck
           if c.get("name") and c.get("value")}
    hdr = {"Cookie": "; ".join("%s=%s" % kv for kv in jar.items())}
    s = creq.Session(impersonate="chrome", headers=hdr, timeout=60)
    return s


def get(s, url, **kw):
    _throttle()
    r = s.get(url, allow_redirects=True, **kw)
    return r


CF_MARKERS = ("Just a moment", "challenge-platform", "cf-challenge", "请稍候")


def is_challenge(text):
    head = (text or "")[:6000]
    return any(m in head for m in CF_MARKERS)


RESULT_WORDS = {
    "compile error": "CE",
    "compilation error": "CE",
    "waiting": "",
    "judging": "",
    "queued": "",
    "": "",
}


KNOWN_CODES = (
    "AC", "WA", "TL", "TLE", "ML", "MLE", "OL", "OLE", "PE", "RE", "SE",
    "CE", "PC", "UKE", "FAIL", "SKIP", "HACK", "IEL",
)

# long verdict names QOJ may print instead of the short code
CODE_WORDS = (
    ("ACCEPTED", "AC"),
    ("WRONGANSWER", "WA"),
    ("TIMELIMIT", "TL"),
    ("MEMORYLIMIT", "ML"),
    ("OUTPUTLIMIT", "OL"),
    ("PRESENTATIONERROR", "PE"),
    ("RUNTIMEERROR", "RE"),
    ("DANGEROUSSYS", "SE"),
    ("SYSTEMERROR", "SE"),
    ("INVALIDINTERACTION", "IEL"),
    ("COMPILATIONERROR", "CE"),
    ("COMPILEERROR", "CE"),
    ("PARTIALLYCORRECT", "PC"),
    ("UNKNOWNERROR", "UKE"),
    ("JUDGEFAILED", "FAIL"),
    ("JUDGEMENTFAILED", "FAIL"),
    ("JUDGMENTFAILED", "FAIL"),
    ("EXTRATESTFAILED", "WA"),
    ("HACKED", "HACK"),
    ("SKIPPED", "SKIP"),
)


def norm_code(text, full=None, score=None):
    """Fold whatever QOJ prints in the result column into a short code.

    QOJ shows 'AC ✓' for accepted, 'TL' for time limit, and a bare number such
    as '51' for a partially correct submission.
    """
    raw = (text or "").strip()
    t = re.sub(r"[^A-Za-z]", "", raw).upper()
    if not t:
        # numeric cell: a partial score
        try:
            s = float(score)
            f = float(full) if full not in (None, "") else 100.0
        except (TypeError, ValueError):
            return ""
        return "AC" if f and s >= f else "PC"
    for k in KNOWN_CODES:
        if t.startswith(k):
            return k
    for word, code in CODE_WORDS:
        if t.startswith(word):
            return code
    return t[:6]


def verdict_map(s, cid):
    """{sid: (short_code, score)} from ONE contest submissions list page.

    Rows whose result is not a uoj-score link (Compile Error / Waiting / Judging)
    are included too, so a CE is never mistaken for 'still pending'.
    """
    r = get(s, "%s/contest/%d/submissions" % (QOJ, cid))
    if is_challenge(r.text):
        raise QOJError("cloudflare challenge on the submissions list")
    text = r.text
    starts = [(m.start(), m.group(1))
              for m in re.finditer(r'<tr>\s*<td>\s*<a href="/submission/(\d+)"', text)]
    out = {}
    for i, (pos, sid) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else len(text)
        row = text[pos:end]
        m = re.search(
            r'class="uoj-score"[^>]*?data-full="([\d.]+)"[^>]*?data-score="(-?[\d.]+)"'
            r'[^>]*?>\s*([^<]*)<', row)
        if m:
            out[int(sid)] = (norm_code(m.group(3), m.group(1), m.group(2)), m.group(2))
            continue
        tds = re.findall(r'<td>(.*?)</td>', row, re.S)
        res = ""
        if len(tds) > 3:
            res = re.sub(r'<[^>]+>', ' ', tds[3])
            res = re.sub(r'\s+', ' ', res).strip()
        if res:
            out[int(sid)] = (RESULT_WORDS.get(res.lower(), res), "0")
    return out


def _status_error(r, what):
    raise QOJError("%s failed: HTTP %s -> %s" % (what, r.status_code, r.url))


def contest_id(url_or_id):
    m = re.search(r"/contest/(\d+)", str(url_or_id))
    if m:
        return int(m.group(1))
    return int(url_or_id)


def parse_contest(html_text, cid):
    """Return list of {letter, pid, title} in problem order.

    QOJ links may end with /statement/en (login-only contests) or with the
    bare problem id (mirror contests), so a trailing path segment is allowed.
    """
    rows = []
    pat = re.compile(
        r'<td[^>]*>\s*([A-Z])\s*</td>\s*<td>\s*'
        r'<a href="[^"]*/contest/%d/problem/(\d+)(?:/[^"]*)?"[^>]*>(.*?)</a>' % cid, re.S)
    for m in pat.finditer(html_text):
        letter, pid, title = m.group(1), int(m.group(2)), m.group(3)
        title = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", title)).strip()
        rows.append({"letter": letter, "pid": pid, "title": title})
    return rows


def contest_name(html_text):
    m = re.search(r"<title>(.*?)</title>", html_text, re.S)
    if not m:
        return ""
    name = re.sub(r"\s+", " ", m.group(1)).strip()
    for suffix in (" - Dashboard - Contest - QOJ.ac", " - Dashboard - Contest",
                   " - Contest - QOJ.ac", " - QOJ.ac"):
        if name.endswith(suffix):
            name = name[: -len(suffix)]
    return name.strip()


def contest_alias(html_text, cid):
    m = re.search(r'href="/results/([^"]+)"[^>]*>\s*External Standings', html_text)
    if not m:
        m = re.search(r'href="/results/([^"]+)"[^>]*role="tab"[^>]*>\s*External', html_text)
    return m.group(1) if m else "QOJ%d" % cid


def fetch_contest(s, cid):
    url = "%s/contest/%d" % (QOJ, cid)
    r = get(s, url)
    if "/login" in r.url:
        raise QOJError("not logged in (cookie expired?)")
    if r.status_code != 200:
        _status_error(r, "fetch contest")
    return r.text


def download_statement_pdf(s, cid, pid, dest):
    url = "%s/download.php?type=statement&id=%d&contest_id=%d" % (QOJ, pid, cid)
    r = get(s, url)
    if r.status_code != 200 or not r.content.startswith(b"%PDF"):
        return None
    with open(dest, "wb") as f:
        f.write(r.content)
    return dest


def download_attachments(s, cid, pid, dest):
    url = "%s/download.php?type=problem&id=%d&contest_id=%d" % (QOJ, pid, cid)
    r = get(s, url)
    if r.status_code != 200 or b"PK" not in r.content[:4]:
        return None
    with open(dest, "wb") as f:
        f.write(r.content)
    return dest


# ---------------------------------------------------------------- submit

LANG_ALIASES = {
    "cpp": "C++17", "c++": "C++17", "cpp17": "C++17", "c++17": "C++17",
    "cpp14": "C++14", "c++14": "C++14", "cpp20": "C++20", "c++20": "C++20",
    "cpp11": "C++11", "c++11": "C++11", "cpp23": "C++23", "c++23": "C++23",
    "c": "C11", "c11": "C11", "c99": "C99",
    "py": "Python3", "python": "Python3", "python3": "Python3", "py3": "Python3",
    "pypy": "PyPy3", "pypy3": "PyPy3",
    "java": "Java17", "java8": "Java8", "java11": "Java11",
    "java17": "Java17", "java21": "Java21",
    "rust": "Rust", "go": "Go", "kotlin": "Kotlin", "pascal": "Pascal", "ruby": "Ruby",
}


def norm_lang(s):
    return LANG_ALIASES.get(str(s).strip().lower(), s)


VERDICTS = [
    ("Accepted", "AC"),
    ("Wrong Answer", "WA"),
    ("Time Limit Exceeded", "TLE"),
    ("Memory Limit Exceeded", "MLE"),
    ("Runtime Error", "RE"),
    ("Compilation Error", "CE"),
    ("Overall Unjudged", "UJ"),
    ("Judgement Failed", "JF"),
    ("Judging", "JD"),
    ("Waiting", "WT"),
]


def submit(s, cid, pid, code, lang):
    page_url = "%s/contest/%d/problem/%d" % (QOJ, cid, pid)
    r = get(s, page_url)
    if "/login" in r.url:
        raise QOJError("not logged in")
    m = re.search(r'name="_token"\s+value="([^"]+)"', r.text)
    if not m:
        raise QOJError("csrf token not found on problem page")
    token = m.group(1)
    data = {
        "_token": token,
        "answer_answer_language": lang,
        "answer_answer_upload_type": "editor",
        "answer_answer_editor": code,
        "submit-answer": "answer",
    }
    files = {"answer_answer_file": ("", b"", "application/octet-stream")}
    mp = CurlMime()
    for k, v in data.items():
        mp.addpart(name=k, data=v)
    if files:
        for k, v in files.items():
            mp.addpart(name=k, data=b"", filename="", content_type="application/octet-stream")
    _throttle()
    before = max_submission_id(s, cid)
    try:
        resp = s.post(page_url, multipart=mp, allow_redirects=False, timeout=90)
    finally:
        try:
            mp.close()
        except Exception:
            pass
    loc = resp.headers.get("location", "")
    if resp.status_code not in (200, 302):
        raise QOJError("submit failed: HTTP %s loc=%r body=%r"
                       % (resp.status_code, loc[:120], resp.text[:200]))
    mm = re.search(r"/submission/(\d+)", loc)
    if mm:
        return int(mm.group(1))
    sid = find_new_submission(s, cid, pid, after=before)
    if sid is None:
        raise QOJError("submit accepted (HTTP %s) but the new submission id was not found"
                       % resp.status_code)
    return sid


def max_submission_id(s, cid):
    """Highest submission id on the contest page, or 0 when it cannot be read."""
    r = get(s, "%s/contest/%d/submissions" % (QOJ, cid))
    ids = [int(x) for x in re.findall(r"/submission/(\d+)", r.text)]
    return max(ids) if ids else 0


def find_new_submission(s, cid, pid, after=0):
    """Newest submission newer than `after` that belongs to this problem.

    QOJ answers a plain form post with 302 and no Location id, and its listings
    lag a second or two behind, so one look was not enough: the previous code
    returned the newest id it could see, which could be an older submission or
    nothing at all (losing one of three quick submissions).
    """
    for attempt in range(6):
        if attempt:
            time.sleep(2)
        r = get(s, "%s/contest/%d/submissions" % (QOJ, cid))
        ids = sorted({int(x) for x in re.findall(r"/submission/(\d+)", r.text)})
        for sid in reversed([i for i in ids if i > after]):
            p = get(s, "%s/submission/%d" % (QOJ, sid))
            if p.status_code == 200 and ("#%d." % pid) in p.text:
                return sid
    return None


def status_details(s, sid):
    r = get(s, "%s/submission/%d?get=status-details" % (QOJ, sid))
    try:
        return r.json()
    except Exception:
        return None


SHORT_TO_LONG = {
    "AC": "Accepted", "WA": "Wrong Answer", "TLE": "Time Limit Exceeded",
    "MLE": "Memory Limit Exceeded", "RE": "Runtime Error",
    "CE": "Compilation Error", "OLE": "Output Limit Exceeded",
    "UKE": "Unknown Error", "JFE": "Judgement Failed",
    "PC": "Partially Correct", "PE": "Presentation Error",
}
PENDING_CODES = {"", "PD", "WAITING", "JUDGING", "QUEUED", "PENDING", "?"}


def parse_submission(html_text):
    """-> (short_code, score, full_score) from a /submission/<id> page."""
    if not html_text:
        return None, None, None
    m = re.search(
        r'class="uoj-score"[^>]*?data-full="([\d.]+)"[^>]*?data-score="(-?[\d.]+)"'
        r'[^>]*?>\s*([^<]*)<', html_text)
    if m:
        return norm_code(m.group(3), m.group(1), m.group(2)), m.group(2), m.group(1)
    if re.search(r'Compile Error|Compilation Error', html_text):
        return "CE", "0", None
    return None, None, None


def verdict_of(html_text):
    code, score, _full = parse_submission(html_text)
    if code is None:
        return "?", score
    return SHORT_TO_LONG.get(code.upper(), code), score


def poll(s, sid, cid=None, timeout=300, interval=5):
    """Wait for a verdict, preferring ONE list page per cycle (CF-friendly)."""
    t0 = time.time()
    last = None
    miss = 0
    while time.time() - t0 < timeout:
        vm = {}
        if cid:
            try:
                vm = verdict_map(s, cid)
                miss = 0
            except Exception:
                vm = {}
        if vm:
            got = vm.get(sid)
            if got and got[0]:
                code, score = got
                if code.upper() not in PENDING_CODES:
                    return SHORT_TO_LONG.get(code.upper(), code), score
                last = (SHORT_TO_LONG.get(code.upper(), code), score)
            time.sleep(interval)
            continue
        # fall back to the single submission page, but sparingly
        miss += 1
        if miss in (2, 4):
            try:
                r = get(s, "%s/submission/%d" % (QOJ, sid))
                code, score, _full = parse_submission(r.text)
                if code and code.upper() not in PENDING_CODES:
                    return SHORT_TO_LONG.get(code.upper(), code), score
            except Exception:
                pass
        if miss >= 6:
            try:
                s = session()
            except Exception:
                pass
            miss = 0
        time.sleep(interval)
    return last or ("TIMEOUT", None)


def submission_url(cid, sid):
    return "%s/contest/%d/submission/%d" % (QOJ, cid, sid)


# ------------------------------------------------------------- standings

def standings_table(s, alias):
    r = get(s, "%s/results/%s" % (QOJ, alias))
    if r.status_code != 200:
        _status_error(r, "fetch standings")
    return r.text


def standings_rows(html_text):
    """Parse the QOJ results table -> (header, rows)."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html_text, "html.parser")
    cands = soup.select("table.standings") or soup.select("table")
    if not cands:
        return [], []
    # QOJ sometimes emits a short wrapper table before the real scoreboard,
    # so always take the table with the most rows.
    table = max(cands, key=lambda t: len(t.find_all("tr")))
    trs = table.find_all("tr")
    if not trs:
        return [], []
    header = [c.get_text(" ", strip=True) for c in trs[0].find_all(["th", "td"])]
    rows = []
    for tr in trs[1:]:
        cells = [c.get_text(" ", strip=True) for c in tr.find_all("td")]
        if cells:
            rows.append(cells)
    return header, rows
