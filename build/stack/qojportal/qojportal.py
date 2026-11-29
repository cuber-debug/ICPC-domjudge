#!/home/accuber/.qojenv/.venv/bin/python
"""QOJ contest portal: problem statements (PDF), one-click submit, live verdicts,
local standings mirrored from QOJ.  Runs on :8080."""
import html
import json
import os
import re
import threading
import time

from flask import Flask, jsonify, redirect, request, send_file, send_from_directory
from bs4 import BeautifulSoup

import qojapi as Q

def _ws_from_cfg():
    try:
        import json
        with open("/etc/qojmirror/config.json") as f:
            cid = json.load(f).get("qoj_cid")
        if cid:
            return os.path.join(os.path.expanduser("~"), "icpc", "c%s" % cid)
    except Exception:
        pass
    return os.path.join(os.path.expanduser("~"), "icpc")


WS = os.environ.get("QOJ_WS") or _ws_from_cfg()
PORT = int(os.environ.get("QOJ_PORT", "8080"))

app = Flask(__name__)

_lock = threading.Lock()
_cache = {"standings": (0, None)}
_session = {"s": None}


def sess():
    if _session["s"] is None:
        _session["s"] = Q.session()
    return _session["s"]


def load_cfg():
    with open(os.path.join(WS, "contest.json")) as f:
        return json.load(f)


def rel_time(start_iso):
    try:
        import datetime as dt
        t0 = dt.datetime.fromisoformat(start_iso)
        if t0.tzinfo is None:
            t0 = t0.astimezone()
        now = dt.datetime.now(t0.tzinfo)
        d = int((now - t0).total_seconds())
        sign = "-" if d < 0 else ""
        d = abs(d)
        return "%s%02d:%02d:%02d" % (sign, d // 3600, (d % 3600) // 60, d % 60)
    except Exception:
        return "--:--:--"


CSS = """
:root{--bg:#0f1115;--card:#171a21;--fg:#e8eaed;--mut:#98a0ae;--acc:#4c8dff;--ok:#2ecc71;--bad:#ff5d5d}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.5 -apple-system,"Segoe UI",Roboto,"Noto Sans CJK SC",sans-serif}
header{display:flex;align-items:center;gap:16px;padding:14px 22px;background:#12151b;border-bottom:1px solid #232833}
header h1{font-size:16px;margin:0;font-weight:600}
header .tm{margin-left:auto;font-variant-numeric:tabular-nums;color:var(--acc);font-weight:600}
nav a{color:var(--mut);text-decoration:none;margin-right:14px}
nav a.on,nav a:hover{color:var(--fg)}
main{padding:20px 22px;max-width:1180px;margin:0 auto}
table{width:100%;border-collapse:collapse;background:var(--card);border-radius:8px;overflow:hidden}
th,td{padding:9px 12px;text-align:left;border-bottom:1px solid #232833}
th{color:var(--mut);font-weight:500;font-size:12px;text-transform:uppercase;letter-spacing:.04em}
tr:last-child td{border-bottom:0}
a{color:var(--acc)}
.badge{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;font-weight:600}
.AC{background:rgba(46,204,113,.15);color:var(--ok)}
.WA,.RE,.TLE,.MLE,.CE,.OLE{background:rgba(255,93,93,.14);color:var(--bad)}
.pend{background:rgba(76,141,255,.15);color:var(--acc)}
form{background:var(--card);padding:16px;border-radius:8px}
select,textarea,input{background:#0e1117;color:var(--fg);border:1px solid #2a303c;border-radius:6px;padding:8px;font:inherit}
textarea{width:100%;min-height:320px;font-family:"JetBrains Mono",Consolas,monospace;font-size:13px}
button{background:var(--acc);color:#fff;border:0;border-radius:6px;padding:9px 18px;font:inherit;font-weight:600;cursor:pointer}
button:disabled{opacity:.5;cursor:default}
.mut{color:var(--mut)}
.row{display:flex;gap:12px;align-items:center;margin-bottom:12px;flex-wrap:wrap}
iframe{width:100%;height:78vh;border:0;border-radius:8px;background:#fff}
"""

PAGE = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>%(title)s</title><style>%(css)s</style></head><body>
<header><h1>%(contest)s</h1><nav>%(nav)s</nav><div class="tm" id="clock">%(clock)s</div></header>
<main>%(body)s</main>
<script>
function tick(){var e=document.getElementById('clock');if(!e)return;
var t=e.dataset.t;if(!t)return;var p=t.split(':').map(Number);
var s=p[0]*3600+p[1]*60+p[2]+1;var h=Math.floor(s/3600),m=Math.floor((s%%3600)/60);
e.textContent=(s<0?'-':'')+String(Math.abs(h)).padStart(2,'0')+':'+String(m).padStart(2,'0')+':'+String(Math.abs(s%%60)).padStart(2,'0');}
setInterval(tick,1000);
</script></body></html>"""


def render(title, body, active=""):
    cfg = load_cfg()
    nav = "".join(
        '<a href="%s" class="%s">%s</a>' % (href, "on" if active == key else "", label)
        for key, href, label in [
            ("problems", "/", "题目"),
            ("submit", "/submit", "提交"),
            ("subs", "/submissions", "我的提交"),
            ("board", "/standings", "排名"),
            ("dj", "http://localhost/team", "DOMjudge"),
        ])
    clock = rel_time(cfg.get("start_time") or "")
    return PAGE % {"title": title, "css": CSS, "contest": html.escape(cfg.get("name", "Contest")),
                   "nav": nav, "body": body, "clock": clock}


@app.route("/")
def index():
    cfg = load_cfg()
    rows = []
    for p in cfg["problems"]:
        rows.append(
            '<tr><td><b>%s</b></td><td>%s</td><td><a href="/problem/%s" target="_blank">PDF</a></td>'
            '<td><a href="/submit?p=%s">提交</a></td></tr>'
            % (p["letter"], html.escape(p["title"]), p["letter"], p["letter"]))
    body = ("<p class='mut'>QOJ contest <a href='%s' target='_blank'>%s</a> · 本地 PDF 题面 · 提交直接判在 QOJ 上</p>"
            "<table><tr><th>题号</th><th>题目</th><th>题面</th><th></th></tr>%s</table>"
            % (cfg.get("url", ""), cfg.get("alias", ""), "".join(rows)))
    return render(cfg.get("name", "Contest"), body, "problems")


@app.route("/problem/<letter>")
def problem(letter):
    cfg = load_cfg()
    p = next((x for x in cfg["problems"] if x["letter"] == letter.upper()), None)
    if not p:
        return "no such problem", 404
    path = os.path.join(WS, "statements", "%s.pdf" % p["letter"])
    if not os.path.exists(path):
        return "pdf missing", 404
    body = ("<div class='row'><b>%s. %s</b><span class='mut'>time/memory 见 PDF</span>"
            "<a style='margin-left:auto' href='/submit?p=%s'>用这道题提交 →</a></div>"
            "<iframe src='/pdf/%s'></iframe>" % (p["letter"], html.escape(p["title"]), p["letter"], p["letter"]))
    return render("%s. %s" % (p["letter"], p["title"]), body)


@app.route("/pdf/<letter>")
def pdf(letter):
    path = os.path.join(WS, "statements", "%s.pdf" % letter.upper())
    if not os.path.exists(path):
        return "not found", 404
    return send_file(path, mimetype="application/pdf")


LANGUAGES = [
    ("C++17", "C++17"), ("C++20", "C++20"), ("C++14", "C++14"), ("C++11", "C++11"),
    ("C99", "C99"), ("C11", "C11"), ("Python3", "Python3"), ("PyPy3", "PyPy3"),
    ("Java17", "Java 17"), ("Rust", "Rust"), ("Go", "Go"), ("Pascal", "Pascal"),
]


@app.route("/submit", methods=["GET"])
def submit_form():
    cfg = load_cfg()
    preselect = request.args.get("p", "A").upper()
    opts = "".join("<option value='%s'%s>%s. %s</option>"
                   % (p["letter"], " selected" if p["letter"] == preselect else "",
                      p["letter"], html.escape(p["title"])) for p in cfg["problems"])
    langs = "".join("<option value='%s'>%s</option>" % (v, l) for v, l in LANGUAGES)
    body = """
<form id="f">
 <div class="row"><select name="problem" id="problem">%s</select>
 <select name="language" id="language">%s</select>
 <button id="go" type="submit">提交到 QOJ</button>
 <span id="msg" class="mut"></span></div>
 <textarea id="code" spellcheck="false" placeholder="// 在这里粘贴代码，或从 VSCode 里 Cmd/Ctrl+A 复制过来"></textarea>
</form>
<div id="res" style="margin-top:14px"></div>
<script>
const f=document.getElementById('f');
f.addEventListener('submit',async e=>{e.preventDefault();
 const go=document.getElementById('go');go.disabled=true;
 document.getElementById('msg').textContent='提交中…';
 document.getElementById('res').innerHTML='';
 try{
  const r=await fetch('/api/submit',{method:'POST',headers:{'Content-Type':'application/json'},
   body:JSON.stringify({problem:document.getElementById('problem').value,
    language:document.getElementById('language').value,
    code:document.getElementById('code').value})});
  const j=await r.json();
  if(j.error){document.getElementById('msg').textContent=j.error;go.disabled=false;return;}
  document.getElementById('msg').innerHTML='已提交 <a href="'+j.url+'" target="_blank">#'+j.sid+'</a>，等待判题…';
  poll(j.sid);
 }catch(err){document.getElementById('msg').textContent='失败: '+err;go.disabled=false;}
});
async function poll(sid){
 for(let i=0;i<400;i++){
  const r=await fetch('/api/verdict/'+sid);const j=await r.json();
  if(j.pending){document.getElementById('msg').innerHTML='已提交 <a href="'+j.url+'" target="_blank">#'+sid+'</a>，判题中… ('+(j.code||'')+')';
   await new Promise(z=>setTimeout(z,3000));continue;}
  document.getElementById('res').innerHTML='<div class="badge '+j.code+'">'+j.verdict+'</div> <span class="mut">score='+j.score+'</span>';
  document.getElementById('msg').innerHTML='已提交 <a href="'+j.url+'" target="_blank">#'+sid+'</a>';
  document.getElementById('go').disabled=false;return;
 }
 document.getElementById('msg').textContent='超时，去 QOJ 看结果';
 document.getElementById('go').disabled=false;
}
</script>""" % (opts, langs)
    return render("提交", body, "submit")


@app.route("/api/submit", methods=["POST"])
def api_submit():
    d = request.get_json(force=True)
    cfg = load_cfg()
    letter = (d.get("problem") or "A").upper()
    p = next((x for x in cfg["problems"] if x["letter"] == letter), None)
    if not p:
        return jsonify(error="no such problem")
    code = d.get("code") or ""
    if not code.strip():
        return jsonify(error="代码为空")
    try:
        sid = Q.submit(sess(), cfg["cid"], p["pid"], code,
                       Q.norm_lang(d.get("language") or "C++17"))
    except Exception as e:
        return jsonify(error="提交失败: %s" % e)
    with _lock:
        with open(os.path.join(WS, "submissions.jsonl"), "a") as f:
            f.write(json.dumps({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "sid": sid,
                                "problem": letter, "language": d.get("language"),
                                "source": "portal"}) + "\n")
    return jsonify(sid=sid, url="https://qoj.ac/contest/%d/submission/%d" % (cfg["cid"], sid))


@app.route("/api/verdict/<int:sid>")
def api_verdict(sid):
    cfg = load_cfg()
    url = "https://qoj.ac/contest/%d/submission/%d" % (cfg["cid"], sid)
    now = time.time()
    ts, m = _cache.get("vmap", (0, {}))
    if now - ts > 5 or sid not in m:
        try:
            m = Q.verdict_map(sess(), cfg["cid"])
            _cache["vmap"] = (now, m)
        except Exception as e:
            if "challenge" in str(e).lower():
                _session["s"] = None
                Q._throttle()
            return jsonify(pending=True, code="", error=str(e), url=url)
    code, score = m.get(sid, (None, None))
    if code is None or code.upper() in Q.PENDING_CODES:
        return jsonify(pending=True, code=code or "", score=score, url=url)
    return jsonify(pending=False, code=code.upper(),
                   verdict=Q.SHORT_TO_LONG.get(code.upper(), code), score=score, url=url)


@app.route("/submissions")
def submissions():
    path = os.path.join(WS, "submissions.jsonl")
    cfg = load_cfg()
    vmap = {}
    now = time.time()
    ts, m = _cache.get("vmap", (0, {}))
    if now - ts > 15:
        try:
            m = Q.verdict_map(sess(), cfg["cid"])
            _cache["vmap"] = (now, m)
        except Exception:
            pass
    vmap = m or {}
    rows = []
    if os.path.exists(path):
        for line in open(path).read().splitlines()[-60:][::-1]:
            try:
                j = json.loads(line)
            except Exception:
                continue
            sid = j.get("sid")
            prob = j.get("problem") or j.get("letter") or "?"
            lang = j.get("language") or j.get("lang") or "?"
            when = j.get("time") or j.get("ts") or ""
            got = vmap.get(int(sid)) if sid else None
            if got and got[0]:
                code = got[0].upper()
                res = "<span class='badge %s'>%s</span>" % (code, Q.SHORT_TO_LONG.get(code, code))
            elif got is not None:
                res = "<span class='mut'>判题中…</span>"
            else:
                res = "<span class='mut'>—</span>"
            rows.append("<tr><td><a href='https://qoj.ac/contest/%d/submission/%s' target='_blank'>#%s</a></td>"
                        "<td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>"
                        % (cfg["cid"], sid, sid, html.escape(str(prob)),
                           html.escape(str(lang)), html.escape(str(when)), res))
    body = ("<table><tr><th>ID</th><th>题目</th><th>语言</th><th>时间</th><th>结果</th></tr>%s</table>"
            % ("".join(rows) or "<tr><td colspan=5 class='mut'>还没有提交</td></tr>"))
    return render("我的提交", body, "subs")


@app.route("/standings")
def standings():
    cfg = load_cfg()
    alias = cfg.get("alias") or ("QOJ%d" % cfg["cid"])
    ts, cached = _cache["standings"]
    if cached is None or time.time() - ts > 30:
        try:
            s = sess()
            r = Q.get(s, "%s/results/%s" % (Q.QOJ, alias))
            soup = BeautifulSoup(r.text, "html.parser")
            table = soup.find("table", class_="standings")
            out = []
            if table:
                heads = [th.get_text(" ", strip=True) for th in table.find_all("th")]
                for tr in table.find_all("tr"):
                    tds = tr.find_all("td")
                    if not tds:
                        continue
                    cells = [td.get_text(" ", strip=True) for td in tds]
                    user = cells[1] if len(cells) > 1 else ""
                    cls = " style='background:rgba(76,141,255,.10)'" if "accuber" in user else ""
                    out.append("<tr%s>%s</tr>" % (cls, "".join("<td>%s</td>" % html.escape(c) for c in cells)))
                cached = ("<table><tr>%s</tr>%s</table>"
                          % ("".join("<th>%s</th>" % html.escape(h) for h in heads), "".join(out)))
            else:
                cached = "<p class='mut'>榜单解析失败</p>"
            _cache["standings"] = (time.time(), cached)
        except Exception as e:
            cached = "<p class='mut'>取榜单失败: %s</p>" % html.escape(str(e))
    body = ("<p class='mut'>数据来自 <a href='https://qoj.ac/results/%s' target='_blank'>qoj.ac/results/%s</a>，30 秒缓存</p>%s"
            % (alias, alias, cached or ""))
    return render("排名", body, "board")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=PORT, threaded=True)
