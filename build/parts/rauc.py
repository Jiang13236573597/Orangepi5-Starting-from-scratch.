"""rauc part — signed RAUC update bundle (.raucb) from the staged rootfs.

Installing it on the target writes the rootfs to the inactive A/B slot.
Python port of build/rauc.sh.
"""
from __future__ import annotations

import os
from datetime import date
from shutil import which

from .. import lib


def main() -> None:
    rootfs = lib.STATE_DIR / "rootfs"
    bdir = lib.STATE_DIR / "bundle"
    cert = lib.ROOT_DIR / "build/certs/ca.cert.pem"
    key = lib.ROOT_DIR / "build/certs/ca.key.pem"
    bundle = lib.OUT_DIR / "orangepi5-update.raucb"
    version = os.environ.get("BUNDLE_VERSION") or f"{date.today():%Y.%m.%d}-1"

    if not rootfs.is_dir():
        lib.die(f"Run the rootfs part first (missing {rootfs})")
    if not (cert.is_file() and key.is_file()):
        lib.die("Missing RAUC keys (run the rootfs part to generate build/certs/)")
    if not which("rauc"):
        lib.die("rauc not found in container")

    lib.run(["rm", "-rf", bdir])
    bdir.mkdir(parents=True, exist_ok=True)

    # tar of the rootfs (RAUC formats the target slot ext4 and extracts this).
    lib.log("Packing rootfs tar (numeric owner, xattrs)")
    lib.run(["tar", "--numeric-owner", "--xattrs", "--acls", "-C", rootfs,
             "-cf", bdir / "rootfs.tar", "."])

    (bdir / "manifest.raucm").write_text(
        "[update]\n"
        f"compatible={lib.CFG.board.compatible}\n"
        f"version={version}\n"
        "\n"
        "[bundle]\n"
        "format=plain\n"
        "\n"
        "[image.rootfs]\n"
        "filename=rootfs.tar\n"
    )

    lib.log(f"Building + signing bundle -> {bundle} (version {version})")
    bundle.unlink(missing_ok=True)
    lib.run(["rauc", "bundle", f"--cert={cert}", f"--key={key}", bdir, bundle])

    lib.log("Bundle info:")
    lib.run(["rauc", "info", f"--keyring={cert}", bundle], check=False)
    lib.run(["ls", "-lh", bundle])
    lib.log("P5 complete.")
    name = bundle.name
    print(
        "  On-target A/B update + rollback test:\n"
        f"    1) copy {name} to the board, then:  rauc install {name}\n"
        '       -> writes the inactive slot (B), sets BOOT_ORDER="B A", BOOT_B_LEFT=3\n'
        "    2) reboot  -> U-Boot boots slot B (decrementing BOOT_B_LEFT each attempt)\n"
        "    3) if healthy:  rauc status mark-good   (locks slot B, resets attempts)\n"
        "       if slot B fails to boot 3x -> U-Boot auto-rolls back to slot A\n"
        "  Check state on target:  rauc status        fw_printenv BOOT_ORDER BOOT_A_LEFT BOOT_B_LEFT"
    )
