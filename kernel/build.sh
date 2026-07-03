#!/usr/bin/env bash
# P2: Linux kernel (mainline) — Image + DTB + modules.
# Outputs: output/kernel/{Image, <dtb>, modules.tar.gz, kernel-release.txt}
source "$(dirname "$0")/../build/lib.sh"

KDIR="${BUILD_DIR}/linux"
KOUT="${OUT_DIR}/kernel"
MODSTAGE="${BUILD_DIR}/modules-staging"
mkdir -p "$KOUT"

fetch_git "$KERNEL_REPO" "$KERNEL_REF" "$KDIR"

MAKE=(make -C "$KDIR" ARCH="$ARCH" CROSS_COMPILE="$CROSS_COMPILE")

log "Kernel defconfig: $KERNEL_DEFCONFIG"
"${MAKE[@]}" "$KERNEL_DEFCONFIG"

# Options required by our rootfs + RAUC (squashfs bundles, overlay, ext4, loop).
log "Applying config fragment (ext4/squashfs/overlay/loop)"
"$KDIR/scripts/config" --file "$KDIR/.config" \
  -e EXT4_FS -e SQUASHFS -e SQUASHFS_XZ -e SQUASHFS_ZSTD \
  -e OVERLAY_FS -e BLK_DEV_LOOP -e CONFIGFS_FS

# RK3588 display/HDMI stack: VOP2 -> Synopsys DesignWare HDMI-QP -> Samsung HDPTX PHY.
# defconfig already enables VOP2 + the HDPTX PHY, but NOT the RK3588 HDMI-QP controller,
# so HDMI stays blank without ROCKCHIP_DW_HDMI_QP (which auto-selects DRM_DW_HDMI_QP).
# Requires kernel >= v6.13 (see KERNEL_REF in config.env); FBDEV emulation gives a
# framebuffer console/login on the screen.
log "Applying config fragment (RK3588 HDMI / DRM display)"
"$KDIR/scripts/config" --file "$KDIR/.config" \
  -m DRM_ROCKCHIP -e ROCKCHIP_VOP2 -e ROCKCHIP_DW_HDMI_QP \
  -m PHY_ROCKCHIP_SAMSUNG_HDPTX -e DRM_FBDEV_EMULATION
"${MAKE[@]}" olddefconfig

log "Building Image + dtbs + modules (-j${NPROC})"
"${MAKE[@]}" -j"$NPROC" Image dtbs modules

KREL="$("${MAKE[@]}" -s kernelrelease)"
log "Kernel release: $KREL"

# Install modules into a clean staging tree.
rm -rf "$MODSTAGE"; mkdir -p "$MODSTAGE"
"${MAKE[@]}" INSTALL_MOD_PATH="$MODSTAGE" modules_install

# Collect artifacts for P3 (rootfs) and P4 (image).
cp -f "$KDIR/arch/arm64/boot/Image" "$KOUT/Image"
cp -f "$KDIR/arch/arm64/boot/dts/$KERNEL_DTB" "$KOUT/$(basename "$KERNEL_DTB")"
echo "$KREL" > "$KOUT/kernel-release.txt"
tar -C "$MODSTAGE" -czf "$KOUT/modules.tar.gz" lib/modules

log "Kernel artifacts:"
ls -lh "$KOUT"
log "P2 complete."
