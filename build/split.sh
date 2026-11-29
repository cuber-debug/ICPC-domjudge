#!/usr/bin/env bash
# Split the qcow2 into <=1.9GB volumes for GitHub Releases and write a checksum.
set -euo pipefail
IMG=${1:-build/icpc.qcow2}
OUT=${2:-build/out}
mkdir -p "$OUT"
split -b 1900M -d -a 3 "$IMG" "$OUT/icpc.qcow2."
sha256sum "$OUT"/icpc.qcow2.* > "$OUT/SHA256SUMS"
ls -lh "$OUT"
