"""app part — install app/apps/<name>/ into the rootfs (STATE_DIR/rootfs).

Per-app conventions:
  bin/*            -> /usr/local/bin/        (+x)
  *.service        -> /etc/systemd/system/   (+ enabled via multi-user.target.wants)
  overlay/         -> /                      (verbatim overlay, e.g. opt/<name>/app.py)
  requirements.txt -> /opt/<name>/{requirements.txt,venv}  (uv venv + deps)
Apps with requirements.txt need root + --privileged. Runs after rootfs, before image.
Python port of app/install-apps.sh.
"""
from __future__ import annotations

import os
import shutil

from .. import lib


def main() -> None:
    apps_dir = lib.ROOT_DIR / "app" / "apps"
    rootfs = lib.STATE_DIR / "rootfs"
    if not rootfs.is_dir():
        lib.die(f"Run the rootfs part first (missing {rootfs}; mount the opi5-state volume)")

    apps = sorted(p for p in apps_dir.iterdir() if p.is_dir())

    # If any app declares python deps, set up a chroot (mounts + DNS) for uv.
    need_venv = any((a / "requirements.txt").is_file() for a in apps)
    mounted = False
    if need_venv:
        if os.geteuid() != 0:
            lib.die("python-venv apps need root + --privileged (use ./make.py app)")
        if not os.access(rootfs / "usr/local/bin/uv", os.X_OK):
            lib.die("uv missing in rootfs — rebuild the rootfs part (adds uv + python3)")
        lib.run(["mount", "-t", "proc", "proc", rootfs / "proc"], check=False)
        lib.run(["mount", "--bind", "/dev", rootfs / "dev"], check=False)
        try:  # DNS so uv can reach PyPI
            shutil.copyfile("/etc/resolv.conf", rootfs / "etc/resolv.conf")
        except OSError:
            pass
        mounted = True

    try:
        count = 0
        for app in apps:
            name = app.name
            lib.log(f"Installing app: {name}")

            bindir = app / "bin"
            if bindir.is_dir():
                for binf in sorted(bindir.iterdir()):
                    if binf.is_file():
                        lib.run(["install", "-Dm755", binf,
                                 rootfs / "usr/local/bin" / binf.name])

            for unit in sorted(app.glob("*.service")):
                if unit.is_file():
                    lib.run(["install", "-Dm644", unit,
                             rootfs / "etc/systemd/system" / unit.name])
                    wants = rootfs / "etc/systemd/system/multi-user.target.wants"
                    wants.mkdir(parents=True, exist_ok=True)
                    lib.run(["ln", "-sf", f"/etc/systemd/system/{unit.name}", wants / unit.name])

            overlay = app / "overlay"
            if overlay.is_dir():
                lib.run(["cp", "-a", f"{overlay}/.", f"{rootfs}/"])

            req = app / "requirements.txt"
            if req.is_file():
                lib.log(f"  -> uv venv + deps for {name}")
                lib.run(["install", "-Dm644", req, rootfs / "opt" / name / "requirements.txt"])
                lib.run(["chroot", rootfs, "/bin/sh", "-e", "-c",
                         "export PATH=/usr/local/bin:/usr/bin:/bin HOME=/root\n"
                         f"uv venv /opt/{name}/venv --python /usr/bin/python3\n"
                         f"uv pip install --python /opt/{name}/venv/bin/python "
                         f"-r /opt/{name}/requirements.txt\n"
                         "rm -rf /root/.cache/uv\n"])
            count += 1
        lib.log(f"app: installed {count} app(s) into {rootfs}")
    finally:
        if mounted:
            lib.run(["umount", "-lf", rootfs / "dev"], check=False, capture=True)
            lib.run(["umount", "-lf", rootfs / "proc"], check=False, capture=True)
