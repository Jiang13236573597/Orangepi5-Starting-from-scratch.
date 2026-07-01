#!/usr/bin/env bash
# P5: build a signed RAUC update bundle (.raucb) from the staged rootfs.
# Installing it on the target writes the rootfs to the inactive A/B slot.
source "$(dirname "$0")/lib.sh"

ROOTFS="${STATE_DIR}/rootfs"
BDIR="${STATE_DIR}/bundle"
CERT="${ROOT_DIR}/build/certs/ca.cert.pem"
KEY="${ROOT_DIR}/build/certs/ca.key.pem"
BUNDLE="${OUT_DIR}/orangepi5-update.raucb"
VERSION="${BUNDLE_VERSION:-$(date +%Y.%m.%d)-1}"

[ -d "$ROOTFS" ] || die "Run P3 first (missing $ROOTFS)"
[ -f "$CERT" ] && [ -f "$KEY" ] || die "Missing RAUC keys (run the rootfs part to generate build/certs/)"
command -v rauc >/dev/null || die "rauc not found in container"

rm -rf "$BDIR"; mkdir -p "$BDIR"

# tar of the rootfs (RAUC formats the target slot ext4 and extracts this).
log "Packing rootfs tar (numeric owner, xattrs)"
tar --numeric-owner --xattrs --acls -C "$ROOTFS" -cf "$BDIR/rootfs.tar" .

cat > "$BDIR/manifest.raucm" <<EOF
[update]
compatible=orangepi-5-rk3588s
version=${VERSION}

[bundle]
format=plain

[image.rootfs]
filename=rootfs.tar
EOF

log "Building + signing bundle -> ${BUNDLE} (version ${VERSION})"
rm -f "$BUNDLE"
rauc bundle --cert="$CERT" --key="$KEY" "$BDIR" "$BUNDLE"

log "Bundle info:"
rauc info --keyring="$CERT" "$BUNDLE" || true
ls -lh "$BUNDLE"
log "P5 complete."
cat <<EOF
  On-target A/B update + rollback test:
    1) copy ${BUNDLE##*/} to the board, then:  rauc install ${BUNDLE##*/}
       -> writes the inactive slot (B), sets BOOT_ORDER="B A", BOOT_B_LEFT=3
    2) reboot  -> U-Boot boots slot B (decrementing BOOT_B_LEFT each attempt)
    3) if healthy:  rauc status mark-good   (locks slot B, resets attempts)
       if slot B fails to boot 3x -> U-Boot auto-rolls back to slot A
  Check state on target:  rauc status        fw_printenv BOOT_ORDER BOOT_A_LEFT BOOT_B_LEFT
EOF
