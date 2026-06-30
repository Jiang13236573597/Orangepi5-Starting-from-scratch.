#!/usr/bin/env bash
# P1: Bootloader — rkbin DDR (TPL) + TF-A BL31 + mainline U-Boot.
# Outputs: output/idbloader.img (TPL+SPL), output/u-boot.itb (BL31+U-Boot+DTB).
source "$(dirname "$0")/../lib.sh"

UBOOT_DIR="${BUILD_DIR}/u-boot"
TFA_DIR="${BUILD_DIR}/arm-trusted-firmware"
RKBIN_DIR="${BUILD_DIR}/rkbin"

# --- 1) rkbin: DDR-init TPL blob (closed-source, the only mandatory blob) ---
fetch_git "$RKBIN_REPO" "$RKBIN_REF" "$RKBIN_DIR"
# shellcheck disable=SC2086
DDR_BIN="$(ls $RKBIN_DIR/$RKBIN_DDR_GLOB 2>/dev/null | sort -V | tail -1 || true)"
[ -n "$DDR_BIN" ] && [ -f "$DDR_BIN" ] || die "DDR blob not found: $RKBIN_DIR/$RKBIN_DDR_GLOB"
log "DDR TPL : ${DDR_BIN#"$RKBIN_DIR"/}"

# --- 2) BL31: build mainline TF-A, or use rkbin blob if USE_RKBIN_BL31=1 ---
if [ "$USE_RKBIN_BL31" = "1" ]; then
  # shellcheck disable=SC2086
  BL31="$(ls $RKBIN_DIR/$RKBIN_BL31_GLOB 2>/dev/null | sort -V | tail -1 || true)"
  [ -n "$BL31" ] && [ -f "$BL31" ] || die "rkbin BL31 not found: $RKBIN_DIR/$RKBIN_BL31_GLOB"
  log "BL31    : ${BL31#"$RKBIN_DIR"/} (rkbin)"
else
  fetch_git "$TFA_REPO" "$TFA_REF" "$TFA_DIR"
  log "Building TF-A BL31 (PLAT=rk3588)"
  make -C "$TFA_DIR" -j"$NPROC" CROSS_COMPILE="$CROSS_COMPILE" PLAT=rk3588 bl31 \
    || die "TF-A build failed — retry with USE_RKBIN_BL31=1 in config.env"
  BL31="${TFA_DIR}/build/rk3588/release/bl31/bl31.elf"
  [ -f "$BL31" ] || die "TF-A bl31.elf not produced at $BL31"
  log "BL31    : mainline TF-A ${TFA_REF}"
fi

# --- 3) U-Boot (mainline) ---
fetch_git "$UBOOT_REPO" "$UBOOT_REF" "$UBOOT_DIR"
log "Configuring U-Boot: $UBOOT_DEFCONFIG"
make -C "$UBOOT_DIR" CROSS_COMPILE="$CROSS_COMPILE" "$UBOOT_DEFCONFIG"

# Store the U-Boot environment in MMC so `saveenv` persists the A/B boot state
# (BOOT_ORDER / BOOT_x_LEFT) that RAUC manages. Offsets come from config.env.
ENV_OFF_HEX="$(printf '0x%X' "$ENV_OFFSET_BYTES")"
ENV_SZ_HEX="$(printf '0x%X' "$ENV_SIZE_BYTES")"
log "Enabling env-in-MMC (offset ${ENV_OFF_HEX}, size ${ENV_SZ_HEX}, dev 1=SD)"
ubcfg() { "$UBOOT_DIR/scripts/config" --file "$UBOOT_DIR/.config" "$@"; }
ubcfg -d ENV_IS_NOWHERE -e ENV_IS_IN_MMC
ubcfg --set-val ENV_OFFSET "$ENV_OFF_HEX"
ubcfg --set-val ENV_SIZE   "$ENV_SZ_HEX"
ubcfg --set-val SYS_MMC_ENV_DEV 1
ubcfg -e CMD_EXT4 -e FS_EXT4 -e CMD_SETEXPR -e CMD_SAVEENV
make -C "$UBOOT_DIR" CROSS_COMPILE="$CROSS_COMPILE" olddefconfig

log "Building U-Boot (BL31 + ROCKCHIP_TPL, -j${NPROC})"
make -C "$UBOOT_DIR" -j"$NPROC" CROSS_COMPILE="$CROSS_COMPILE" \
     BL31="$BL31" ROCKCHIP_TPL="$DDR_BIN"

# --- 4) Collect outputs ---
for f in idbloader.img u-boot.itb; do
  [ -f "${UBOOT_DIR}/${f}" ] || die "Missing U-Boot output: ${f}"
  cp -f "${UBOOT_DIR}/${f}" "${OUT_DIR}/${f}"
done
log "Bootloader artifacts:"
ls -l "${OUT_DIR}/idbloader.img" "${OUT_DIR}/u-boot.itb"
log "P1 complete. Flash offsets: idbloader @ sector ${IDBLOADER_OFFSET_SECTORS}, u-boot.itb @ sector ${UBOOT_ITB_OFFSET_SECTORS}."
