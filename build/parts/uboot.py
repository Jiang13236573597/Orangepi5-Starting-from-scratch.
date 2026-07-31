"""uboot part — mainline U-Boot (env-in-MMC).

Consumes .cache/firmware/{ddr.bin, bl31.elf}; outputs output/{idbloader.img, u-boot.itb}.
A/B boot logic lives in uboot/env/uboot-env.txt (written into the image by the image part).
Python port of uboot/build.sh.
"""
from __future__ import annotations

import shutil

from .. import lib
from ..lib import CFG


def main() -> None:
    uboot_dir = lib.BUILD_DIR / "u-boot"
    fw_dir = lib.BUILD_DIR / "firmware"
    ddr_bin = fw_dir / "ddr.bin"
    bl31 = fw_dir / "bl31.elf"
    if not (ddr_bin.is_file() and bl31.is_file()):
        lib.die(f"Run the bootloader part first (missing {fw_dir}/{{ddr.bin,bl31.elf}})")

    cc = CFG.board.cross_compile
    env = lib.make_env()

    lib.fetch_git(CFG.uboot.repo, CFG.uboot.ref, uboot_dir)
    lib.log(f"Configuring U-Boot: {CFG.board.uboot_defconfig}")
    lib.run(["make", "-C", uboot_dir, f"CROSS_COMPILE={cc}", CFG.board.uboot_defconfig], env=env)

    # Store the U-Boot env in MMC so `saveenv` persists the A/B boot state
    # (BOOT_ORDER / BOOT_x_LEFT) that RAUC manages. Offsets come from config.toml.
    off_hex = f"0x{CFG.storage.env_offset_bytes:X}"
    sz_hex = f"0x{CFG.storage.env_size_bytes:X}"
    lib.log(f"Enabling env-in-MMC (offset {off_hex}, size {sz_hex}, dev 0=SD)")
    cfg_tool = uboot_dir / "scripts/config"
    dotconfig = uboot_dir / ".config"

    def ubcfg(*args):
        lib.run([cfg_tool, "--file", dotconfig, *args])

    ubcfg("-d", "ENV_IS_NOWHERE", "-e", "ENV_IS_IN_MMC")
    ubcfg("--set-val", "ENV_OFFSET", off_hex)
    ubcfg("--set-val", "ENV_SIZE", sz_hex)
    ubcfg("--set-val", "SYS_MMC_ENV_DEV", "0")
    ubcfg("-e", "CMD_EXT4", "-e", "FS_EXT4", "-e", "CMD_SETEXPR", "-e", "CMD_SAVEENV")
    lib.run(["make", "-C", uboot_dir, f"CROSS_COMPILE={cc}", "olddefconfig"], env=env)

    lib.log(f"Building U-Boot (BL31 + ROCKCHIP_TPL, -j{lib.NPROC})")
    lib.run(["make", "-C", uboot_dir, f"-j{lib.NPROC}", f"CROSS_COMPILE={cc}",
             f"BL31={bl31}", f"ROCKCHIP_TPL={ddr_bin}"], env=env)

    for f in ("idbloader.img", "u-boot.itb"):
        src = uboot_dir / f
        if not src.is_file():
            lib.die(f"Missing U-Boot output: {f}")
        shutil.copyfile(src, lib.OUT_DIR / f)
    lib.log(
        f"uboot done -> output/{{idbloader.img,u-boot.itb}} "
        f"(idbloader @ s{CFG.storage.idbloader_offset_sectors}, "
        f"u-boot.itb @ s{CFG.storage.uboot_itb_offset_sectors})"
    )
    lib.run(["ls", "-l", lib.OUT_DIR / "idbloader.img", lib.OUT_DIR / "u-boot.itb"])
