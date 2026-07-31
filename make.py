#!/usr/bin/env python3
"""Orange Pi 5 (RK3588S) build entry point — Python port of build.sh.

Run via uv:
  uv run make.py [all]              bootloader -> uboot -> kernel -> rootfs -> app -> image -> rauc
  uv run make.py <part> [part...]   parts: bootloader uboot kernel rootfs app image rauc
  uv run make.py --board <name> ... target board: orangepi-5 (default) | orangepi-5-pro
  uv run make.py env                show resolved config (config.toml)

Also (host-side): flash / sim / shell / clean.
  uv run make.py flash /dev/diskN | sim [...] | shell | clean [target]

On the host this wraps the build in the opi5-build Docker container; inside the
container it dispatches parts directly (build/orchestrator.py).
"""
from __future__ import annotations

import os
import platform
import shlex
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from shutil import which

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def _pop_board_arg() -> None:
    """Pull `--board <name>` / `--board=<name>` out of sys.argv and export OPI5_BOARD
    BEFORE build.lib loads CFG (which reads OPI5_BOARD) — so one flag switches the board.
    """
    argv, out, i = sys.argv[1:], [], 0
    while i < len(argv):
        a = argv[i]
        if a == "--board" and i + 1 < len(argv):
            os.environ["OPI5_BOARD"] = argv[i + 1]; i += 2; continue
        if a.startswith("--board="):
            os.environ["OPI5_BOARD"] = a.split("=", 1)[1]; i += 1; continue
        out.append(a); i += 1
    sys.argv[1:] = out


_pop_board_arg()

from build import lib          # noqa: E402
from build import orchestrator  # noqa: E402
from build import sim as simmod  # noqa: E402

IMAGE = "opi5-build"
VOLUME = "opi5-state"
IMG_XZ = HERE / "output" / "orangepi5-ab.img.xz"
PARTS = orchestrator.PARTS

USAGE = """\
make.py — Orange Pi 5 / RK3588S build entry (run via `uv run make.py`)

Build (wraps the opi5-build container automatically):
  uv run make.py [all]              bootloader -> uboot -> kernel -> rootfs -> app -> image -> rauc
  uv run make.py <part> [part...]   parts: bootloader uboot kernel rootfs app image rauc
  uv run make.py --board <name> ..  target board: orangepi-5 (default) | orangepi-5-pro
  uv run make.py env                show resolved config

Flash / simulation / container (host):
  uv run make.py flash /dev/diskN   flash image to SD (macOS /dev/diskN, Linux /dev/sdX)
  uv run make.py sim [build|shell|systemd|popup]   app-layer Docker simulation
  uv run make.py shell              interactive shell in the build container
  uv run make.py clean [target]     artifacts | cache | output | volume | images | all
"""


def in_container() -> bool:
    return Path("/.dockerenv").exists() or bool(os.environ.get("OPI5_IN_CONTAINER"))


def do_env() -> None:
    lib.log("Resolved configuration (config.toml):")
    with open(HERE / "config.toml", "rb") as f:
        data = tomllib.load(f)
    if os.environ.get("OPI5_BOARD"):   # reflect the --board override in the printout
        for k in ("board", "uboot_defconfig", "kernel_dtb", "compatible"):
            data["board"][k] = getattr(lib.CFG.board, k)
    for section, vals in data.items():
        print(f"[{section}]")
        for k, v in vals.items():
            print(f"  {k} = {v!r}")


def confirm(msg: str) -> None:
    if input(f"[!] {msg} — type 'yes' to continue: ") != "yes":
        print("aborted.")
        raise SystemExit(1)


def _rmtree(p: Path) -> None:
    shutil.rmtree(p, ignore_errors=True)


def do_flash(argv: list[str]) -> None:
    dev = argv[0] if argv else ""
    if not dev:
        print("usage: ./make.py flash <device>   (macOS: /dev/diskN, Linux: /dev/sdX)")
        raise SystemExit(1)
    if not IMG_XZ.is_file():
        print(f"[x] image not found: {IMG_XZ}  (run ./make.py image first)")
        raise SystemExit(1)
    if not Path(dev).exists():
        print(f"[x] device not found: {dev}")
        raise SystemExit(1)
    if not which("xz"):
        print("[x] xz not found (brew install xz)")
        raise SystemExit(1)

    osname = platform.system()
    # Prefer bmaptool: writes only the used blocks (skips the empty rootfs_b / data
    # regions), so a ~4.5 GiB image flashes ~0.7 GiB. Falls back to dd if unavailable.
    bmap = IMG_XZ.with_name(IMG_XZ.name[:-3] + ".bmap")  # orangepi5-ab.img.xz -> .img.bmap
    have_bmap = bool(which("bmaptool")) and bmap.is_file()

    print(f"[!] This will ERASE {dev} and write {IMG_XZ.name}.")
    if have_bmap:
        print("    mode: bmaptool (writes only used blocks, skips empty regions)")
    else:
        print("    mode: full dd (install bmap-tools + rebuild image for a .bmap to flash faster)")
    if osname == "Darwin":
        subprocess.run(f"diskutil info {shlex.quote(dev)} 2>/dev/null | "
                       "grep -E 'Device Node|Media Name|Disk Size' || true", shell=True)
    if input("    Type 'yes' to continue: ") != "yes":
        print("aborted.")
        raise SystemExit(1)

    img = shlex.quote(str(IMG_XZ))

    def _bmap_copy(dst: str) -> bool:
        print("[*] writing with bmaptool copy ...")
        return subprocess.run(["sudo", "bmaptool", "copy", "--bmap", str(bmap),
                               str(IMG_XZ), dst]).returncode == 0

    if osname == "Darwin":
        raw = dev.replace("/dev/disk", "/dev/rdisk")
        subprocess.run(["diskutil", "unmountDisk", dev], check=True)
        if not (have_bmap and _bmap_copy(raw)):
            if have_bmap:
                print("[!] bmaptool failed; falling back to dd ...")
            print("[*] writing with sudo dd (press Ctrl-T for progress) ...")
            subprocess.run(f"xz -dc {img} | sudo dd of={shlex.quote(raw)} bs=4m", shell=True, check=True)
        subprocess.run(["sync"])
        subprocess.run(["diskutil", "eject", dev], check=False)
    else:
        subprocess.run(f'for p in {shlex.quote(dev)}?*; do sudo umount "$p" 2>/dev/null || true; done',
                       shell=True)
        if not (have_bmap and _bmap_copy(dev)):
            if have_bmap:
                print("[!] bmaptool failed; falling back to dd ...")
            print("[*] writing with sudo dd ...")
            subprocess.run(f"xz -dc {img} | sudo dd of={shlex.quote(dev)} bs=4M conv=fsync status=progress",
                           shell=True, check=True)
        subprocess.run(["sync"])
    print(f"[+] flash done -> {dev}")


def do_shell() -> None:
    if not which("docker"):
        print("[x] docker not found")
        raise SystemExit(1)
    if not _image_exists():
        lib.run(["docker", "build", "-t", IMAGE, str(HERE / "build" / "docker")])
    if not _volume_exists():
        lib.run(["docker", "volume", "create", VOLUME], capture=True)
    print(f"[*] entering {IMAGE} (/work = project, /state = rootfs volume). Ctrl-D to exit.")
    os.execvp("docker", ["docker", "run", "--rm", "-it", "--privileged",
                         "-e", "STATE_DIR=/state", "-e", "OPI5_IN_CONTAINER=1",
                         "-v", f"{VOLUME}:/state", "-v", f"{HERE}:/work", "-w", "/work",
                         IMAGE, "bash"])


def do_clean(argv: list[str]) -> None:
    if not (HERE / "build").is_dir():
        print(f"[x] refusing to clean: {HERE} is not the project root")
        raise SystemExit(1)
    what = argv[0] if argv else "artifacts"
    if what == "cache":
        _rmtree(HERE / ".cache")
        print("[+] removed .cache/ (source checkouts + build objects)")
    elif what == "output":
        _rmtree(HERE / "output")
        print("[+] removed output/")
    elif what == "artifacts":
        _rmtree(HERE / ".cache")
        _rmtree(HERE / "output")
        print("[+] removed .cache/ + output/")
    elif what == "volume":
        confirm(f"remove docker volume '{VOLUME}' (rootfs staging)")
        subprocess.run(["docker", "volume", "rm", "-f", VOLUME],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print(f"[+] removed volume {VOLUME}")
    elif what == "images":
        confirm(f"remove docker images ({IMAGE}, rk3588-sim)")
        subprocess.run(["docker", "rmi", "-f", IMAGE, "rk3588-sim:latest", "rk3588-sim:base"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("[+] removed images")
    elif what == "all":
        confirm(f"FULL reset: .cache/ + output/ + volume '{VOLUME}' + images")
        _rmtree(HERE / ".cache")
        _rmtree(HERE / "output")
        subprocess.run(["docker", "volume", "rm", "-f", VOLUME],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(["docker", "rmi", "-f", IMAGE, "rk3588-sim:latest", "rk3588-sim:base"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("[+] full reset done")
    else:
        print("usage: ./make.py clean [artifacts|cache|output|volume|images|all]")
        raise SystemExit(1)


def _image_exists() -> bool:
    return subprocess.run(["docker", "image", "inspect", IMAGE],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def _volume_exists() -> bool:
    return subprocess.run(["docker", "volume", "inspect", VOLUME],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def host_run_parts(parts: list[str]):
    """Wrap the build in the opi5-build container, then `uv run make.py <parts>` inside."""
    if not which("docker"):
        lib.die("docker not found (see doc/rknn3588build.md)")
    if not _image_exists():
        lib.run(["docker", "build", "-t", IMAGE, str(HERE / "build" / "docker")])
    if not _volume_exists():
        lib.run(["docker", "volume", "create", VOLUME], capture=True)
    # --privileged is only needed by rootfs/app (chroot + mounts); add it when the
    # requested parts include them (parity with build.sh).
    priv = ["--privileged"] if any(p in ("rootfs", "app") for p in parts) else []
    board_env = (["-e", f"OPI5_BOARD={os.environ['OPI5_BOARD']}"]
                 if os.environ.get("OPI5_BOARD") else [])
    cmd = [
        "docker", "run", "--rm", *priv,
        "-e", "STATE_DIR=/state", "-e", "OPI5_IN_CONTAINER=1", *board_env,
        "-e", "UV_PROJECT_ENVIRONMENT=/opt/opi5-venv",
        "-v", f"{VOLUME}:/state", "-v", f"{HERE}:/work", "-w", "/work",
        IMAGE, "uv", "run", "make.py", *parts,
    ]
    os.execvp("docker", cmd)


def main(argv: list[str]) -> int:
    if not argv:
        argv = ["all"]
    cmd = argv[0]

    if cmd in ("help", "-h", "--help"):
        print(USAGE)
        return 0
    if cmd == "env":
        do_env()
        return 0
    if cmd == "flash":
        do_flash(argv[1:])
        return 0
    if cmd == "sim":
        simmod.sim(argv[1:])
        return 0
    if cmd == "shell":
        do_shell()
        return 0
    if cmd == "clean":
        do_clean(argv[1:])
        return 0

    # ---- build part(s) ----
    if cmd == "all":
        parts = list(PARTS)
    else:
        parts = argv
        for p in parts:
            if p not in PARTS:
                lib.die(f"unknown part '{p}' (parts: {' '.join(PARTS)} | all | env | help)")

    if in_container():
        for p in parts:
            orchestrator.run_part(p)
        return 0

    host_run_parts(parts)  # execs into docker; does not return
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
