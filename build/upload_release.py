#!/usr/bin/env python3
"""Download the CI artifacts and upload them as release assets (runs in background)."""
import json
import os
import sys
import time
import zipfile
import urllib.request

TOK = os.environ["GH_TOKEN"]
REPO = "cuber-debug/ICPC-domjudge"
RUN = "46342553273"
REL = "462867263"
HDR = {"Authorization": "Bearer " + TOK, "Accept": "application/vnd.github+json"}


def api(url):
    return json.load(urllib.request.urlopen(urllib.request.Request(url, headers=HDR), timeout=120))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def dl(url, path):
    # github answers with a 302 to signed blob storage; that URL must be fetched
    # WITHOUT our Authorization header, otherwise the blob store replies 415.
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        opener.open(urllib.request.Request(url, headers=HDR), timeout=120)
        raise RuntimeError("expected a redirect for " + url)
    except urllib.error.HTTPError as e:
        if e.code not in (301, 302, 303, 307):
            raise
        signed = e.headers["Location"]
    with urllib.request.urlopen(urllib.request.Request(signed), timeout=1800) as r, open(path, "wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
    return os.path.getsize(path)


def existing():
    url = "https://api.github.com/repos/%s/releases/%s/assets?per_page=100" % (REPO, REL)
    return {a["name"]: a for a in api(url)}


def upload(path, name, ctype="application/octet-stream"):
    have = existing()
    if name in have:
        print("skip %s (already uploaded, %d bytes)" % (name, have[name]["size"]), flush=True)
        return
    url = "https://uploads.github.com/repos/%s/releases/%s/assets?name=%s" % (REPO, REL, name)
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        req = urllib.request.Request(url, data=f.read(), method="POST",
                                     headers={**HDR, "Content-Type": ctype})
        r = json.load(urllib.request.urlopen(req, timeout=1800))
    print("uploaded %s (%.1f MB) -> %s" % (name, size / 1e6, r["browser_download_url"]), flush=True)


def main():
    arts = {a["name"]: a for a in api("https://api.github.com/repos/%s/actions/runs/%s/artifacts" % (REPO, RUN))["artifacts"]}
    print("artifacts:", {k: v["size_in_bytes"] for k, v in arts.items()}, flush=True)

    for name in ("launcher", "image"):
        p = "/tmp/%s.zip" % name
        if not os.path.exists(p):
            n = dl(arts[name]["archive_download_url"], p)
            print("downloaded %s %.1f MB" % (name, n / 1e6), flush=True)
        with zipfile.ZipFile(p) as z:
            z.extractall("/tmp/art_" + name)
        print("extracted", name, flush=True)

    # release assets: launcher exe, split image volumes, kernel, sums
    for root, _, files in os.walk("/tmp/art_launcher"):
        for f in files:
            fp = os.path.join(root, f)
            if f.endswith(".exe"):
                upload(fp, "launcher.exe", "application/octet-stream")

    for root, _, files in os.walk("/tmp/art_image"):
        for f in sorted(files):
            fp = os.path.join(root, f)
            upload(fp, f)
    print("ALL DONE", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        print("FAILED:", repr(e), flush=True)
        sys.exit(1)
