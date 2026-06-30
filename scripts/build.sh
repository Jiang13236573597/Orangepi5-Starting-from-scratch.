#!/usr/bin/env bash
# Orange Pi 5 (RK3588S) build orchestrator.
# Usage: ./scripts/build.sh <phase>
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck disable=SC1091
source "${HERE}/lib.sh"

run() {
  local f="${HERE}/phases/$1.sh"
  [ -x "$f" ] || die "Phase not implemented yet: $1  (expected ${f})"
  "$f"
}

phase="${1:-help}"
case "$phase" in
  env)        log "Resolved configuration:"; grep -vE '^\s*#|^\s*$' "${ROOT_DIR}/config.env" ;;
  bootloader) run 10-bootloader ;;   # P1: rkbin DDR + TF-A BL31 + U-Boot -> idbloader.img, u-boot.itb
  kernel)     run 20-kernel ;;       # P2: Linux Image + DTB + modules
  rootfs)     run 30-rootfs ;;       # P3: Debian rootfs via debootstrap
  image)      run 40-image ;;        # P4: GPT A/B image assembly
  rauc)       run 50-rauc ;;         # P5: RAUC bundle + U-Boot env integration
  all)        run 10-bootloader; run 20-kernel; run 30-rootfs; run 40-image; run 50-rauc ;;
  help|*)     cat <<'EOF'
Orange Pi 5 build orchestrator
  ./scripts/build.sh env         show resolved config
  ./scripts/build.sh bootloader  P1: TF-A BL31 + rkbin DDR + U-Boot
  ./scripts/build.sh kernel      P2: Linux Image + DTB + modules
  ./scripts/build.sh rootfs      P3: Debian rootfs (debootstrap)
  ./scripts/build.sh image       P4: GPT A/B image assembly
  ./scripts/build.sh rauc        P5: RAUC bundle + U-Boot env
  ./scripts/build.sh all         P1..P5 in order
EOF
  ;;
esac
