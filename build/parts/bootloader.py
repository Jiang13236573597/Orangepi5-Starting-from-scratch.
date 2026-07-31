"""bootloader part — firmware before U-Boot.

DDR-init TPL (rkbin, closed-source, the only mandatory blob) + TF-A BL31 (mainline,
built from source). Outputs -> .cache/firmware/{ddr.bin, bl31.elf}, consumed by the
uboot part. Python port of bootloader/build.sh.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from .. import lib
from ..lib import CFG


def _newest(base: Path, glob: str):
    """Highest version-sorted match for `glob` under `base` (like `ls ... | sort -V | tail -1`)."""
    def vkey(p: Path):
        return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", p.name)]

    matches = list(base.glob(glob))
    return max(matches, key=vkey) if matches else None


def main() -> None:
    tfa_dir = lib.BUILD_DIR / "arm-trusted-firmware"
    rkbin_dir = lib.BUILD_DIR / "rkbin"
    fw_dir = lib.BUILD_DIR / "firmware"
    fw_dir.mkdir(parents=True, exist_ok=True)

    # --- 1) rkbin: DDR-init TPL blob (closed-source, the only mandatory blob) ---
    lib.fetch_git(CFG.rkbin.repo, CFG.rkbin.ref, rkbin_dir)
    ddr = _newest(rkbin_dir, CFG.rkbin.ddr_glob)
    if ddr is None or not ddr.is_file():
        lib.die(f"DDR blob not found: {rkbin_dir}/{CFG.rkbin.ddr_glob}")
    shutil.copyfile(ddr, fw_dir / "ddr.bin")
    lib.log(f"DDR TPL : {ddr.name} -> firmware/ddr.bin")

    # --- 2) BL31: build mainline TF-A, or use the rkbin blob if use_rkbin_bl31 ---
    if CFG.tfa.use_rkbin_bl31:
        bl31 = _newest(rkbin_dir, CFG.rkbin.bl31_glob)
        if bl31 is None or not bl31.is_file():
            lib.die(f"rkbin BL31 not found: {rkbin_dir}/{CFG.rkbin.bl31_glob}")
        lib.log(f"BL31    : {bl31.name} (rkbin)")
    else:
        lib.fetch_git(CFG.tfa.repo, CFG.tfa.ref, tfa_dir)
        lib.log("Building TF-A BL31 (PLAT=rk3588)")
        r = lib.run(
            ["make", "-C", tfa_dir, f"-j{lib.NPROC}",
             f"CROSS_COMPILE={CFG.board.cross_compile}", "PLAT=rk3588", "bl31"],
            env=lib.make_env(), check=False,
        )
        if r.returncode != 0:
            lib.die("TF-A build failed — set use_rkbin_bl31=true in config.toml to fall back")
        bl31 = tfa_dir / "build/rk3588/release/bl31/bl31.elf"
        if not bl31.is_file():
            lib.die(f"TF-A bl31.elf not produced at {bl31}")
        lib.log(f"BL31    : mainline TF-A {CFG.tfa.ref}")
    shutil.copyfile(bl31, fw_dir / "bl31.elf")

    lib.log("bootloader done -> .cache/firmware/{ddr.bin,bl31.elf}")
    lib.run(["ls", "-l", fw_dir / "ddr.bin", fw_dir / "bl31.elf"])
