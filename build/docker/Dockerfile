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
    # A/B update tooling
    rauc squashfs-tools \
    && rm -rf /var/lib/apt/lists/*

# Debian archive keyring so debootstrap can verify the Release signature of the
# Debian suite (supply-chain integrity). Separate layer to keep the cache above.
RUN apt-get update && apt-get install -y --no-install-recommends \
    debian-archive-keyring gnupg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /work
CMD ["/bin/bash"]
