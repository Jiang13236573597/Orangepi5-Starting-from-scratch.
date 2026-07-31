"""Part orchestration.

Ordered pipeline: bootloader -> uboot -> kernel -> rootfs -> app -> image -> rauc.
Each part is a Python module `build.parts.<name>` exposing `main()`.
"""
from __future__ import annotations

import importlib

from . import lib

# Ordered pipeline.
PARTS = ["bootloader", "uboot", "kernel", "rootfs", "app", "image", "rauc"]


def run_part(name: str) -> None:
    if name not in PARTS:
        lib.die(f"part '{name}' not available (parts: {' '.join(PARTS)})")
    lib.log(f">>> {name}")
    mod = importlib.import_module(f"build.parts.{name}")
    if not hasattr(mod, "main"):
        lib.die(f"part '{name}' module has no main()")
    mod.main()
