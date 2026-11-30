import os
import json, io, zipfile, urllib.request as u, os, sys

T = os.environ["GH_TOKEN"]  # never hardcode
H = {"Authorization": f"Bearer {T}", "Accept": "application/vnd.github+json",
     "User-Agent": "icpc-local"}
REPO = "cuber-debug/ICPC-domjudge"
API = f"https://api.github.com/repos/{REPO}"


def call(url, method="GET", data=None, raw=False, ctype="application/json"):
    hdr = dict(H)
    if data is not None and ctype:
        hdr["Content-Type"] = ctype
    req = u.Request(url, data=data, headers=hdr, method=method)
    with u.urlopen(req, timeout=180) as r:
        body = r.read()
    return body if raw else json.loads(body)


# 1) download the installer artifact (signed redirect must NOT carry the token)
arts = call(f"{API}/actions/runs/46354588057/artifacts")["artifacts"]
inst = [a for a in arts if a["name"] == "installer"][0]
req = u.Request(inst["archive_download_url"], headers={"User-Agent": "icpc"})
opener = u.build_opener()
opener.addheaders = [("User-Agent", "icpc")]
with opener.open(req, timeout=300) as r:
    blob = r.read()
zf = zipfile.ZipFile(io.BytesIO(blob))
name = [n for n in zf.namelist() if n.endswith(".exe")][0]
exe = zf.read(name)
open("ICPC-Local-Setup.exe", "wb").write(exe)
print("installer", len(exe), "bytes")

# 2) the heavy assets already live on v0.0.14 - reuse their public URLs
old = call(f"{API}/releases/tags/v0.0.14")
assets = {a["name"]: a["browser_download_url"] for a in old["assets"]}
parts = sorted(n for n in assets if n.startswith("icpc.qcow2."))
manifest = {
    "parts": parts,
    "assets": {n: {"url": assets[n]} for n in parts + ["vmlinuz", "initrd.img"]},
    "qemu": {"url": "https://qemu.weilnetz.de/w64/qemu-setup.exe"},
}
open("release.json", "w").write(json.dumps(manifest, indent=2))
print("parts", parts)

# 3) publish v0.0.16 with the installer + manifest
rel = call(f"{API}/releases", "POST", json.dumps({
    "tag_name": "v0.0.16",
    "name": "ICPC Local v0.0.16 - one-file installer",
    "prerelease": True,
    "body": "下载 `ICPC-Local-Setup.exe` 一个文件即可：自动拉取镜像分卷、内核与 QEMU。",
}).encode())
up = rel["upload_url"].split("{")[0]
for path, ctype in (("ICPC-Local-Setup.exe", "application/octet-stream"),
                    ("release.json", "application/json")):
    data = open(path, "rb").read()
    call(f"{up}?name={path}", "POST", data, raw=True, ctype=ctype)
    print("uploaded", path)
print("release", rel["html_url"])
