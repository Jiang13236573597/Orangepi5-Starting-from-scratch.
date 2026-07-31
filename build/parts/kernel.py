"""kernel part — mainline Linux: Image + DTB + modules.

Outputs output/kernel/{Image, <dtb>, modules.tar.gz, kernel-release.txt}, consumed
by the rootfs (modules + /boot) and image parts. Python port of kernel/build.sh.
"""
from __future__ import annotations

import shutil
from pathlib import Path

from .. import lib
from ..lib import CFG


def main() -> None:
    kdir = lib.BUILD_DIR / "linux"
    kout = lib.OUT_DIR / "kernel"
    modstage = lib.BUILD_DIR / "modules-staging"
    kout.mkdir(parents=True, exist_ok=True)

    lib.fetch_git(CFG.kernel.repo, CFG.kernel.ref, kdir)

    env = lib.make_env()
    arch = CFG.board.arch
    cc = CFG.board.cross_compile

    def kmake(*args, **kw):
        return lib.run(["make", "-C", kdir, f"ARCH={arch}", f"CROSS_COMPILE={cc}", *args],
                       env=env, **kw)

    lib.log(f"Kernel defconfig: {CFG.kernel.defconfig}")
    kmake(CFG.kernel.defconfig)

    cfg_tool = kdir / "scripts/config"
    dotconfig = kdir / ".config"

    # Options required by our rootfs + RAUC (squashfs bundles, overlay, ext4, loop).
    lib.log("Applying config fragment (ext4/squashfs/overlay/loop)")
    lib.run([cfg_tool, "--file", dotconfig,
             "-e", "EXT4_FS", "-e", "SQUASHFS", "-e", "SQUASHFS_XZ", "-e", "SQUASHFS_ZSTD",
             "-e", "OVERLAY_FS", "-e", "BLK_DEV_LOOP", "-e", "CONFIGFS_FS"])

    # RK3588 display/HDMI stack: VOP2 -> Synopsys DesignWare HDMI-QP -> Samsung HDPTX PHY.
    # defconfig enables VOP2 + the HDPTX PHY but NOT the RK3588 HDMI-QP controller, so HDMI
    # stays blank without ROCKCHIP_DW_HDMI_QP (which auto-selects DRM_DW_HDMI_QP). Requires
    # kernel >= v6.13; FBDEV emulation gives a framebuffer console/login on the screen.
    lib.log("Applying config fragment (RK3588 HDMI / DRM display)")
    lib.run([cfg_tool, "--file", dotconfig,
             "-m", "DRM_ROCKCHIP", "-e", "ROCKCHIP_VOP2", "-e", "ROCKCHIP_DW_HDMI_QP",
             "-m", "PHY_ROCKCHIP_SAMSUNG_HDPTX", "-e", "DRM_FBDEV_EMULATION"])
    kmake("olddefconfig")

    lib.log(f"Building Image + dtbs + modules (-j{lib.NPROC})")
    kmake(f"-j{lib.NPROC}", "Image", "dtbs", "modules")

    krel = kmake("-s", "kernelrelease", capture=True).stdout.strip()
    lib.log(f"Kernel release: {krel}")

    # Install modules into a clean staging tree.
    if modstage.exists():
        shutil.rmtree(modstage)
    modstage.mkdir(parents=True)
    kmake(f"INSTALL_MOD_PATH={modstage}", "modules_install")

    # Collect artifacts for the rootfs (P3) and image (P4) parts.
    dtb_name = Path(CFG.board.kernel_dtb).name
    shutil.copyfile(kdir / "arch/arm64/boot/Image", kout / "Image")
    shutil.copyfile(kdir / "arch/arm64/boot/dts" / CFG.board.kernel_dtb, kout / dtb_name)
    (kout / "kernel-release.txt").write_text(krel + "\n")
    lib.run(["tar", "-C", modstage, "-czf", kout / "modules.tar.gz", "lib/modules"])

    lib.log("Kernel artifacts:")
    lib.run(["ls", "-lh", kout])
    lib.log("P2 complete.")
