# Native arm64 build environment for Orange Pi 5 (RK3588S).
# On Apple Silicon this image runs natively, so the kernel, U-Boot and TF-A
# compile as native aarch64 (no cross toolchain, no qemu for debootstrap).
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    # toolchain / build basics
    build-essential bc bison flex libssl-dev make gcc g++ \
    git wget curl ca-certificates xz-utils cpio rsync kmod \
    # device tree + U-Boot/TF-A deps
    device-tree-compiler swig \
    python3 python3-dev python3-setuptools python3-pyelftools \
    uuid-dev libgnutls28-dev pkg-config \
    # cross toolchain (redundant on arm64 host, kept for x86_64 host portability)
    gcc-aarch64-linux-gnu g++-aarch64-linux-gnu \
    # rootfs build (debootstrap) + foreign-arch fallback
    debootstrap qemu-user-static binfmt-support \
    # partitioning / image assembly
    parted gdisk dosfstools e2fsprogs mtools kpartx udev fdisk fakeroot sudo \
    # A/B update tooling + bmap (flash only used blocks, skip empty regions)
    rauc squashfs-tools bmap-tools \
    && rm -rf /var/lib/apt/lists/*

# Ubuntu archive keyring so debootstrap can verify the Release signature of the
# Ubuntu suite (supply-chain integrity). Separate layer to keep the cache above.
RUN apt-get update && apt-get install -y --no-install-recommends \
    ubuntu-keyring gnupg \
    && rm -rf /var/lib/apt/lists/*

# uv — Python build-system runner (official static binary), used by make.py:
#   `uv run make.py <part>`. The project venv goes to a container-local path
#   (UV_PROJECT_ENVIRONMENT) rather than the virtiofs /work bind mount, and uv
#   uses only the container's system python3 (no network Python downloads).
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /usr/local/bin/
ENV UV_PROJECT_ENVIRONMENT=/opt/opi5-venv \
    UV_PYTHON_PREFERENCE=only-system \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /work
CMD ["/bin/bash"]
