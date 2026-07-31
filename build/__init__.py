"""Orange Pi 5 (RK3588S) build system package (Python port of the shell scripts).

Layout:
  build/lib.py           common helpers + config loader (was build/lib.sh)
  build/orchestrator.py  part -> function dispatch (was build/build.sh)
  build/parts/*.py       one module per build part (bootloader, uboot, ...)
The host entry point is ../make.py (was build.sh).
"""
