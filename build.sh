#!/usr/bin/env bash
# Host launcher — single entry point for the whole workflow.
#
# Build (runs inside the opi5-build container, one unified docker param set):
#   ./build.sh                 # = ./build.sh all
#   ./build.sh all             # bootloader -> uboot -> kernel -> rootfs -> app -> image -> rauc
#   ./build.sh bootloader      # a single part
#   ./build.sh kernel rootfs   # several parts in order
#   ./build.sh env             # show resolved config
#
# Flash the built image to an SD card (host):
#   ./build.sh flash /dev/diskN   # macOS      (Linux: /dev/sdX)
#
# App-layer simulation (host docker):
#   ./build.sh sim build       # (re)build the sim image from the current rootfs
#   ./build.sh sim             # interactive shell        (alias: sim shell)
#   ./build.sh sim systemd     # full systemd init + live-output popup
#   ./build.sh sim popup       # open a log popup for the running sim
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IMAGE="opi5-build"
VOLUME="opi5-state"
IMG_XZ="${HERE}/output/orangepi5-ab.img.xz"
SIMDIR="${HERE}/rk3588_docker_simulation"

usage() {
  cat <<'EOF'
build.sh — single entry point (Orange Pi 5 / RK3588S)

Build (in container):
  ./build.sh [all]              bootloader -> uboot -> kernel -> rootfs -> app -> image -> rauc
  ./build.sh <part> [part...]   parts: bootloader uboot kernel rootfs app image rauc
  ./build.sh env                show resolved config

Flash image to SD card (host):
  ./build.sh flash /dev/diskN   macOS   |   /dev/sdX  Linux

App-layer simulation (host docker):
  ./build.sh sim build          rebuild sim image from current rootfs
  ./build.sh sim [shell]        interactive shell
  ./build.sh sim systemd        full systemd init + popup
  ./build.sh sim popup          log popup for the running sim

Container / cleanup (host):
  ./build.sh shell              interactive shell inside the opi5-build container
  ./build.sh clean [target]     targets: artifacts(default) cache output volume images all
EOF
}

do_flash() {
  local dev="${1:-}"
  [ -n "$dev" ] || { echo "usage: ./build.sh flash <device>   (macOS: /dev/diskN, Linux: /dev/sdX)"; exit 1; }
  [ -f "$IMG_XZ" ] || { echo "[x] image not found: $IMG_XZ  (run ./build.sh image first)"; exit 1; }
  [ -e "$dev" ] || { echo "[x] device not found: $dev"; exit 1; }
  command -v xz >/dev/null 2>&1 || { echo "[x] xz not found (brew install xz)"; exit 1; }

  local os; os="$(uname -s)"
  echo "[!] This will ERASE ${dev} and write $(basename "$IMG_XZ")."
  [ "$os" = "Darwin" ] && diskutil info "$dev" 2>/dev/null | grep -E "Device Node|Media Name|Disk Size" || true
  printf "    Type 'yes' to continue: "; read -r ans
  [ "$ans" = "yes" ] || { echo "aborted."; exit 1; }

  if [ "$os" = "Darwin" ]; then
    local raw; raw="$(printf '%s' "$dev" | sed 's#/dev/disk#/dev/rdisk#')"
    diskutil unmountDisk "$dev"
    echo "[*] writing with sudo dd (press Ctrl-T for progress) ..."
    xz -dc "$IMG_XZ" | sudo dd of="$raw" bs=4m
    sync; diskutil eject "$dev" || true
  else
    echo "[*] writing with sudo dd ..."
    for p in "${dev}"?*; do sudo umount "$p" 2>/dev/null || true; done
    xz -dc "$IMG_XZ" | sudo dd of="$dev" bs=4M conv=fsync status=progress
    sync
  fi
  echo "[+] flash done -> ${dev}"
}

do_sim() {
  [ -x "$SIMDIR/build.sh" ] && [ -x "$SIMDIR/run.sh" ] || { echo "[x] sim scripts missing under $SIMDIR"; exit 1; }
  local sub="${1:-shell}"
  if [ "$sub" = "build" ]; then shift; exec "$SIMDIR/build.sh" "$@"; fi
  docker image inspect rk3588-sim:latest >/dev/null 2>&1 || "$SIMDIR/build.sh"
  case "$sub" in
    shell)   exec "$SIMDIR/run.sh" ;;
    systemd) exec "$SIMDIR/run.sh" --systemd ;;
    popup)   exec "$SIMDIR/run.sh" --popup ;;
    *) echo "usage: ./build.sh sim [build|shell|systemd|popup]"; exit 1 ;;
  esac
}

confirm() {
  printf "[!] %s — type 'yes' to continue: " "$1"
  local a; read -r a
  [ "$a" = "yes" ] || { echo "aborted."; exit 1; }
}

do_shell() {
  command -v docker >/dev/null 2>&1 || { echo "[x] docker not found"; exit 1; }
  docker image inspect "$IMAGE"  >/dev/null 2>&1 || docker build -t "$IMAGE" "$HERE/build/docker"
  docker volume inspect "$VOLUME" >/dev/null 2>&1 || docker volume create "$VOLUME" >/dev/null
  echo "[*] entering ${IMAGE} (/work = project, /state = rootfs volume). Ctrl-D to exit."
  exec docker run --rm -it --privileged \
    -e STATE_DIR=/state -e OPI5_IN_CONTAINER=1 \
    -v "$VOLUME":/state -v "$HERE":/work -w /work \
    "$IMAGE" bash
}

do_clean() {
  [ -d "$HERE/build" ] || { echo "[x] refusing to clean: $HERE is not the project root"; exit 1; }
  local what="${1:-artifacts}"
  case "$what" in
    cache)     rm -rf "$HERE/.cache"; echo "[+] removed .cache/ (source checkouts + build objects)" ;;
    output)    rm -rf "$HERE/output"; echo "[+] removed output/" ;;
    artifacts) rm -rf "$HERE/.cache" "$HERE/output"; echo "[+] removed .cache/ + output/" ;;
    volume)    confirm "remove docker volume '$VOLUME' (rootfs staging)"; docker volume rm -f "$VOLUME" >/dev/null 2>&1 || true; echo "[+] removed volume $VOLUME" ;;
    images)    confirm "remove docker images ($IMAGE, rk3588-sim)"; docker rmi -f "$IMAGE" rk3588-sim:latest rk3588-sim:base >/dev/null 2>&1 || true; echo "[+] removed images" ;;
    all)       confirm "FULL reset: .cache/ + output/ + volume '$VOLUME' + images";
               rm -rf "$HERE/.cache" "$HERE/output";
               docker volume rm -f "$VOLUME" >/dev/null 2>&1 || true;
               docker rmi -f "$IMAGE" rk3588-sim:latest rk3588-sim:base >/dev/null 2>&1 || true;
               echo "[+] full reset done" ;;
    *) echo "usage: ./build.sh clean [artifacts|cache|output|volume|images|all]"; exit 1 ;;
  esac
}

[ $# -eq 0 ] && set -- all
case "$1" in
  help|-h|--help) usage; exit 0 ;;
  flash) shift; do_flash "$@"; exit 0 ;;
  sim)   shift; do_sim "$@";   exit 0 ;;
  shell) do_shell; exit 0 ;;
  clean) shift; do_clean "$@"; exit 0 ;;
esac

# ---- build part(s) ----
# Already inside the build container? run the orchestrator directly.
if [ -f /.dockerenv ] || [ -n "${OPI5_IN_CONTAINER:-}" ]; then
  for p in "$@"; do "$HERE/build/build.sh" "$p"; done
  exit 0
fi

command -v docker >/dev/null 2>&1 || { echo "[x] docker not found (see rknn3588build.md §4)"; exit 1; }
docker image inspect "$IMAGE"  >/dev/null 2>&1 || docker build -t "$IMAGE" "$HERE/build/docker"
docker volume inspect "$VOLUME" >/dev/null 2>&1 || docker volume create "$VOLUME" >/dev/null

# --privileged is only required by the rootfs part (chroot + mounts); add it
# automatically when the requested parts include rootfs or all.
priv=()
case " $* " in *" rootfs "*|*" app "*|*" all "*) priv=(--privileged) ;; esac

exec docker run --rm ${priv[@]+"${priv[@]}"} \
  -e STATE_DIR=/state -e OPI5_IN_CONTAINER=1 \
  -v "$VOLUME":/state \
  -v "$HERE":/work -w /work \
  "$IMAGE" bash -lc 'for p in "$@"; do ./build/build.sh "$p"; done' _ "$@"
