#!/usr/bin/env bash
# Orange Pi 5 (RK3588S) build orchestrator.
# Usage: ./build/build.sh <part>
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"   # build/
PARTS="$(cd "$HERE/.." && pwd)"                         # project root
# shellcheck disable=SC1091
source "${HERE}/lib.sh"

part_script() {
  case "$1" in
    bootloader) echo "${PARTS}/bootloader/build.sh" ;;
    uboot)      echo "${PARTS}/uboot/build.sh" ;;
    kernel)     echo "${PARTS}/kernel/build.sh" ;;
    rootfs)     echo "${PARTS}/rootfs/build.sh" ;;
    app)        echo "${PARTS}/app/install-apps.sh" ;;
    image)      echo "${HERE}/image.sh" ;;
    rauc)       echo "${HERE}/rauc.sh" ;;
  esac
}

run() {
  local p; p="$(part_script "$1")"
  [ -n "$p" ] && [ -x "$p" ] || die "part '$1' not available ($p)"
  log ">>> ${1}"
  "$p"
}

part="${1:-help}"
case "$part" in
  env)  log "Resolved configuration:"; grep -vE '^\s*#|^\s*$' "${ROOT_DIR}/config.env" ;;
  bootloader|uboot|kernel|rootfs|app|image|rauc) run "$part" ;;
  all)  for p in bootloader uboot kernel rootfs app image rauc; do run "$p"; done ;;
  help|*) cat <<'EOF'
Orange Pi 5 build orchestrator —  ./build/build.sh <part>
  env          show resolved config
  bootloader   DDR(rkbin) + TF-A BL31        -> .cache/firmware/
  uboot        U-Boot (env-in-MMC)           -> output/{idbloader.img,u-boot.itb}
  kernel       Linux Image + DTB + modules   -> output/kernel/
  rootfs       Debian rootfs (debootstrap)   -> rootfs (state volume)
  app          install app/apps/* into rootfs
  image        GPT A/B image assembly        -> output/*.img.xz
  rauc         signed RAUC update bundle      -> output/*.raucb
  all          run every part in order
EOF
  ;;
esac
