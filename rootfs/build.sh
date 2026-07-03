#!/usr/bin/env bash
# P3: Ubuntu (noble 24.04, arm64) rootfs via debootstrap.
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
: "${ROOTFS_PASSWORD:=123456}"     # login user (kaijjian) password — dev default, override via env
: "${ROOT_PASSWORD:=3597}"         # root password — dev default, override via env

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
log "debootstrap ${UBUNTU_SUITE} (arm64, native)"
debootstrap --arch=arm64 --variant=minbase \
  --keyring=/usr/share/keyrings/ubuntu-archive-keyring.gpg \
  --components="$UBUNTU_COMPONENTS" \
  --include=systemd-sysv,systemd-resolved,dbus,udev,kmod,iproute2,iputils-ping,net-tools,openssh-server,sudo,ca-certificates,curl,wget,e2fsprogs,parted,cloud-guest-utils,python3,python3-venv,procps,pciutils,usbutils,nano,vim,less,htop,busybox,libubootenv-tool,u-boot-tools,rauc,squashfs-tools \
  "$UBUNTU_SUITE" "$ROOTFS" "$UBUNTU_MIRROR"

# --- 1b) apt sources: Ubuntu ports, all components across release/-updates/-security
#         (on arm64 the -security pocket is served from ports.ubuntu.com too) ---
cat > "$ROOTFS/etc/apt/sources.list" <<EOF
deb ${UBUNTU_MIRROR} ${UBUNTU_SUITE} main restricted universe multiverse
deb ${UBUNTU_MIRROR} ${UBUNTU_SUITE}-updates main restricted universe multiverse
deb ${UBUNTU_MIRROR} ${UBUNTU_SUITE}-security main restricted universe multiverse
EOF

# --- 2) kernel modules + /boot ---
log "Installing kernel ${KREL} modules + /boot"
tar -C "$ROOTFS" -xzf "$KOUT/modules.tar.gz"
install -d "$ROOTFS/boot"
cp -f "$KOUT/Image" "$ROOTFS/boot/Image"
cp -f "$KOUT/$DTB_NAME" "$ROOTFS/boot/$DTB_NAME"

# --- 2b) uv (fast Python package manager) for app venvs ---
log "Installing uv (aarch64 standalone) into rootfs"
curl -fsSL https://github.com/astral-sh/uv/releases/latest/download/uv-aarch64-unknown-linux-gnu.tar.gz \
  | tar -xz -C "$ROOTFS/usr/local/bin" --strip-components=1
[ -x "$ROOTFS/usr/local/bin/uv" ] || die "uv install failed (network?)"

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
/dev/mmcblk0    ${ENV_OFF_HEX}  ${ENV_SZ_HEX}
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

# First boot: grow the data partition + fs to fill the whole disk (any card size).
install -d "$ROOTFS/usr/local/sbin"
cat > "$ROOTFS/usr/local/sbin/grow-data" <<'GROW'
#!/bin/sh
# Grow the 'data' partition to fill the whole disk, then its ext4 fs. Idempotent.
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
udevadm settle --timeout=10 2>/dev/null || true
DATA=/dev/disk/by-partlabel/data
[ -e "$DATA" ] || exit 0
DEV=$(readlink -f "$DATA")
case "$DEV" in
  *[0-9]p[0-9]*) DISK="${DEV%p*}"; PART="${DEV##*p}" ;;
  *)             PART=$(printf '%s' "$DEV" | sed 's/.*[^0-9]\([0-9]\{1,\}\)$/\1/'); DISK="${DEV%"$PART"}" ;;
esac
[ -b "$DISK" ] && [ -n "$PART" ] || exit 0
if command -v growpart >/dev/null 2>&1; then
  growpart "$DISK" "$PART" 2>/dev/null || true
  udevadm settle --timeout=10 2>/dev/null || true
fi
blkid "$DATA" >/dev/null 2>&1 && resize2fs "$DATA" 2>/dev/null || true
exit 0
GROW
chmod 755 "$ROOTFS/usr/local/sbin/grow-data"
cat > "$ROOTFS/etc/systemd/system/grow-data.service" <<EOF
[Unit]
Description=Grow the data partition + filesystem to fill the disk
DefaultDependencies=no
Conflicts=shutdown.target
After=systemd-udevd.service
Before=local-fs-pre.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/sbin/grow-data

[Install]
WantedBy=local-fs-pre.target
EOF

# Mark the current A/B slot good on every successful boot so the U-Boot
# BOOT_<slot>_LEFT counter is reset (otherwise the board rolls back / bricks
# after a few reboots). Uses RAUC's uboot backend (needs fw_env.config above).
cat > "$ROOTFS/etc/systemd/system/rauc-mark-good.service" <<EOF
[Unit]
Description=Mark current A/B boot slot good (reset U-Boot BOOT_x_LEFT)
After=rauc.service
Wants=rauc.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/bin/rauc status mark-good

[Install]
WantedBy=multi-user.target
EOF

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
echo "root:$ROOT_PASSWORD" | chpasswd  # set + unlock root password
systemctl enable ssh                   # OpenSSH server: auto-start on boot
systemctl enable systemd-networkd systemd-resolved
systemctl enable serial-getty@ttyS2.service
systemctl enable rauc.service 2>/dev/null || true
systemctl enable grow-data.service
systemctl enable rauc-mark-good.service
depmod -a "$KREL"
CHROOT

# --- 6) slim down ---
chroot "$ROOTFS" apt-get clean || true
rm -rf "$ROOTFS"/var/lib/apt/lists/* "$ROOTFS"/var/cache/apt/archives/*.deb "$ROOTFS"/tmp/* 2>/dev/null || true

cleanup
log "RootFS staged at: $ROOTFS  ($(du -sh "$ROOTFS" 2>/dev/null | awk '{print $1}'))"
log "P3 complete. SSH login: ${ROOTFS_USER}/${ROOTFS_PASSWORD} (sudo); root password set."
