#!/usr/bin/env bash
# Common helpers + config loader. Source this from every phase script.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck disable=SC1091
source "${ROOT_DIR}/config.env"

BUILD_DIR="${ROOT_DIR}/.cache"   # source checkouts + intermediate artifacts (gitignored)
OUT_DIR="${ROOT_DIR}/output"     # final flashable images (gitignored)
# Rootfs/image staging needs a real Linux fs (mknod/chown/xattrs) — the macOS
# bind mount (virtiofs) cannot do that. For rootfs/app/image pass STATE_DIR=/state
# backed by a Docker named volume; otherwise it falls back to BUILD_DIR.
STATE_DIR="${STATE_DIR:-$BUILD_DIR}"
mkdir -p "$BUILD_DIR" "$OUT_DIR" "$STATE_DIR"

log()  { printf '\033[1;32m[+] %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33m[!] %s\033[0m\n' "$*"; }
die()  { printf '\033[1;31m[x] %s\033[0m\n' "$*" >&2; exit 1; }

# Idempotent shallow git checkout of a ref into a destination dir.
fetch_git() {
  local repo="$1" ref="$2" dest="$3"
  if [ -d "${dest}/.git" ]; then
    log "Updating $(basename "$dest") -> ${ref}"
    git -C "$dest" fetch --depth 1 origin "$ref"
    git -C "$dest" checkout -q FETCH_HEAD
  else
    log "Cloning ${repo} (${ref})"
    if ! git clone --depth 1 --branch "$ref" "$repo" "$dest" 2>/dev/null; then
      git clone --depth 1 "$repo" "$dest"
      git -C "$dest" fetch --depth 1 origin "$ref"
      git -C "$dest" checkout -q FETCH_HEAD
    fi
  fi
}

export ARCH CROSS_COMPILE
NPROC="$(nproc 2>/dev/null || sysctl -n hw.ncpu 2>/dev/null || echo 4)"
