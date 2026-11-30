#!/usr/bin/env bash
# fetch the v0.0.14 release assets into D:/Domjudge, verify, and join the volumes
set -euo pipefail
DEST=${1:-/d/Domjudge}
BASE=https://github.com/cuber-debug/ICPC-domjudge/releases/download/v0.0.14
mkdir -p "$DEST"
cd "$DEST"

for f in SHA256SUMS icpc.qcow2.000 icpc.qcow2.001 vmlinuz initrd.img launcher.exe; do
  if [ -s "$f" ]; then echo "have $f ($(du -h "$f" | cut -f1))"; continue; fi
  echo "downloading $f ..."
  curl -fL --retry 3 --retry-delay 2 -o "$f.part" "$BASE/$f"
  mv "$f.part" "$f"
  echo "  done $f ($(du -h "$f" | cut -f1))"
done

echo "--- verify ---"
sha256sum -c SHA256SUMS

echo "--- join volumes ---"
if [ ! -s icpc.qcow2 ]; then
  cat icpc.qcow2.00* > icpc.qcow2
fi
ls -lh
echo "READY"
