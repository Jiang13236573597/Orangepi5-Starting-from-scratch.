#!/usr/bin/env bash
# app 部分 — 把 app/apps/<name>/ 安装进 rootfs (STATE_DIR/rootfs)。
# 每个 app 目录约定：
#   bin/*       -> /usr/local/bin/        (自动 +x)
#   *.service   -> /etc/systemd/system/   (并开机自启 multi-user.target)
#   overlay/    -> /                      (任意文件原样叠加)
# 顺序：在 rootfs 之后、image 之前（build.sh all 已保证）。
source "$(dirname "$0")/../build/lib.sh"

APPS_DIR="$(cd "$(dirname "$0")" && pwd)/apps"
ROOTFS="${STATE_DIR}/rootfs"
[ -d "$ROOTFS" ] || die "Run the rootfs part first (missing $ROOTFS; mount the opi5-state volume)"

shopt -s nullglob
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
  count=$((count+1))
done
log "app: installed ${count} app(s) into ${ROOTFS}"
