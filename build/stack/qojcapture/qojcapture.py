#!/home/accuber/.qojenv/.venv/bin/python
"""Watch /tmp/qojcap.req and capture QOJ credentials from a real login in the guest browser.

Flow:
  1. a request file /tmp/qojcap.req appears: {"id": "<token>"}
  2. open https://qoj.ac/login in the already-running Chrome (CDP :9222)
  3. inject a capture-phase submit hook that stashes (username, password) in localStorage
  4. wait for the navigation that follows the submit
  5. read localStorage, report success/failure to /tmp/qojcap.res.<id>.json
"""
import asyncio
import glob
import json
import os
import subprocess
import time
import urllib.request

CAPDIR = "/home/accuber/.qoj/cap"
REQ = CAPDIR + "/req.json"
CDP = "http://127.0.0.1:9222"
PLAYWRIGHT_CACHE = "/home/accuber/.cache/ms-playwright"
PROFILE = "/home/accuber/.qoj/profile"


def chrome_binary():
    """Find the Playwright-managed Chromium revision installed at first boot."""
    candidates = sorted(glob.glob(PLAYWRIGHT_CACHE + "/chromium-*/chrome-linux*/chrome"))
    return candidates[-1] if candidates else None


def chrome_windows():
    """number of visible chrome windows (Chrome for Testing reports WM_CLASS Chromium-browser)"""
    try:
        out = subprocess.run(
            ["xdotool", "search", "--onlyvisible", "--class",
             "Chromium-browser|chrome|Chromium"],
            capture_output=True, text=True, timeout=10,
            env={**os.environ, "DISPLAY": ":0", "XAUTHORITY": "/run/user/1000/gdm/Xauthority"},
        )
        return len([x for x in out.stdout.split() if x.strip()])
    except Exception:  # noqa: BLE001
        return 0


def cdp_alive():
    try:
        with urllib.request.urlopen(CDP + "/json/version", timeout=2) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


def kill_chrome():
    """Kill every Playwright Chromium process we own for a clean capture window."""
    subprocess.run(["pkill", "-f", "ms-playwright/chromium-"], check=False)
    subprocess.run(["pkill", "-f", "chrome_crashpad_handler"], check=False)
    time.sleep(1.5)


def ensure_chrome(force=False):
    chrome = chrome_binary()
    if not chrome:
        return False
    # A chrome left over without the debugging port makes CDP impossible and
    # shows up as "window closed" for the user. Kill it and start a clean one.
    if not cdp_alive() and subprocess.run(["pgrep", "-f", "ms-playwright/chromium-"],
                                          capture_output=True).returncode == 0:
        kill_chrome()
        time.sleep(1.2)
        force = True
    """Make sure a debuggable Chrome window is up. force=True always relaunches (one window, no ghosts)."""
    if force:
        kill_chrome()
    elif cdp_alive():
        return True
    try:
        lock = os.path.join(PROFILE, "SingletonLock")
        if os.path.exists(lock):
            os.remove(lock)
    except OSError:
        pass
    env = dict(os.environ, DISPLAY=":0", XAUTHORITY="/run/user/1000/gdm/Xauthority")
    try:
        log = open("/tmp/qojcap-chrome.log", "ab", buffering=0)
        subprocess.Popen(
            [chrome, "--user-data-dir=" + PROFILE, "--remote-debugging-port=9222",
             "--no-first-run", "--no-default-browser-check", "--no-sandbox",
             "--disable-blink-features=AutomationControlled",
             "--window-size=1440,900", "about:blank"],
            stdout=log, stderr=log,
            env=env, start_new_session=True)
    except Exception:  # noqa: BLE001
        return False
    for _ in range(180):
        time.sleep(1)
        if cdp_alive():
            return True
    return False

HOOK = r"""
(function () {
  if (window.__qojcapHooked) { return; }
  window.__qojcapHooked = true;
  document.addEventListener('submit', function (e) {
    try {
      var f = e.target;
      var u = f.querySelector ? f.querySelector('input[name="username"]') : null;
      var p = f.querySelector ? f.querySelector('input[name="password"]') : null;
      if (u && p && u.value && p.value) {
        localStorage.setItem('__qojcap', JSON.stringify({ u: u.value, p: p.value, t: Date.now() }));
      }
    } catch (err) {}
  }, true);
})();
"""


def write_res(rid, payload):
    path = CAPDIR + "/res.%s.json" % rid
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
    os.replace(tmp, path)


async def capture(rid):
    from playwright.async_api import async_playwright
    if not ensure_chrome(force=False):
        return {"ok": False, "error": "启动浏览器失败（CDP 9222 连不上），请重试。"}
    async with async_playwright() as pw:
        browser = await pw.chromium.connect_over_cdp(CDP, timeout=15000)
        ctx = browser.contexts[0]
        if not ctx.pages:
            # browser exists but has no window at all: relaunch it once, this is the only
            # case where we are allowed to replace it (the user cannot be watching it)
            kill_chrome()
            await asyncio.sleep(1)
            if not ensure_chrome(force=False):
                return {"ok": False, "error": "启动浏览器失败，请重试。"}
            browser = await pw.chromium.connect_over_cdp(CDP, timeout=15000)
            ctx = browser.contexts[0]
        await ctx.add_init_script(HOOK)
        page = None
        created = False
        for pg in list(ctx.pages):
            try:
                if "qoj.ac" in pg.url:
                    page = pg
                    break
            except Exception:  # noqa: BLE001
                pass
        if page is None:
            # never navigate the tab the user is working in: open ONE extra tab in the same window
            try:
                page = await ctx.new_page()
                created = True
            except Exception:  # noqa: BLE001  (window closed by the user: never reopen it)
                return {"ok": False, "status": "closed", "had_session": False}
        # force the login page to be logged OUT: keep cf_clearance (so Cloudflare does not
        # challenge again) but drop the QOJ session cookies, otherwise logging in as another
        # account silently keeps the old one and the capture ends with had_session=true.
        for _name in ("__Host-UOJSESSID", "__Host-UOJREMEMBER",
                      "uoj_username", "uoj_remember_token"):
            try:
                await ctx.clear_cookies(name=_name)
            except Exception:  # noqa: BLE001
                pass
        try:
            await page.goto("https://qoj.ac/login", wait_until="domcontentloaded", timeout=60000)
            await page.evaluate("localStorage.removeItem('__qojcap')")
        except Exception as e:  # noqa: BLE001
            if created:
                await page.close()
            return {"ok": False, "error": "打开 qoj.ac/login 失败：%s" % e}

        # tell the console the window is really on screen (it shows a countdown until then)
        try:
            with open(CAPDIR + "/ready.%s" % rid, "w", encoding="utf-8") as f:
                f.write(str(int(time.time())))
        except OSError:
            pass

        # a running session is not an error: the user is expected to log out and log in again
        had_session = "/login" not in page.url

        deadline = time.time() + 900  # 15 minutes to log out + log in
        creds = None
        typed = None      # last thing seen in the login form, survives navigation
        closed = False
        while time.time() < deadline:
            await asyncio.sleep(1.5)
            if page.is_closed() or not cdp_alive():
                closed = True
                break
            try:
                raw = await page.evaluate("localStorage.getItem('__qojcap')")
            except Exception:  # noqa: BLE001  (navigation in flight or window gone)
                if page.is_closed() or not cdp_alive():
                    closed = True
                    break
                raw = None
            if raw:
                try:
                    creds = json.loads(raw)
                except Exception:  # noqa: BLE001
                    creds = None
                if creds:
                    break
            # Fallback for pages that submit without a submit event (JS fetch, an
            # injected button, a QOJ template change): remember whatever the user
            # has typed into the login form.  The value is kept even after the page
            # navigates away, so a rejected login still yields a usable answer
            # ("account or password is wrong") instead of "did not capture anything".
            try:
                seen = await page.evaluate(
                    "(() => {const u=document.querySelector('input[name=username]');"
                    "const p=document.querySelector('input[name=password]');"
                    "return (u&&p&&u.value&&p.value)?JSON.stringify({u:u.value,p:p.value}):null;})()")
            except Exception:  # noqa: BLE001
                seen = None
            if seen:
                try:
                    typed = json.loads(seen)
                except Exception:  # noqa: BLE001
                    typed = None

        if not creds and typed:
            creds = typed
        if not creds:
            return {"ok": False, "status": "closed" if closed else "timeout",
                    "had_session": had_session,
                    "error": ("登录窗口被关掉了，没有捕获到登录。再点一次按钮，"
                              "在窗口里输入账号密码并点 Submit 即可。")}

        # The Submit navigates away from /login the moment QOJ accepts the form, so
        # there is no reason to sit here for half a minute; closing the window right
        # after logging in is a normal thing to do and must not lose the capture.
        for _ in range(8):
            await asyncio.sleep(0.5)
            try:
                if "/login" not in page.url:
                    break
            except Exception:  # noqa: BLE001  (window closed immediately after login)
                break

        try:
            url = page.url
        except Exception:  # noqa: BLE001
            url = "https://qoj.ac/"

        ok = "/login" not in url
        res = {"ok": ok, "username": creds.get("u", ""), "password": creds.get("p", ""), "url": url}
        if not ok:
            res["error"] = ("QOJ 拒绝了这次登录（账号或密码不对，或需要先过 Cloudflare 验证）。"
                            "已捕获到你输入的账号，改好密码后再点一次按钮。")
        if ok:
            # the freshly logged-in session becomes the one every service uses
            try:
                raw = await ctx.cookies("https://qoj.ac")
            except Exception:  # noqa: BLE001
                raw = []
            # QOJ has changed its session-cookie names more than once.  These
            # are cookies returned specifically for qoj.ac, so preserve every
            # non-empty one instead of rejecting an otherwise authenticated
            # login just because it is not a legacy __Host-UOJ* name.
            keep = [{"name": c["name"], "value": c["value"]} for c in raw
                    if c.get("name") and c.get("value")]
            if keep:
                path = os.path.join(os.path.expanduser("~"), ".qoj", "cookies.json")
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(keep, f)
                os.chmod(path, 0o600)
                res["cookies"] = len(keep)
                if not any(c["name"] == "__Host-UOJREMEMBER" for c in keep):
                    res["warn"] = "已保存当前会话 cookie；QOJ 未提供长期 cookie，之后可能需要重新绑定。"
            else:
                res["ok"] = False
                res["error"] = "QOJ 登录页已跳转，但浏览器没有返回可用 cookie；请关闭登录窗口后重试。"
        else:
            res["error"] = "QOJ 登录失败（账号或密码不对）。"
        try:
            await page.evaluate("localStorage.removeItem('__qojcap')")
        except Exception:  # noqa: BLE001
            pass
        # Finish the handshake by ourselves: the console reloads the moment res.json
        # appears, so leaving the login tab behind would only confuse the next bind.
        try:
            if created or "qoj.ac" in url:
                await page.close()
        except Exception:  # noqa: BLE001
            pass
        res["auto"] = True
        return res


async def close_qoj_tabs():
    """close the qoj.ac tabs (and the browser when they were the only pages)"""
    from playwright.async_api import async_playwright
    if not cdp_alive():
        return False
    try:
        async with async_playwright() as pw:
            b = await pw.chromium.connect_over_cdp(CDP, timeout=10000)
            ctx = b.contexts[0]
            closed = 0
            for pg in list(ctx.pages):
                try:
                    if "qoj.ac" in pg.url:
                        await pg.close()
                        closed += 1
                except Exception:  # noqa: BLE001
                    pass
            rest = []
            for pg in list(ctx.pages):
                try:
                    rest.append(pg.url or "")
                except Exception:  # noqa: BLE001
                    pass
            # only blank pages left? that was our capture window, close the browser too
            if all((u == "" or u.startswith("about:")) for u in rest):
                try:
                    await b.close()
                except Exception:  # noqa: BLE001
                    pass
                closed += 1
            return closed > 0
    except Exception as e:  # noqa: BLE001
        print("close_qoj_tabs failed:", e, flush=True)
        return False


def ensuredir():
    os.makedirs(CAPDIR, mode=0o775, exist_ok=True)


def main():
    ensuredir()
    # a request left over from before a restart must never open a window on its own
    try:
        os.remove(REQ)
    except OSError:
        pass
    import glob
    for f in glob.glob(CAPDIR + "/ready.*"):
        try:
            os.remove(f)
        except OSError:
            pass
    print("qojcapture ready (chrome is started on demand)", flush=True)
    while True:
        if os.path.exists(CAPDIR + "/kill"):
            try:
                os.remove(CAPDIR + "/kill")
            except OSError:
                pass
            try:
                ok = asyncio.run(asyncio.wait_for(close_qoj_tabs(), timeout=30))
                print("close request ->", ok, flush=True)
            except Exception as e:  # noqa: BLE001
                print("close request failed:", e, flush=True)
        if os.path.exists(REQ):
            try:
                with open(REQ, encoding="utf-8") as f:
                    rid = (json.load(f) or {}).get("id") or str(int(time.time()))
            except Exception:  # noqa: BLE001
                rid = str(int(time.time()))
            try:
                os.remove(REQ)
            except OSError:
                pass
            if os.path.exists(CAPDIR + "/res.%s.json" % rid):
                # already served once: never serve the same click twice
                print("skip duplicate request", rid, flush=True)
                continue
            try:
                age = time.time() - os.path.getmtime(REQ)
            except OSError:
                age = 0
            if age > 120:
                # a click is only meaningful while the console is still polling for it
                print("skip stale request", rid, "age", int(age), flush=True)
                continue
            try:
                res = asyncio.run(asyncio.wait_for(capture(rid), timeout=1200))
            except asyncio.TimeoutError:
                res = {"ok": False, "status": "timeout"}
            except Exception as e:  # noqa: BLE001
                res = {"ok": False, "error": str(e)}
            write_res(rid, res)
        time.sleep(1)


if __name__ == "__main__":
    import sys
    if len(sys.argv) >= 2 and sys.argv[1] == "--close":
        ensuredir()
        try:
            _ok = asyncio.run(asyncio.wait_for(close_qoj_tabs(), timeout=30))
        except Exception as _e:  # noqa: BLE001
            _ok = False
        print("closed", _ok, flush=True)
        sys.exit(0)
    if len(sys.argv) >= 3 and sys.argv[1] == "--once":
        # one short-lived process per click: it can never reopen anything by itself
        ensuredir()
        _rid = sys.argv[2]
        if os.path.exists(CAPDIR + "/res.%s.json" % _rid):
            sys.exit(0)
        try:
            _res = asyncio.run(asyncio.wait_for(capture(_rid), timeout=1200))
        except asyncio.TimeoutError:
            _res = {"ok": False, "status": "timeout"}
        except Exception as _e:  # noqa: BLE001
            _res = {"ok": False, "error": str(_e)}
        write_res(_rid, _res)
        sys.exit(0)
    main()
