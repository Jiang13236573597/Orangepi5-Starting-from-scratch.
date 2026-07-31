"""image part — assemble a flashable GPT A/B SD image (no loop devices required).

  raw : idbloader @ s64, u-boot.itb @ s16384, U-Boot env @ ENV_OFFSET
  GPT : rootfs_a (populated), rootfs_b (empty -> filled by RAUC), data (makefs on 1st boot)
Output: output/<IMAGE_NAME>.xz (raw image kept in the state volume).
Python port of build/image.sh.
"""
from __future__ import annotations

import os
from pathlib import Path
from shutil import which

from .. import lib
from ..lib import CFG


def _dd(src, dst, seek) -> None:
    lib.run(["dd", f"if={src}", f"of={dst}", "bs=512", f"seek={seek}",
             "conv=notrunc,sparse", "status=none"])


def main() -> None:
    rootfs = lib.STATE_DIR / "rootfs"
    work = lib.STATE_DIR / "image"
    img = work / CFG.image.name
    rootfs_a = work / "rootfs_a.ext4"
    envtxt = lib.ROOT_DIR / "uboot/env/uboot-env.txt"

    for f in (lib.OUT_DIR / "idbloader.img", lib.OUT_DIR / "u-boot.itb", envtxt):
        if not f.is_file():
            lib.die(f"Missing input: {f} (run the uboot part / check uboot/env/uboot-env.txt)")
    if not rootfs.is_dir():
        lib.die(f"Run the rootfs part first (missing {rootfs}; mount the opi5-state volume)")

    work.mkdir(parents=True, exist_ok=True)
    for p in (img, rootfs_a, work / "env.img", work / "env.txt"):
        p.unlink(missing_ok=True)

    rootfs_size = CFG.partition.rootfs_size_mib
    image_size = CFG.image.size_mib

    # --- 1) rootfs_a.ext4 populated from the staging tree ---
    lib.log(f"Building rootfs_a.ext4 ({rootfs_size} MiB) from {rootfs}")
    lib.run(["truncate", "-s", f"{rootfs_size}M", rootfs_a])
    lib.run(["mke2fs", "-F", "-q", "-t", "ext4", "-L", "rootfs_a", "-d", rootfs,
             "-E", "lazy_itable_init=0,lazy_journal_init=0", rootfs_a])

    # --- 2) U-Boot env image (A/B bootcmd); strip comments/blank lines first ---
    lib.log(f"Generating U-Boot env image (size {CFG.storage.env_size_bytes})")
    mkenvimage = lib.BUILD_DIR / "u-boot/tools/mkenvimage"
    if not os.access(mkenvimage, os.X_OK):
        found = which("mkenvimage")
        if not found:
            lib.die("mkenvimage not found (build U-Boot in the uboot part first)")
        mkenvimage = Path(found)
    # Strip comments/blank lines; keep the env's fdtfile in sync with the board DTB
    # (config.toml [board] kernel_dtb) so switching board needs no uboot-env.txt edit.
    fdt_name = Path(CFG.board.kernel_dtb).name
    env_lines = []
    for ln in envtxt.read_text().splitlines():
        if not ln.strip() or ln.lstrip().startswith("#"):
            continue
        if ln.strip().startswith("fdtfile="):
            ln = f"fdtfile={fdt_name}"
        env_lines.append(ln)
    (work / "env.txt").write_text("\n".join(env_lines) + "\n")
    lib.run([mkenvimage, "-s", str(CFG.storage.env_size_bytes),
             "-o", work / "env.img", work / "env.txt"])

    # --- 3) blank image + GPT ---
    lib.log(f"Creating {image_size} MiB image + GPT")
    lib.run(["truncate", "-s", f"{image_size}M", img])
    lib.run(["sgdisk", "-Z", img], capture=True)
    part_start = CFG.storage.part_start_mib
    lib.run(["sgdisk", "-n", f"1:{part_start}MiB:+{rootfs_size}MiB",
             "-c", "1:rootfs_a", "-t", "1:8300", img], capture=True)
    lib.run(["sgdisk", "-n", f"2:0:+{rootfs_size}MiB",
             "-c", "2:rootfs_b", "-t", "2:8300", img], capture=True)
    lib.run(["sgdisk", "-n", "3:0:0", "-c", "3:data", "-t", "3:8300", img], capture=True)
    lib.run(["sgdisk", "-p", img])

    # Read back the real first-sector of partition 1 (robust against alignment).
    info = lib.run(["sgdisk", "-i", "1", img], capture=True).stdout
    p1_start = next((ln.split()[2] for ln in info.splitlines() if "First sector" in ln), "")
    lib.log(f"rootfs_a first sector: {p1_start}")

    # --- 4) write bootloader + env (raw region between GPT and partition 1) ---
    lib.log("Writing idbloader / u-boot.itb / env (raw)")
    _dd(lib.OUT_DIR / "idbloader.img", img, CFG.storage.idbloader_offset_sectors)
    _dd(lib.OUT_DIR / "u-boot.itb", img, CFG.storage.uboot_itb_offset_sectors)
    _dd(work / "env.img", img, CFG.storage.env_offset_bytes // 512)

    # --- 5) write rootfs_a into partition 1 ---
    lib.log("Writing rootfs_a into partition 1")
    _dd(rootfs_a, img, p1_start)

    # --- 6) block map + compress to output ---
    # The raw image is mostly holes: empty rootfs_b (2 GiB), rootfs_a slack, and the
    # data partition. A .bmap lets `bmaptool copy` write ONLY the used blocks (~0.7 GiB)
    # and skip those empty regions, so flashing is far faster. Generated from the sparse
    # raw image BEFORE xz (bmaptool needs the on-disk block layout, not the .xz stream).
    bmap = lib.OUT_DIR / f"{CFG.image.name}.bmap"
    bmap.unlink(missing_ok=True)
    if which("bmaptool"):
        lib.log(f"Generating block map -> {bmap}")
        lib.run(["bmaptool", "create", "-o", bmap, img])
    else:
        lib.warn("bmaptool not found; skipping .bmap (flashing will fall back to full dd)")

    out_xz = lib.OUT_DIR / f"{CFG.image.name}.xz"
    lib.log(f"Compressing -> {out_xz}")
    out_xz.unlink(missing_ok=True)
    lib.run(f"xz -T0 -2 -c '{img}' > '{out_xz}'")

    lib.log("P4 complete.")
    lib.run(["ls", "-lh", out_xz])
    if bmap.is_file():
        lib.run(["ls", "-lh", bmap])
    print(f"  raw image (in volume): {img}")
    print(f"  flash (fast, skips empty blocks): uv run make.py flash /dev/diskN")
    print(f"  flash (fallback dd): xz -dc output/{CFG.image.name}.xz | sudo dd of=/dev/rdiskN bs=4m   "
          "(macOS: diskutil unmountDisk first)")
