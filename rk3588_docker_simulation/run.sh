#!/usr/bin/env bash
# Run the RK3588 app-layer simulation container.
#
#   ./run.sh                 # interactive bash shell into the app layer (default)
#   ./run.sh --systemd       # boot full systemd init (services start as on device)
#   ./run.sh --popup         # open a log window for the already-running container
#   APP_DIR=/path ./run.sh    # also bind-mount your app source at /opt/app
#
# Both shell and --systemd modes pop up a small macOS window showing the
# container's live output (disable with POPUP=0).
# Stop systemd mode with:  docker rm -f rk3588-sim
set -euo pipefail
IMAGE="rk3588-sim:latest"
NAME="rk3588-sim"
MODE="${1:-shell}"
POPUP="${POPUP:-1}"

# Open a small macOS Terminal window that follows the container's console output.
open_log_popup() {
  local name="$1"
  if ! command -v osascript >/dev/null 2>&1; then
    echo "[!] osascript not found (non-macOS?) — skipping popup; use: docker exec -it $name journalctl -f"
    return 0
  fi
  # Wait for the container, then follow the journal if it runs systemd (PID1),
  # otherwise mirror its stdout via docker logs (used by the bash shell mode).
  local follow="echo '== ${name} live output (Ctrl-C to stop) =='; while ! docker inspect ${name} >/dev/null 2>&1; do sleep 1; done; if docker exec ${name} test -d /run/systemd/system 2>/dev/null; then docker exec -it ${name} journalctl -b -f -n 1000; else docker logs -f ${name}; fi"
  osascript >/dev/null 2>&1 <<OSA || echo "[!] could not open popup window"
tell application "Terminal"
  activate
  do script "${follow}"
  delay 0.3
  try
    set bounds of front window to {120, 120, 800, 520}
  end try
end tell
OSA
  echo "[*] Opened live-output popup window for '$name'"
}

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
    [ "$POPUP" = "1" ] && open_log_popup "$NAME"
    echo "    Enter:  docker exec -it $NAME bash"
    echo "    Logs :  docker logs -f $NAME"
    echo "    Stop :  docker rm -f $NAME"
    ;;
  --popup|popup)
    docker ps --format '{{.Names}}' | grep -qx "$NAME" \
      || { echo "[x] container '$NAME' not running — start it with: $0 --systemd"; exit 1; }
    open_log_popup "$NAME"
    ;;
  shell|*)
    docker rm -f "$NAME" >/dev/null 2>&1 || true
    [ "$POPUP" = "1" ] && open_log_popup "$NAME"
    echo "[*] Interactive app-layer shell (exit to quit; output mirrored to popup)"
    exec docker run -it --rm --name "$NAME" --hostname orangepi5 \
      ${EXTRA[@]+"${EXTRA[@]}"} "$IMAGE" /bin/bash
    ;;
esac
