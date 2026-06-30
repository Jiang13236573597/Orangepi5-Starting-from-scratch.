#!/usr/bin/env bash
# Build the RK3588 app-layer simulation Docker image from the built rootfs.
#
#   ./build.sh            # source rootfs from the opi5-state volume (default)
#   ./build.sh bundle     # source rootfs from output/orangepi5-update.raucb
#
# Produces:  rk3588-sim:base   (raw imported rootfs)
#            rk3588-sim:latest (with simulation tweaks)
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$DIR/.." && pwd)"
BUILDER="opi5-build"
VOLUME="opi5-state"
SRC="${1:-volume}"

docker image inspect "$BUILDER" >/dev/null 2>&1 \
  || { echo "[x] builder image '$BUILDER' missing — build docker/ first"; exit 1; }

import_from_volume() {
  docker volume inspect "$VOLUME" >/dev/null 2>&1 \
    || { echo "[x] volume '$VOLUME' not found — run the rootfs phase (P3) first"; exit 1; }
  echo "[*] Streaming $VOLUME:/state/rootfs -> docker import"
  docker run --rm -v "$VOLUME":/state "$BUILDER" \
      tar --numeric-owner --xattrs -C /state/rootfs -c . \
    | docker import -c 'CMD ["/bin/bash"]' - rk3588-sim:base
}

import_from_bundle() {
  local b="$ROOT_DIR/output/orangepi5-update.raucb"
  [ -f "$b" ] || { echo "[x] bundle not found: $b — run P5 first"; exit 1; }
  echo "[*] Extracting rootfs.tar from $(basename "$b") -> docker import"
  docker run --rm -v "$ROOT_DIR/output":/out "$BUILDER" bash -lc '
      tmp="$(mktemp -d)"; unsquashfs -q -n -d "$tmp/x" /out/orangepi5-update.raucb >/dev/null
      cat "$tmp/x/rootfs.tar"' \
    | docker import -c 'CMD ["/bin/bash"]' - rk3588-sim:base
}

case "$SRC" in
  volume)          import_from_volume ;;
  bundle|--bundle) import_from_bundle ;;
  *) echo "usage: $0 [volume|bundle]"; exit 1 ;;
esac

echo "[*] Applying simulation tweaks -> rk3588-sim:latest"
docker build -t rk3588-sim:latest "$DIR"

echo "[+] Done."
docker images rk3588-sim
echo "    Run a debug shell:  $DIR/run.sh"
echo "    Full systemd init:  $DIR/run.sh --systemd"
