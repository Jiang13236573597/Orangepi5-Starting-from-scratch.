#!/usr/bin/env bash
# bootloader 部分 — U-Boot 之前的固件：
#   DDR 初始化 TPL (rkbin, 闭源, 唯一来源) + TF-A BL31 (mainline, 源码编译)
# 产物交给 uboot 部分： .cache/firmware/{ddr.bin, bl31.elf}
source "$(dirname "$0")/../build/lib.sh"

TFA_DIR="${BUILD_DIR}/arm-trusted-firmware"
RKBIN_DIR="${BUILD_DIR}/rkbin"
FW_DIR="${BUILD_DIR}/firmware"
mkdir -p "$FW_DIR"

# --- 1) rkbin: DDR-init TPL blob (closed-source, the only mandatory blob) ---
fetch_git "$RKBIN_REPO" "$RKBIN_REF" "$RKBIN_DIR"
# shellcheck disable=SC2086
DDR_BIN="$(ls $RKBIN_DIR/$RKBIN_DDR_GLOB 2>/dev/null | sort -V | tail -1 || true)"
[ -n "$DDR_BIN" ] && [ -f "$DDR_BIN" ] || die "DDR blob not found: $RKBIN_DIR/$RKBIN_DDR_GLOB"
cp -f "$DDR_BIN" "$FW_DIR/ddr.bin"
log "DDR TPL : ${DDR_BIN##*/} -> firmware/ddr.bin"

# --- 2) BL31: build mainline TF-A, or use rkbin blob if USE_RKBIN_BL31=1 ---
if [ "$USE_RKBIN_BL31" = "1" ]; then
  # shellcheck disable=SC2086
  BL31="$(ls $RKBIN_DIR/$RKBIN_BL31_GLOB 2>/dev/null | sort -V | tail -1 || true)"
  [ -n "$BL31" ] && [ -f "$BL31" ] || die "rkbin BL31 not found: $RKBIN_DIR/$RKBIN_BL31_GLOB"
  log "BL31    : ${BL31##*/} (rkbin)"
else
  fetch_git "$TFA_REPO" "$TFA_REF" "$TFA_DIR"
  log "Building TF-A BL31 (PLAT=rk3588)"
  make -C "$TFA_DIR" -j"$NPROC" CROSS_COMPILE="$CROSS_COMPILE" PLAT=rk3588 bl31 \
    || die "TF-A build failed — set USE_RKBIN_BL31=1 in config.env to fall back"
  BL31="${TFA_DIR}/build/rk3588/release/bl31/bl31.elf"
  [ -f "$BL31" ] || die "TF-A bl31.elf not produced at $BL31"
  log "BL31    : mainline TF-A ${TFA_REF}"
fi
cp -f "$BL31" "$FW_DIR/bl31.elf"

log "bootloader done -> .cache/firmware/{ddr.bin,bl31.elf}"
ls -l "$FW_DIR/ddr.bin" "$FW_DIR/bl31.elf"
