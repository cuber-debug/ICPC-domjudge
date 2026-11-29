#!/home/accuber/.qojenv/.venv/bin/python
"""Render the official (xcpcio) standings page and cache the table."""
import json
import os
import time

from playwright.sync_api import sync_playwright

CFG = "/etc/qojmirror/config.json"
OUT = "/var/lib/qojconsole/official.json"


def main():
    try:
        cfg = json.load(open(CFG))
    except Exception:
        return
    url = (cfg.get("official_url") or "").strip()
    if not url:
        return
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        pg = b.new_page()
        pg.goto(url, wait_until="domcontentloaded", timeout=60000)
        pg.wait_for_timeout(4000)
        # xcpcio 的表格按可视区域填充单元格：只抓一次会得到大量空行，
        # 所以边滚边抓，按行号合并，直到所有行都拿满列。
        collect = """() => {
            const t = document.querySelector('table');
            if (!t) return {head: [], rows: []};
            const head = Array.from(t.querySelectorAll('thead th')).map(e => e.innerText.trim());
            const rows = Array.from(t.querySelectorAll('tbody tr')).map(tr =>
                Array.from(tr.querySelectorAll('td')).map(td =>
                    (td.innerText || '').replace(/\\u00a0/g, ' ').trim()));
            return {head, rows};
        }"""
        best = {"head": [], "rows": []}
        for _ in range(400):
            cur = pg.evaluate(collect)
            if cur.get("head"):
                best["head"] = cur["head"]
            rows = cur.get("rows") or []
            if len(rows) > len(best["rows"]):
                best["rows"] = [list(r) for r in rows]
            else:
                for i, r in enumerate(rows):
                    if i < len(best["rows"]) and len(r) > len(best["rows"][i]):
                        best["rows"][i] = list(r)
            full = [r for r in best["rows"] if len(r) >= 18]
            if len(rows) and len(full) >= len(rows):
                break
            pg.mouse.wheel(0, 420)
            pg.wait_for_timeout(180)
        data = best
    if not data or not data.get("rows"):
        return
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"url": url, "fetched": int(time.time()),
                   "head": data["head"], "rows": data["rows"]}, f)
    os.replace(tmp, OUT)


if __name__ == "__main__":
    main()
