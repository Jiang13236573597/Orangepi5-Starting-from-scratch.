# RK3588 app-layer simulation image.
#
# The base layer (rk3588-sim:base) is the EXACT Debian arm64 rootfs produced by
# the main build pipeline, imported via `docker import`. Docker shares the host
# kernel, so this simulates the *application / userspace* layer only — for
# debugging app code and services without flashing hardware. On Apple Silicon
# the arm64 userspace runs natively.
FROM rk3588-sim:base

RUN set -eux; \
    # No serial console / virtual TTY / block partitions inside a container:
    rm -f /etc/systemd/system/getty.target.wants/serial-getty@ttyS2.service \
          /etc/systemd/system/getty.target.wants/getty@tty1.service; \
    sed -i '\#by-partlabel/data#d' /etc/fstab; \
    # Mask hardware / host-managed / console units (offline-safe symlink to /dev/null):
    for u in systemd-networkd.service systemd-networkd.socket systemd-resolved.service \
             rauc.service getty@tty1.service console-getty.service; do \
        ln -sf /dev/null "/etc/systemd/system/$u"; \
    done; \
    # NOTE: /etc/resolv.conf is left as-is — Docker bind-mounts its own DNS file
    # onto that path at run time, which shadows the rootfs symlink automatically.
    # Convenience for debugging: unlock root with a dev password and drop the
    # forced first-login password change on the orangepi user.
    echo 'root:rk3588' | chpasswd; passwd -u root || true; \
    chage -d "$(date +%F)" orangepi || true
ENV container=docker
STOPSIGNAL SIGRTMIN+3
CMD ["/bin/bash"]
