#!/usr/bin/env bash
# app 部分 — 把 app/apps/<name>/ 安装进 rootfs (STATE_DIR/rootfs)。
# 每个 app 目录约定：
#   bin/*            -> /usr/local/bin/        (自动 +x)
#   *.service        -> /etc/systemd/system/   (并开机自启 multi-user.target)
#   overlay/         -> /                      (任意文件原样叠加, 如 opt/<name>/app.py)
#   requirements.txt -> /opt/<name>/{requirements.txt,venv}  (uv 建 venv 预装依赖)
# 带 requirements.txt 的 app 需 root + --privileged (./build.sh app 会自动加)。
# 顺序：在 rootfs 之后、image 之前（build.sh all 已保证）。
source "$(dirname "$0")/../build/lib.sh"

APPS_DIR="$(cd "$(dirname "$0")" && pwd)/apps"
ROOTFS="${STATE_DIR}/rootfs"
[ -d "$ROOTFS" ] || die "Run the rootfs part first (missing $ROOTFS; mount the opi5-state volume)"

shopt -s nullglob

# If any app declares python deps, set up a chroot (mounts + DNS) for uv.
need_venv=0
for a in "$APPS_DIR"/*/; do [ -f "${a}requirements.txt" ] && need_venv=1; done
if [ "$need_venv" = "1" ]; then
  [ "$(id -u)" -eq 0 ] || die "python-venv apps need root + --privileged (use ./build.sh app)"
  [ -x "$ROOTFS/usr/local/bin/uv" ] || die "uv missing in rootfs — rebuild the rootfs part (adds uv + python3)"
  mount -t proc proc "$ROOTFS/proc" 2>/dev/null || true
  mount --bind /dev "$ROOTFS/dev"  2>/dev/null || true
  cp -f /etc/resolv.conf "$ROOTFS/etc/resolv.conf" 2>/dev/null || true   # DNS so uv can reach PyPI
  cleanup() { umount -lf "$ROOTFS/dev" 2>/dev/null || true; umount -lf "$ROOTFS/proc" 2>/dev/null || true; }
  trap cleanup EXIT
fi

count=0
for app in "$APPS_DIR"/*/; do
  name="$(basename "$app")"
  log "Installing app: ${name}"
  for bin in "${app}bin/"*; do
    [ -f "$bin" ] || continue
    install -Dm755 "$bin" "${ROOTFS}/usr/local/bin/$(basename "$bin")"
  done
  for unit in "${app}"*.service; do
    [ -f "$unit" ] || continue
    install -Dm644 "$unit" "${ROOTFS}/etc/systemd/system/$(basename "$unit")"
    mkdir -p "${ROOTFS}/etc/systemd/system/multi-user.target.wants"
    ln -sf "/etc/systemd/system/$(basename "$unit")" \
       "${ROOTFS}/etc/systemd/system/multi-user.target.wants/$(basename "$unit")"
  done
  [ -d "${app}overlay" ] && cp -a "${app}overlay/." "${ROOTFS}/"

  if [ -f "${app}requirements.txt" ]; then
    log "  -> uv venv + deps for ${name}"
    install -Dm644 "${app}requirements.txt" "${ROOTFS}/opt/${name}/requirements.txt"
    chroot "$ROOTFS" /bin/sh -e -c "
      export PATH=/usr/local/bin:/usr/bin:/bin HOME=/root
      uv venv /opt/${name}/venv --python /usr/bin/python3
      uv pip install --python /opt/${name}/venv/bin/python -r /opt/${name}/requirements.txt
      rm -rf /root/.cache/uv
    "
  fi
  count=$((count+1))
done
log "app: installed ${count} app(s) into ${ROOTFS}"
