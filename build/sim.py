"""App-layer Docker simulation — Python port of rk3588_docker_simulation/{build.sh,run.sh}.

Builds rk3588-sim:{base,latest} from the built rootfs and runs it (shell/systemd/popup).
Host-side only (Docker + macOS osascript popup). Invoked via `make.py sim [...]`.
"""
from __future__ import annotations

import os
import shlex
import subprocess
from shutil import which

from . import lib

BUILDER = "opi5-build"
VOLUME = "opi5-state"
IMAGE = "rk3588-sim:latest"
NAME = "rk3588-sim"
SIMDIR = lib.ROOT_DIR / "rk3588_docker_simulation"
_NULL = subprocess.DEVNULL


def _die(msg: str):
    print(msg)
    raise SystemExit(1)


def _has_image(ref: str) -> bool:
    return subprocess.run(["docker", "image", "inspect", ref],
                          stdout=_NULL, stderr=_NULL).returncode == 0


def _has_volume(name: str) -> bool:
    return subprocess.run(["docker", "volume", "inspect", name],
                          stdout=_NULL, stderr=_NULL).returncode == 0


def _import_base(producer_cmd: list[str]) -> None:
    """Pipe `producer_cmd` stdout (a rootfs tar) into `docker import` -> rk3588-sim:base."""
    p1 = subprocess.Popen(producer_cmd, stdout=subprocess.PIPE)
    p2 = subprocess.Popen(["docker", "import", "-c", 'CMD ["/bin/bash"]', "-", "rk3588-sim:base"],
                          stdin=p1.stdout)
    p1.stdout.close()
    p2.communicate()
    p1.wait()
    if p1.returncode or p2.returncode:
        _die("[x] docker import failed")


def build_sim(src: str = "volume") -> None:
    """Build rk3588-sim:base (imported rootfs) + rk3588-sim:latest (sim tweaks)."""
    if not _has_image(BUILDER):
        _die(f"[x] builder image '{BUILDER}' missing — build docker/ first")

    if src == "volume":
        if not _has_volume(VOLUME):
            _die(f"[x] volume '{VOLUME}' not found — run the rootfs part first")
        print(f"[*] Streaming {VOLUME}:/state/rootfs -> docker import")
        _import_base(["docker", "run", "--rm", "-v", f"{VOLUME}:/state", BUILDER,
                      "tar", "--numeric-owner", "--xattrs", "-C", "/state/rootfs", "-c", "."])
    elif src in ("bundle", "--bundle"):
        b = lib.ROOT_DIR / "output/orangepi5-update.raucb"
        if not b.is_file():
            _die(f"[x] bundle not found: {b} — run the rauc part first")
        print(f"[*] Extracting rootfs.tar from {b.name} -> docker import")
        inner = ('tmp="$(mktemp -d)"; '
                 'unsquashfs -q -n -d "$tmp/x" /out/orangepi5-update.raucb >/dev/null\n'
                 'cat "$tmp/x/rootfs.tar"')
        _import_base(["docker", "run", "--rm", "-v", f"{lib.ROOT_DIR}/output:/out", BUILDER,
                      "bash", "-lc", inner])
    else:
        _die("usage: make.py sim build [volume|bundle]")

    print("[*] Applying simulation tweaks -> rk3588-sim:latest")
    subprocess.run(["docker", "build", "-t", IMAGE, str(SIMDIR)], check=True)
    print("[+] Done.")
    subprocess.run(["docker", "images", "rk3588-sim"])
    print("    Run a debug shell:  make.py sim")
    print("    Full systemd init:  make.py sim systemd")


def open_log_popup(name: str) -> None:
    """Open a macOS Terminal window following the container's live output."""
    if not which("osascript"):
        print(f"[!] osascript not found (non-macOS?) — skipping popup; "
              f"use: docker exec -it {name} journalctl -f")
        return
    follow = (
        f"echo '== {name} live output (Ctrl-C to stop) =='; "
        f"while ! docker inspect {name} >/dev/null 2>&1; do sleep 1; done; "
        f"if docker exec {name} test -d /run/systemd/system 2>/dev/null; then "
        f"docker exec -it {name} journalctl -b -f -n 1000; else docker logs -f {name}; fi"
    )
    osa = (
        'tell application "Terminal"\n'
        "  activate\n"
        f'  do script "{follow}"\n'
        "  delay 0.3\n"
        "  try\n"
        "    set bounds of front window to {120, 120, 800, 520}\n"
        "  end try\n"
        "end tell"
    )
    r = subprocess.run(["osascript"], input=osa, text=True, stdout=_NULL, stderr=_NULL)
    if r.returncode != 0:
        print("[!] could not open popup window")
    else:
        print(f"[*] Opened live-output popup window for '{name}'")


def run_sim(mode: str = "shell") -> None:
    if not _has_image(IMAGE):
        _die(f"[x] image '{IMAGE}' missing — run make.py sim build first")
    popup = os.environ.get("POPUP", "1")
    extra: list[str] = []
    app_dir = os.environ.get("APP_DIR")
    if app_dir:
        extra += ["-v", f"{app_dir}:/opt/app"]

    if mode in ("--systemd", "systemd"):
        subprocess.run(["docker", "rm", "-f", NAME], stdout=_NULL, stderr=_NULL)
        print(f"[*] Booting systemd init container '{NAME}'")
        subprocess.run(["docker", "run", "-d", "--name", NAME, "--hostname", "orangepi5",
                        "--privileged", "--cgroupns=host",
                        "--tmpfs", "/run", "--tmpfs", "/run/lock",
                        "-v", "/sys/fs/cgroup:/sys/fs/cgroup:rw", *extra, IMAGE, "/sbin/init"],
                       check=True)
        if popup == "1":
            open_log_popup(NAME)
        print(f"    Enter:  docker exec -it {NAME} bash")
        print(f"    Logs :  docker logs -f {NAME}")
        print(f"    Stop :  docker rm -f {NAME}")
    elif mode in ("--popup", "popup"):
        running = subprocess.run(["docker", "ps", "--format", "{{.Names}}"],
                                 capture_output=True, text=True).stdout.split()
        if NAME not in running:
            _die(f"[x] container '{NAME}' not running — start it with: make.py sim systemd")
        open_log_popup(NAME)
    else:  # shell (default)
        subprocess.run(["docker", "rm", "-f", NAME], stdout=_NULL, stderr=_NULL)
        if popup == "1":
            open_log_popup(NAME)
        print("[*] Interactive app-layer shell (exit to quit; output mirrored to popup)")
        os.execvp("docker", ["docker", "run", "-it", "--rm", "--name", NAME,
                             "--hostname", "orangepi5", *extra, IMAGE, "/bin/bash"])


def sim(argv: list[str]) -> None:
    """Dispatch `make.py sim [build|shell|systemd|popup]` (mirror build.sh do_sim)."""
    if not (SIMDIR / "Dockerfile").is_file():
        _die(f"[x] sim dir missing: {SIMDIR}")
    sub = argv[0] if argv else "shell"
    if sub == "build":
        build_sim(argv[1] if len(argv) > 1 else "volume")
        return
    if not _has_image(IMAGE):
        build_sim("volume")
    if sub in ("shell",):
        run_sim("shell")
    elif sub == "systemd":
        run_sim("--systemd")
    elif sub == "popup":
        run_sim("--popup")
    else:
        _die("usage: make.py sim [build|shell|systemd|popup]")
