#!/usr/bin/env bash
# Run the RK3588 app-layer simulation container.
#
#   ./run.sh                 # interactive bash shell into the app layer (default)
#   ./run.sh --systemd       # boot full systemd init (services start as on device)
#   APP_DIR=/path ./run.sh    # also bind-mount your app source at /opt/app
#
# Stop systemd mode with:  docker rm -f rk3588-sim
set -euo pipefail
IMAGE="rk3588-sim:latest"
NAME="rk3588-sim"
MODE="${1:-shell}"

docker image inspect "$IMAGE" >/dev/null 2>&1 \
  || { echo "[x] image '$IMAGE' missing — run ./build.sh first"; exit 1; }

EXTRA=()
[ -n "${APP_DIR:-}" ] && EXTRA+=(-v "${APP_DIR}:/opt/app")

case "$MODE" in
  --systemd|systemd)
    docker rm -f "$NAME" >/dev/null 2>&1 || true
    echo "[*] Booting systemd init container '$NAME'"
    docker run -d --name "$NAME" --hostname orangepi5 \
      --privileged --cgroupns=host \
      --tmpfs /run --tmpfs /run/lock -v /sys/fs/cgroup:/sys/fs/cgroup:rw \
      ${EXTRA[@]+"${EXTRA[@]}"} "$IMAGE" /sbin/init
    echo "    Enter:  docker exec -it $NAME bash"
    echo "    Logs :  docker logs -f $NAME"
    echo "    Stop :  docker rm -f $NAME"
    ;;
  shell|*)
    echo "[*] Interactive app-layer shell (exit to quit)"
    exec docker run -it --rm --name "$NAME" --hostname orangepi5 \
      ${EXTRA[@]+"${EXTRA[@]}"} "$IMAGE" /bin/bash
    ;;
esac
