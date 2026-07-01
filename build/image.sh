#!/usr/bin/env bash
# P4: assemble a flashable GPT A/B SD image (no loop devices required).
#   raw  : idbloader @ s64, u-boot.itb @ s16384, U-Boot env @ ENV_OFFSET
#   GPT  : rootfs_a (populated), rootfs_b (empty -> filled by RAUC), data (makefs on 1st boot)
# Output: output/<IMAGE_NAME>.xz  (raw image kept in the state volume)
source "$(dirname "$0")/lib.sh"

ROOTFS="${STATE_DIR}/rootfs"
WORK="${STATE_DIR}/image"
IMG="${WORK}/${IMAGE_NAME}"
ROOTFS_A="${WORK}/rootfs_a.ext4"
ENVTXT="${ROOT_DIR}/uboot/env/uboot-env.txt"

for f in "$OUT_DIR/idbloader.img" "$OUT_DIR/u-boot.itb" "$ENVTXT"; do
  [ -f "$f" ] || die "Missing input: $f (run the uboot part / check uboot/env/uboot-env.txt)"
done
[ -d "$ROOTFS" ] || die "Run P3 first (missing $ROOTFS; mount the opi5-state volume)"

mkdir -p "$WORK"
rm -f "$IMG" "$ROOTFS_A" "$WORK/env.img" "$WORK/env.txt"

# --- 1) rootfs_a.ext4 populated from the staging tree ---
log "Building rootfs_a.ext4 (${ROOTFS_SIZE_MIB} MiB) from ${ROOTFS}"
truncate -s "${ROOTFS_SIZE_MIB}M" "$ROOTFS_A"
mke2fs -F -q -t ext4 -L rootfs_a -d "$ROOTFS" -E lazy_itable_init=0,lazy_journal_init=0 "$ROOTFS_A"

# --- 2) U-Boot env image (A/B bootcmd); strip comments/blank lines first ---
log "Generating U-Boot env image (size ${ENV_SIZE_BYTES})"
MKENVIMAGE="${BUILD_DIR}/u-boot/tools/mkenvimage"
[ -x "$MKENVIMAGE" ] || MKENVIMAGE="$(command -v mkenvimage || true)"
[ -n "$MKENVIMAGE" ] && [ -x "$MKENVIMAGE" ] || die "mkenvimage not found (build U-Boot in P1 first)"
grep -vE '^[[:space:]]*#|^[[:space:]]*$' "$ENVTXT" > "$WORK/env.txt"
"$MKENVIMAGE" -s "$ENV_SIZE_BYTES" -o "$WORK/env.img" "$WORK/env.txt"

# --- 3) blank image + GPT ---
log "Creating ${IMAGE_SIZE_MIB} MiB image + GPT"
truncate -s "${IMAGE_SIZE_MIB}M" "$IMG"
sgdisk -Z "$IMG" >/dev/null
sgdisk -n "1:${PART_START_MIB}MiB:+${ROOTFS_SIZE_MIB}MiB" -c 1:rootfs_a -t 1:8300 "$IMG" >/dev/null
sgdisk -n "2:0:+${ROOTFS_SIZE_MIB}MiB"                    -c 2:rootfs_b -t 2:8300 "$IMG" >/dev/null
sgdisk -n "3:0:0"                                         -c 3:data     -t 3:8300 "$IMG" >/dev/null
sgdisk -p "$IMG"

# Read back the real first-sector of each partition (robust against alignment).
p1_start="$(sgdisk -i 1 "$IMG" | awk '/First sector/{print $3}')"
log "rootfs_a first sector: ${p1_start}"

# --- 4) write bootloader + env (raw region between GPT and partition 1) ---
log "Writing idbloader / u-boot.itb / env (raw)"
dd if="$OUT_DIR/idbloader.img" of="$IMG" bs=512 seek="$IDBLOADER_OFFSET_SECTORS" conv=notrunc,sparse status=none
dd if="$OUT_DIR/u-boot.itb"    of="$IMG" bs=512 seek="$UBOOT_ITB_OFFSET_SECTORS"  conv=notrunc,sparse status=none
dd if="$WORK/env.img"          of="$IMG" bs=512 seek=$((ENV_OFFSET_BYTES/512))    conv=notrunc,sparse status=none

# --- 5) write rootfs_a into partition 1 ---
log "Writing rootfs_a into partition 1"
dd if="$ROOTFS_A" of="$IMG" bs=512 seek="$p1_start" conv=notrunc,sparse status=none

# --- 6) compress to output ---
log "Compressing -> ${OUT_DIR}/${IMAGE_NAME}.xz"
rm -f "${OUT_DIR}/${IMAGE_NAME}.xz"
xz -T0 -2 -c "$IMG" > "${OUT_DIR}/${IMAGE_NAME}.xz"

log "P4 complete."
ls -lh "${OUT_DIR}/${IMAGE_NAME}.xz"
echo "  raw image (in volume): ${IMG}"
echo "  flash: xz -dc output/${IMAGE_NAME}.xz | sudo dd of=/dev/rdiskN bs=4m   (macOS: diskutil unmountDisk first)"
