#!/usr/bin/env python3
"""Generate the installer manifest from a release asset directory."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

REPO = "cuber-debug/ICPC-domjudge"
# Weilnetz retired the former stable alias `/w64/qemu-setup.exe` (it now returns
# an HTML 404 page).  Use the verified versioned installer URL instead.
QEMU_URL = "https://qemu.weilnetz.de/w64/qemu-w64-setup-20260811.exe"


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def main() -> int:
    if len(sys.argv) != 3:
        raise SystemExit("usage: make_release_manifest.py RELEASE_DIR TAG")
    release_dir = Path(sys.argv[1])
    tag = sys.argv[2]
    parts = sorted(path.name for path in release_dir.glob("icpc.qcow2.*"))
    required = parts + ["vmlinuz", "initrd.img"]
    missing = [name for name in required if not (release_dir / name).is_file()]
    if not parts or missing:
        raise SystemExit(f"missing release image assets: {', '.join(missing) or 'no qcow2 parts'}")

    base = f"https://github.com/{REPO}/releases/download/{tag}"
    manifest = {
        "version": tag,
        "parts": parts,
        "assets": {
            name: {"url": f"{base}/{name}", "sha256": digest(release_dir / name)}
            for name in required
        },
        "qemu": {"url": QEMU_URL},
    }
    output = release_dir / "release.json"
    output.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {output}: {len(parts)} image parts")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
