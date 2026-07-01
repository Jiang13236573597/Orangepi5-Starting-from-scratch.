#!/usr/bin/env bash
# P3: Debian (bookworm, arm64) rootfs via debootstrap.
# Produces a configured staging tree at build/rootfs (consumed by P4/P5).
# MUST run as root inside a --privileged opi5-build container (chroot + bind mounts).
source "$(dirname "$0")/../build/lib.sh"

ROOTFS="${STATE_DIR}/rootfs"   # on a real Linux fs (Docker volume), not virtiofs
KOUT="${OUT_DIR}/kernel"
CERT_DIR="${ROOT_DIR}/build/certs"

[ -f "$KOUT/modules.tar.gz" ] || die "Run P2 first (missing $KOUT/modules.tar.gz)"
[ -f "$KOUT/Image" ]         || die "Run P2 first (missing $KOUT/Image)"
KREL="$(cat "$KOUT/kernel-release.txt")"
DTB_NAME="$(basename "$KERNEL_DTB")"
: "${ROOTFS_PASSWORD:=orangepi}"   # DEV default — overridable via env; forced change at first login.

command -v debootstrap >/dev/null || die "debootstrap missing (run inside opi5-build container)"
[ "$(id -u)" -eq 0 ] || die "P3 must run as root in a --privileged container"

# --- mount cleanup (stale + on-exit) ---
cleanup() {
  local m
  for m in dev/pts dev sys proc; do
    mountpoint -q "$ROOTFS/$m" && umount -lf "$ROOTFS/$m" 2>/dev/null || true
  done
}
trap cleanup EXIT
cleanup
rm -rf "$ROOTFS"; mkdir -p "$ROOTFS"

# --- 1) base system ---
log "debootstrap ${DEBIAN_SUITE} (arm64, native)"
debootstrap --arch=arm64 --variant=minbase \
  --keyring=/usr/share/keyrings/debian-archive-keyring.gpg \
  --include=systemd-sysv,systemd-resolved,dbus,udev,kmod,iproute2,iputils-ping,openssh-server,sudo,ca-certificates,e2fsprogs,parted,nano,less,htop,busybox,libubootenv-tool,u-boot-tools,rauc,squashfs-tools \
  "$DEBIAN_SUITE" "$ROOTFS" "$DEBIAN_MIRROR"

# --- 2) kernel modules + /boot ---
log "Installing kernel ${KREL} modules + /boot"
tar -C "$ROOTFS" -xzf "$KOUT/modules.tar.gz"
install -d "$ROOTFS/boot"
cp -f "$KOUT/Image" "$ROOTFS/boot/Image"
cp -f "$KOUT/$DTB_NAME" "$ROOTFS/boot/$DTB_NAME"

# --- 3) RAUC dev keys (idempotent) + on-target config ---
mkdir -p "$CERT_DIR"
if [ ! -f "$CERT_DIR/ca.cert.pem" ]; then
  log "Generating RAUC dev signing key/cert -> build/certs/"
  openssl req -x509 -newkey rsa:4096 -nodes \
    -keyout "$CERT_DIR/ca.key.pem" -out "$CERT_DIR/ca.cert.pem" \
    -subj "/O=OrangePi5/CN=OrangePi5 RAUC Dev" -days 3650 2>/dev/null
  chmod 600 "$CERT_DIR/ca.key.pem"
fi
install -d "$ROOTFS/etc/rauc"
cp -f "$CERT_DIR/ca.cert.pem" "$ROOTFS/etc/rauc/keyring.pem"
cat > "$ROOTFS/etc/rauc/system.conf" <<EOF
[system]
compatible=orangepi-5-rk3588s
bootloader=uboot
data-directory=/data/rauc

[keyring]
path=/etc/rauc/keyring.pem

[slot.rootfs.0]
device=/dev/disk/by-partlabel/rootfs_a
type=ext4
bootname=A

[slot.rootfs.1]
device=/dev/disk/by-partlabel/rootfs_b
type=ext4
bootname=B
EOF

# libubootenv backend used by RAUC (fw_setenv/fw_printenv) -> U-Boot env on the SD.
ENV_OFF_HEX="$(printf '0x%X' "$ENV_OFFSET_BYTES")"
ENV_SZ_HEX="$(printf '0x%X' "$ENV_SIZE_BYTES")"
cat > "$ROOTFS/etc/fw_env.config" <<EOF
# Device        Offset          Env size
/dev/mmcblk1    ${ENV_OFF_HEX}  ${ENV_SZ_HEX}
EOF

# --- 4) system configuration (offline) ---
echo "$ROOTFS_HOSTNAME" > "$ROOTFS/etc/hostname"
cat > "$ROOTFS/etc/hosts" <<EOF
127.0.0.1   localhost
127.0.1.1   $ROOTFS_HOSTNAME
::1         localhost ip6-localhost ip6-loopback
EOF
: > "$ROOTFS/etc/machine-id"   # regenerated on first boot

cat > "$ROOTFS/etc/fstab" <<EOF
# <file system>               <dir>   <type>  <options>                          <dump> <pass>
/dev/disk/by-partlabel/data   /data   ext4    defaults,nofail,x-systemd.makefs   0      2
EOF
install -d "$ROOTFS/data"

install -d "$ROOTFS/etc/systemd/network"
cat > "$ROOTFS/etc/systemd/network/10-wired.network" <<EOF
[Match]
Name=en* eth*

[Network]
DHCP=yes
EOF
ln -sf /run/systemd/resolve/stub-resolv.conf "$ROOTFS/etc/resolv.conf"

# --- 5) users + services (chroot; needs proc/dev) ---
mount -t proc  proc "$ROOTFS/proc"
mount -t sysfs sys  "$ROOTFS/sys"
mount --bind /dev      "$ROOTFS/dev"
mount --bind /dev/pts  "$ROOTFS/dev/pts"
chroot "$ROOTFS" /bin/bash -e <<CHROOT
useradd -m -s /bin/bash -G sudo,dialout "$ROOTFS_USER"
echo "$ROOTFS_USER:$ROOTFS_PASSWORD" | chpasswd
chage -d 0 "$ROOTFS_USER"            # force password change at first login
passwd -l root                        # lock root
systemctl enable ssh systemd-networkd systemd-resolved
systemctl enable serial-getty@ttyS2.service
systemctl enable rauc.service 2>/dev/null || true
depmod -a "$KREL"
CHROOT

# --- 6) slim down ---
chroot "$ROOTFS" apt-get clean || true
rm -rf "$ROOTFS"/var/lib/apt/lists/* "$ROOTFS"/var/cache/apt/archives/*.deb "$ROOTFS"/tmp/* 2>/dev/null || true

cleanup
log "RootFS staged at: $ROOTFS  ($(du -sh "$ROOTFS" 2>/dev/null | awk '{print $1}'))"
log "P3 complete. Login: ${ROOTFS_USER}/${ROOTFS_PASSWORD} (change at first login); root locked."
