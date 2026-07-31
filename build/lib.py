"""Common build helpers + config loader — Python port of build/lib.sh.

Every part imports from here. Mirrors the shell helpers:
  log/warn/die, fetch_git, run (with `set -e` semantics), paths, NPROC, config.
"""
from __future__ import annotations

import os
import shlex
import subprocess
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

# --- paths (mirror build/lib.sh) ---------------------------------------------
ROOT_DIR = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT_DIR / ".cache"    # source checkouts + intermediate artifacts (gitignored)
OUT_DIR = ROOT_DIR / "output"      # final flashable images (gitignored)
# Rootfs/image staging needs a real Linux fs (mknod/chown/xattrs); the macOS bind
# mount (virtiofs) cannot do that. For rootfs/app/image pass STATE_DIR=/state backed
# by a Docker named volume; otherwise it falls back to BUILD_DIR.
STATE_DIR = Path(os.environ.get("STATE_DIR") or BUILD_DIR)
for _d in (BUILD_DIR, OUT_DIR, STATE_DIR):
    _d.mkdir(parents=True, exist_ok=True)

NPROC = os.cpu_count() or 4


# --- logging (mirror log/warn/die) -------------------------------------------
def log(msg: str) -> None:
    print(f"\033[1;32m[+] {msg}\033[0m")


def warn(msg: str) -> None:
    print(f"\033[1;33m[!] {msg}\033[0m")


def die(msg: str, code: int = 1):
    print(f"\033[1;31m[x] {msg}\033[0m", file=sys.stderr)
    raise SystemExit(code)


# --- config (config.toml -> nested namespace: CFG.<section>.<key>) -----------
def _ns(obj):
    if isinstance(obj, dict):
        return SimpleNamespace(**{k: _ns(v) for k, v in obj.items()})
    return obj


# Known boards for the `--board` flag: name -> (uboot_defconfig, kernel_dtb, compatible).
# All RK3588S; config.toml holds the default. Add a row to support another board.
BOARDS = {
    "orangepi-5":     ("orangepi-5-rk3588s_defconfig",
                       "rockchip/rk3588s-orangepi-5.dtb",     "orangepi-5-rk3588s"),
    "orangepi-5-pro": ("orangepi-5-pro-rk3588s_defconfig",
                       "rockchip/rk3588s-orangepi-5-pro.dtb", "orangepi-5-pro-rk3588s"),
}


def _load_config() -> SimpleNamespace:
    with open(ROOT_DIR / "config.toml", "rb") as f:
        data = tomllib.load(f)
    cfg = _ns(data)
    # Env var CROSS_COMPILE overrides config (parity with config.env ${CROSS_COMPILE:-}).
    env_cc = os.environ.get("CROSS_COMPILE")
    if env_cc is not None:
        cfg.board.cross_compile = env_cc
    # OPI5_BOARD (set by `make.py --board <name>`) overrides the board and derives its
    # U-Boot defconfig / kernel DTB / RAUC compatible, so one flag switches everything.
    board = os.environ.get("OPI5_BOARD")
    if board:
        if board not in BOARDS:
            die(f"unknown board '{board}' (known: {', '.join(BOARDS)}); "
                "add it to BOARDS in build/lib.py or set [board] in config.toml")
        cfg.board.board = board
        cfg.board.uboot_defconfig, cfg.board.kernel_dtb, cfg.board.compatible = BOARDS[board]
    return cfg


CFG = _load_config()


# --- subprocess (mirror `set -euo pipefail` via check=True) -------------------
def _clean_env(env=None) -> dict:
    """Copy of env (default os.environ) with the uv/virtualenv stripped, so build
    subprocesses use the SYSTEM toolchain. U-Boot's binman and some kernel scripts
    run `python3` off PATH and need the system python3 (setuptools / pyelftools),
    NOT the minimal uv venv that `uv run` puts on PATH + VIRTUAL_ENV.
    """
    e = dict(os.environ if env is None else env)
    venv = e.pop("VIRTUAL_ENV", None)
    if venv:
        e["PATH"] = os.pathsep.join(
            p for p in e.get("PATH", "").split(os.pathsep) if p and not p.startswith(venv)
        )
    return e


def run(cmd, *, cwd=None, env=None, check=True, capture=False, text=True, input=None):
    """Run a command.

    cmd: list[str|Path] (no shell) or str (shell=True).
    Non-zero exit -> die() unless check=False (mirrors `set -e`).
    Returns the CompletedProcess.
    """
    shell = isinstance(cmd, str)
    if shell:
        args = cmd
        shown = cmd
    else:
        args = [str(a) for a in cmd]
        shown = " ".join(shlex.quote(a) for a in args)
    proc = subprocess.run(
        args,
        cwd=str(cwd) if cwd else None,
        env=_clean_env(env),
        shell=shell,
        text=text,
        input=input,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )
    if check and proc.returncode != 0:
        if capture and proc.stderr:
            sys.stderr.write(proc.stderr)
        die(f"command failed (exit {proc.returncode}): {shown}")
    return proc


def out(cmd, **kw) -> str:
    """Run a command and return its stripped stdout."""
    return run(cmd, capture=True, **kw).stdout.strip()


# --- git (mirror fetch_git: idempotent shallow checkout) ----------------------
def fetch_git(repo: str, ref: str, dest) -> None:
    dest = Path(dest)
    if (dest / ".git").is_dir():
        log(f"Updating {dest.name} -> {ref}")
        run(["git", "-C", dest, "fetch", "--depth", "1", "origin", ref])
        run(["git", "-C", dest, "checkout", "-q", "FETCH_HEAD"])
    else:
        log(f"Cloning {repo} ({ref})")
        r = run(["git", "clone", "--depth", "1", "--branch", ref, repo, dest],
                check=False, capture=True)
        if r.returncode != 0:
            # Ref may be a raw commit / not a branch|tag: clone then fetch it.
            run(["git", "clone", "--depth", "1", repo, dest])
            run(["git", "-C", dest, "fetch", "--depth", "1", "origin", ref])
            run(["git", "-C", dest, "checkout", "-q", "FETCH_HEAD"])


# --- make env (ARCH + CROSS_COMPILE, like `export` in lib.sh) -----------------
def make_env() -> dict:
    e = os.environ.copy()
    e["ARCH"] = CFG.board.arch
    e["CROSS_COMPILE"] = CFG.board.cross_compile
    return e
