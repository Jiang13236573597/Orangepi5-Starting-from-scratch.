#!/usr/bin/env bash
# uboot 部分 — mainline U-Boot (env-in-MMC)。
# 消费 bootloader 部分的固件 (.cache/firmware/{ddr.bin,bl31.elf})，
# 产出 output/{idbloader.img, u-boot.itb}。
# A/B 启动逻辑见 env/uboot-env.txt（由 build/image.sh 写入镜像 env 区）。
source "$(dirname "$0")/../build/lib.sh"

UBOOT_DIR="${BUILD_DIR}/u-boot"
FW_DIR="${BUILD_DIR}/firmware"
DDR_BIN="${FW_DIR}/ddr.bin"
BL31="${FW_DIR}/bl31.elf"
[ -f "$DDR_BIN" ] && [ -f "$BL31" ] \
  || die "Run the bootloader part first (missing ${FW_DIR}/{ddr.bin,bl31.elf})"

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

for f in idbloader.img u-boot.itb; do
  [ -f "${UBOOT_DIR}/${f}" ] || die "Missing U-Boot output: ${f}"
  cp -f "${UBOOT_DIR}/${f}" "${OUT_DIR}/${f}"
done
log "uboot done -> output/{idbloader.img,u-boot.itb} (idbloader @ s${IDBLOADER_OFFSET_SECTORS}, u-boot.itb @ s${UBOOT_ITB_OFFSET_SECTORS})"
ls -l "${OUT_DIR}/idbloader.img" "${OUT_DIR}/u-boot.itb"
