"""rootfs part — Ubuntu (noble 24.04, arm64) rootfs via debootstrap.

Produces a configured staging tree at STATE_DIR/rootfs (consumed by image/rauc).
MUST run as root inside a --privileged opi5-build container (chroot + bind mounts).
Python port of rootfs/build.sh — heredocs become literal strings; the trap/cleanup
becomes try/finally.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from shutil import which

from .. import lib
from ..lib import CFG

# grow-data: written verbatim (shell '<<'GROW'' = no expansion) -> raw string.
_GROW_DATA = r"""#!/bin/sh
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
"""

_GROW_SERVICE = """[Unit]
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
"""

_MARK_GOOD_SERVICE = """[Unit]
Description=Mark current A/B boot slot good (reset U-Boot BOOT_x_LEFT)
After=rauc.service
Wants=rauc.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/bin/rauc status mark-good

[Install]
WantedBy=multi-user.target
"""

_WIRED_NETWORK = """[Match]
Name=en* eth*

[Network]
DHCP=yes
"""

_INCLUDE = (
    # Lean base — only what the device needs: init + DNS/net + SSH + sudo + TLS,
    # ext4 + first-boot grow (e2fsprogs/cloud-guest-utils), ps/kill (procps), a small
    # editor (nano), python3 (uv builds app venvs from it), U-Boot env access, and A/B
    # updates. Editors/monitors/debug extras (vim, htop, net-tools, usbutils, pciutils,
    # busybox, wget, ...) dropped to shrink the debootstrap download — apt-install them
    # on the device later if you want them.
    "systemd-sysv,systemd-resolved,dbus,udev,kmod,iproute2,openssh-server,sudo,"
    "ca-certificates,curl,e2fsprogs,cloud-guest-utils,procps,nano,python3,"
    # rauc = CLI; rauc-service = the D-Bus daemon + rauc.service unit (owns
    # de.pengutronix.rauc). Ubuntu/Debian split them; without rauc-service
    # `rauc status`/`rauc install` fail with "not provided by any .service files".
    "libubootenv-tool,rauc,rauc-service"
)


def _cleanup(rootfs: Path) -> None:
    """Unmount stale/leftover bind mounts under the rootfs (idempotent)."""
    for m in ("dev/pts", "dev", "sys", "proc"):
        p = rootfs / m
        if lib.run(["mountpoint", "-q", p], check=False, capture=True).returncode == 0:
            lib.run(["umount", "-lf", p], check=False, capture=True)


def main() -> None:
    rootfs = lib.STATE_DIR / "rootfs"      # real Linux fs (Docker volume), not virtiofs
    kout = lib.OUT_DIR / "kernel"
    cert_dir = lib.ROOT_DIR / "build" / "certs"

    if not (kout / "modules.tar.gz").is_file():
        lib.die(f"Run the kernel part first (missing {kout}/modules.tar.gz)")
    if not (kout / "Image").is_file():
        lib.die(f"Run the kernel part first (missing {kout}/Image)")
    krel = (kout / "kernel-release.txt").read_text().strip()
    dtb_name = Path(CFG.board.kernel_dtb).name
    rootfs_password = os.environ.get("ROOTFS_PASSWORD") or "123456"
    root_password = os.environ.get("ROOT_PASSWORD") or "3597"

    if not which("debootstrap"):
        lib.die("debootstrap missing (run inside opi5-build container)")
    if os.geteuid() != 0:
        lib.die("rootfs part must run as root in a --privileged container")

    _cleanup(rootfs)  # clear stale mounts before wiping
    try:
        lib.run(["rm", "-rf", rootfs])
        rootfs.mkdir(parents=True, exist_ok=True)

        # --- 1) base system ---
        lib.log(f"debootstrap {CFG.rootfs.suite} (arm64, native)")
        lib.run(["debootstrap", "--arch=arm64", "--variant=minbase",
                 "--keyring=/usr/share/keyrings/ubuntu-archive-keyring.gpg",
                 f"--components={CFG.rootfs.components}",
                 f"--include={_INCLUDE}",
                 CFG.rootfs.suite, rootfs, CFG.rootfs.mirror])

        # --- 1b) apt sources (Ubuntu ports; release + -updates + -security) ---
        m, s = CFG.rootfs.mirror, CFG.rootfs.suite
        (rootfs / "etc/apt/sources.list").write_text(
            f"deb {m} {s} main restricted universe multiverse\n"
            f"deb {m} {s}-updates main restricted universe multiverse\n"
            f"deb {m} {s}-security main restricted universe multiverse\n"
        )

        # --- 2) kernel modules + /boot ---
        lib.log(f"Installing kernel {krel} modules + /boot")
        lib.run(["tar", "-C", rootfs, "-xzf", kout / "modules.tar.gz"])
        (rootfs / "boot").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(kout / "Image", rootfs / "boot/Image")
        shutil.copyfile(kout / dtb_name, rootfs / "boot" / dtb_name)

        # --- 2b) uv (fast Python package manager) for app venvs ---
        lib.log("Installing uv (aarch64 standalone) into rootfs")
        lib.run(
            "curl -fsSL https://github.com/astral-sh/uv/releases/latest/download/"
            "uv-aarch64-unknown-linux-gnu.tar.gz"
            f" | tar -xz -C '{rootfs}/usr/local/bin' --strip-components=1"
        )
        if not os.access(rootfs / "usr/local/bin/uv", os.X_OK):
            lib.die("uv install failed (network?)")

        # --- 3) RAUC dev keys (idempotent) + on-target config ---
        cert_dir.mkdir(parents=True, exist_ok=True)
        if not (cert_dir / "ca.cert.pem").is_file():
            lib.log("Generating RAUC dev signing key/cert -> build/certs/")
            lib.run(["openssl", "req", "-x509", "-newkey", "rsa:4096", "-nodes",
                     "-keyout", cert_dir / "ca.key.pem", "-out", cert_dir / "ca.cert.pem",
                     "-subj", "/O=OrangePi5/CN=OrangePi5 RAUC Dev", "-days", "3650"],
                    capture=True)
            os.chmod(cert_dir / "ca.key.pem", 0o600)
        (rootfs / "etc/rauc").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(cert_dir / "ca.cert.pem", rootfs / "etc/rauc/keyring.pem")
        (rootfs / "etc/rauc/system.conf").write_text(
            "[system]\n"
            f"compatible={CFG.board.compatible}\n"
            "bootloader=uboot\n"
            "data-directory=/data/rauc\n"
            "\n"
            "[keyring]\n"
            "path=/etc/rauc/keyring.pem\n"
            "\n"
            "[slot.rootfs.0]\n"
            "device=/dev/disk/by-partlabel/rootfs_a\n"
            "type=ext4\n"
            "bootname=A\n"
            "\n"
            "[slot.rootfs.1]\n"
            "device=/dev/disk/by-partlabel/rootfs_b\n"
            "type=ext4\n"
            "bootname=B\n"
        )

        # libubootenv backend used by RAUC (fw_setenv/fw_printenv) -> U-Boot env on SD.
        off_hex = f"0x{CFG.storage.env_offset_bytes:X}"
        sz_hex = f"0x{CFG.storage.env_size_bytes:X}"
        (rootfs / "etc/fw_env.config").write_text(
            "# Device        Offset          Env size\n"
            f"/dev/mmcblk0    {off_hex}  {sz_hex}\n"
        )

        # --- 4) system configuration (offline) ---
        (rootfs / "etc/hostname").write_text(CFG.rootfs.hostname + "\n")
        (rootfs / "etc/hosts").write_text(
            "127.0.0.1   localhost\n"
            f"127.0.1.1   {CFG.rootfs.hostname}\n"
            "::1         localhost ip6-localhost ip6-loopback\n"
        )
        (rootfs / "etc/machine-id").write_text("")  # regenerated on first boot

        (rootfs / "etc/fstab").write_text(
            "# <file system>               <dir>   <type>  <options>"
            "                          <dump> <pass>\n"
            "/dev/disk/by-partlabel/data   /data   ext4    "
            "defaults,nofail,x-systemd.makefs   0      2\n"
        )
        (rootfs / "data").mkdir(parents=True, exist_ok=True)

        # First boot: grow the data partition + fs to fill the whole disk.
        (rootfs / "usr/local/sbin").mkdir(parents=True, exist_ok=True)
        grow = rootfs / "usr/local/sbin/grow-data"
        grow.write_text(_GROW_DATA)
        os.chmod(grow, 0o755)
        (rootfs / "etc/systemd/system/grow-data.service").write_text(_GROW_SERVICE)
        (rootfs / "etc/systemd/system/rauc-mark-good.service").write_text(_MARK_GOOD_SERVICE)

        (rootfs / "etc/systemd/network").mkdir(parents=True, exist_ok=True)
        (rootfs / "etc/systemd/network/10-wired.network").write_text(_WIRED_NETWORK)
        lib.run(["ln", "-sf", "/run/systemd/resolve/stub-resolv.conf",
                 rootfs / "etc/resolv.conf"])

        # --- 5) users + services (chroot; needs proc/dev) ---
        lib.run(["mount", "-t", "proc", "proc", rootfs / "proc"])
        lib.run(["mount", "-t", "sysfs", "sys", rootfs / "sys"])
        lib.run(["mount", "--bind", "/dev", rootfs / "dev"])
        lib.run(["mount", "--bind", "/dev/pts", rootfs / "dev/pts"])
        chroot_script = (
            f'useradd -m -s /bin/bash -G sudo,dialout "{CFG.rootfs.user}"\n'
            f'echo "{CFG.rootfs.user}:{rootfs_password}" | chpasswd\n'
            f'echo "root:{root_password}" | chpasswd\n'
            "systemctl enable ssh\n"
            "systemctl enable systemd-networkd systemd-resolved\n"
            "systemctl enable serial-getty@ttyS2.service\n"
            "systemctl enable rauc.service 2>/dev/null || true\n"
            "systemctl enable grow-data.service\n"
            "systemctl enable rauc-mark-good.service\n"
            f'depmod -a "{krel}"\n'
        )
        lib.run(["chroot", rootfs, "/bin/bash", "-e"], input=chroot_script)

        # --- 6) slim down ---
        lib.run(["chroot", rootfs, "apt-get", "clean"], check=False)
        lib.run(
            f"rm -rf '{rootfs}'/var/lib/apt/lists/* '{rootfs}'/var/cache/apt/archives/*.deb "
            f"'{rootfs}'/tmp/* 2>/dev/null || true",
            check=False,
        )
    finally:
        _cleanup(rootfs)

    du = lib.run(["du", "-sh", rootfs], check=False, capture=True).stdout.split()
    size = du[0] if du else "?"
    lib.log(f"RootFS staged at: {rootfs}  ({size})")
    lib.log(f"P3 complete. SSH login: {CFG.rootfs.user}/{rootfs_password} (sudo); root password set.")
