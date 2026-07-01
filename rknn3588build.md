# Orange Pi 5 (RK3588S) 从 0 到 1 构建：Bootloader + Kernel + RootFS + A/B 升级

本文档记录在 **Apple Silicon macOS** 上，使用 Docker 原生 arm64 容器，从源码完整构建一套
支持 **A/B 双分区升级（RAUC）** 的 Orange Pi 5 系统镜像的全过程，可一键复现。

---

## 1. 目标硬件

| 项 | 值 |
|---|---|
| 板卡 | Orange Pi 5 |
| SoC | Rockchip **RK3588S** |
| CPU | 4×Cortex-A76 (0xd0b) + 4×Cortex-A55 (0xd05)，big.LITTLE |
| 架构 | arm64 / aarch64 |
| DT compatible | `rockchip,rk3588s-orangepi-5` |
| 调试串口 | UART2，**1500000 8N1**（ttyS2） |

---

## 2. 技术栈

| 层 | 选型 | 版本 |
|---|---|---|
| 构建环境 | 本机 Docker（Colima，原生 arm64 容器） | Ubuntu 24.04 |
| DDR 初始化 (TPL) | rkbin（闭源，唯一来源） | `rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.21` |
| BL31 (ATF) | 主线 Trusted Firmware-A（源码编译） | v2.12.0 |
| Bootloader | 主线 U-Boot（env-in-MMC） | v2025.01 |
| Kernel | 主线 Linux LTS | v6.12 |
| RootFS | Debian（debootstrap） | bookworm / arm64 |
| A/B 升级 | RAUC + U-Boot env | rauc 1.11（构建）/ 1.9（目标） |
| 启动介质 | TF/SD 卡 | ≥16GB |

> **关键优势**：Apple Silicon 上 arm64 容器原生运行，内核/U-Boot/TF-A **原生 aarch64 编译**（无需交叉工具链），debootstrap 第二阶段也**无需 qemu**。

---

## 3. 启动链与分区方案

### 启动链
```mermaid
flowchart TD
    A[BootROM BL1] --> B["TPL / DDR 初始化<br/>rkbin blob"]
    B --> C[U-Boot SPL]
    C --> D["ATF BL31<br/>mainline TF-A"]
    D --> E[U-Boot proper BL33]
    E --> F{"读 env @0xE00000<br/>BOOT_ORDER + BOOT_x_LEFT"}
    F -->|slot A| G["rootfs_a p1<br/>/boot/Image + dtb"]
    F -->|slot B| H["rootfs_b p2<br/>RAUC 填充"]
    F -.连续失败超限.-> I[saveenv 回滚另一槽]
```

- `idbloader.img`（TPL+SPL）→ **sector 64 (0x40)**，魔数 `RKNS`
- `u-boot.itb`（BL31+U-Boot+DTB）→ **sector 16384 (0x4000)**，FIT 魔数 `d00dfeed`
- U-Boot env → **0xE00000 (14 MiB)**，大小 0x8000

### 分区布局（GPT，A/B）

| 分区 | PARTLABEL | 扇区 | 大小 | 用途 |
|---|---|---|---|---|
| p1 | `rootfs_a` | 32768–8421375 | 4.0 GiB | 槽 A，**已灌入**（含 /boot） |
| p2 | `rootfs_b` | 8421376–16809983 | 4.0 GiB | 槽 B，空，**RAUC 首次升级填充** |
| p3 | `data` | 16809984–30310366 | 6.4 GiB | 共享数据，首启 `x-systemd.makefs` 格式化 |

> **设计简化**：取消独立 boot 分区，每个 rootfs 槽自带 `/boot`（Image + dtb）；槽选择逻辑放进 U-Boot env，RAUC 通过 `fw_setenv` 管理。

---

## 4. 构建环境准备（Phase 0）

主机：Apple Silicon，macOS 26.5.1，已装 Homebrew。

```bash
# 1) 安装开源容器运行时
brew install colima docker
colima start --arch aarch64 --cpu 6 --memory 10 --disk 60   # 原生 arm64 VM

# 2) 构建构建镜像
docker build -t opi5-build ./docker

# 3) rootfs 暂存用的命名卷（真实 ext4，支持 mknod/chown）
docker volume create opi5-state
```

### 容器内工具链（验证结果）
```
native gcc target: aarch64-linux-gnu     gcc 13.3.0 / make 4.3 / dtc 1.7.0
debootstrap 1.0.134   rauc 1.11.3   nproc 6
```

### 容器运行约定
```bash
# 编译类（P1/P2）—— 普通文件，virtiofs 即可
docker run --rm -v "$PWD":/work -w /work opi5-build bash -lc '...'

e.g.
docker run --name opi5_build --rm -it -v "$PWD":/work -w /work opi5-build:latest bash
docker run --rm -v "$PWD":/work -w /work opi5-build bash -lc '
echo "=== build.sh env ===";
./scripts/build.sh env;
echo "=== toolchain ===";
echo "native gcc target: $(gcc -dumpmachine)";
echo "native gcc: $(gcc --version | head -1)";
echo "cross gcc: $(aarch64-linux-gnu-gcc --version | head -1)";
echo "make: $(make --version | head -1)";
echo "dtc: $(dtc --version)";
echo "debootstrap: $(debootstrap --version)";
echo "rauc: $(rauc --version)";
echo "nproc: $(nproc)";
'

# rootfs/镜像类（P3/P4/P5）—— 需命名卷；P3 还需 --privileged（chroot/挂载）
docker run --rm --privileged -e STATE_DIR=/state -v opi5-state:/state \
  -v "$PWD":/work -w /work opi5-build bash -lc '...'
```

---

## 5. 项目结构

```
orangepi/
├── config.env                  # 单一配置源：版本/分区/偏移
├── bootloader/build.sh         # ① DDR(rkbin) + TF-A BL31 -> .cache/firmware/
├── uboot/                      # ② U-Boot(env-in-MMC)
│   ├── build.sh                #    -> output/{idbloader.img,u-boot.itb}
│   └── env/uboot-env.txt       #    A/B 启动 env（BOOT_ORDER/BOOT_x_LEFT + 回滚）
├── kernel/build.sh             # ③ Image + dtb + modules
├── rootfs/build.sh             # ④ Debian(debootstrap) -> 命名卷 rootfs
├── app/                        # ⑤ 应用
│   ├── apps/<name>/{bin,*.service,overlay}
│   ├── install-apps.sh         #    把 apps/* 装进 rootfs
│   └── README.md
├── build/                      # ⑥ 编排 + 集成 + 容器 + 证书
│   ├── build.sh                #    编排器：env|bootloader|uboot|kernel|rootfs|app|image|rauc|all
│   ├── lib.sh                  #    公共函数 + 加载 config + STATE_DIR
│   ├── image.sh  rauc.sh       #    GPT A/B 镜像组装 / RAUC 升级包
│   ├── docker/Dockerfile       #    ubuntu:24.04 构建环境 + debian-archive-keyring
│   └── certs/                  #    RAUC 签名密钥（gitignore，勿泄露）
├── rk3588_docker_simulation/   # app 层 Docker 模拟（调试）
├── output/                     # 最终镜像/包（gitignore）
└── .cache/                     # 源码检出 + 中间产物（gitignore）
```

### 关键配置（config.env 摘录）
```bash
UBOOT_REF="v2025.01"        TFA_REF="v2.12.0"        KERNEL_REF="v6.12"
DEBIAN_SUITE="bookworm"     RKBIN_DDR_GLOB="bin/rk35/rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v*.bin"
IDBLOADER_OFFSET_SECTORS=64    UBOOT_ITB_OFFSET_SECTORS=16384
ENV_OFFSET_BYTES=0xE00000      ENV_SIZE_BYTES=0x8000     PART_START_MIB=16
ROOTFS_SIZE_MIB=4096           IMAGE_SIZE_MIB=14800
```

---

## 6. 分阶段构建

一键全量：`./build/build.sh all`（容器内）。各部分说明如下。

### ① bootloader  `./build/build.sh bootloader`
1. 拉取 **rkbin**，定位 DDR TPL blob（`lp5_2400MHz`，`v*` 排除 `eyescan` 调试版）。
2. 拉取并编译 **mainline TF-A**（`make PLAT=rk3588 bl31`）得到 `bl31.elf`。
- **产物**：`.cache/firmware/{ddr.bin, bl31.elf}`（交给 uboot 部分）

### ② uboot  `./build/build.sh uboot`
拉取 **U-Boot**，`make orangepi-5-rk3588s_defconfig`，**叠加 env-in-MMC 配置**后编译：
   ```
   CONFIG_ENV_IS_IN_MMC=y  CONFIG_ENV_OFFSET=0xE00000  CONFIG_ENV_SIZE=0x8000
   CONFIG_SYS_MMC_ENV_DEV=1  CONFIG_CMD_SAVEENV=y  CONFIG_CMD_SETEXPR=y  CONFIG_FS_EXT4=y
   make BL31=bl31.elf ROCKCHIP_TPL=rk3588_ddr_*.bin
   ```
- **产物**：`output/idbloader.img`（196K）、`output/u-boot.itb`（1.1M）
- OP-TEE（tee-os / BL32）为**可选**，缺失不影响启动。

### ③ kernel  `./build/build.sh kernel`
```bash
make defconfig
# 叠加：ext4 / squashfs / overlay / loop（RAUC 与 rootfs 需要）
make -j6 Image dtbs modules
make INSTALL_MOD_PATH=staging modules_install
```
- **产物**：`output/kernel/{Image(44M), rk3588s-orangepi-5.dtb(75K), modules.tar.gz(84M), kernel-release.txt}`，KREL = `6.12.0-dirty`
- **已核对内核 .config**（决定能否无 initramfs 从 SD 挂 root）：

| 选项 | 值 | 影响 |
|---|---|---|
| `EXT4_FS` | `=y` | root 直挂 ext4 ✓ |
| `MMC_DW` / `MMC_DW_ROCKCHIP` | `=y` | SD 控制器内建，`rootwait` 能找到卡 ✓ |
| `MMC_SDHCI_OF_DWCMSHC` | `=y` | eMMC 控制器内建 ✓ |
| `DWMAC_ROCKCHIP` / `STMMAC_ETH` | `=m` | 网卡为模块，从 rootfs 加载（不影响本地 root 启动） |

### ④ rootfs  `./build/build.sh rootfs`（需 `--privileged` + 命名卷）
```bash
debootstrap --arch=arm64 --variant=minbase \
  --keyring=/usr/share/keyrings/debian-archive-keyring.gpg \
  --include=systemd-sysv,systemd-resolved,dbus,udev,kmod,iproute2,openssh-server,sudo,\
ca-certificates,e2fsprogs,parted,busybox,libubootenv-tool,u-boot-tools,rauc,squashfs-tools,... \
  bookworm /state/rootfs http://deb.debian.org/debian
```
随后在 chroot 内配置：解压内核模块、放 `/boot`、生成 RAUC 签名密钥与 `/etc/rauc/{system.conf,keyring.pem}`、`/etc/fw_env.config`、`fstab`、networkd、串口 getty、用户。
- **产物**：`/state/rootfs`（638M，命名卷内）
- 登录：`orangepi/orangepi`（首次强制改密），root 锁定。
- RAUC `system.conf` 关键：
  ```
  compatible=orangepi-5-rk3588s     bootloader=uboot
  [slot.rootfs.0] device=/dev/disk/by-partlabel/rootfs_a  type=ext4  bootname=A
  [slot.rootfs.1] device=/dev/disk/by-partlabel/rootfs_b  type=ext4  bootname=B
  ```

### ⑤ app  `./build/build.sh app`
把 `app/apps/<name>/` 安装进 rootfs（`bin/*`→`/usr/local/bin`、`*.service`→开机自启、`overlay/`→根叠加）。示例 `app/apps/hello/` 每 10s 向 journal 打印心跳。顺序 `rootfs → app → image`。

### ⑥ image（build 部分）  `./build/build.sh image`（命名卷，无需 privileged）
全程**不用 loop 设备**：
1. `truncate` + `mke2fs -F -t ext4 -d /state/rootfs` 直接从目录构建 `rootfs_a.ext4`。
2. `.cache/u-boot/tools/mkenvimage` 把 `uboot/env/uboot-env.txt` 编译成 env 镜像。
3. `truncate` 空盘 → `sgdisk` 建 GPT（rootfs_a / rootfs_b / data，设 PARTLABEL）。
4. `dd` 写入 idbloader@s64、u-boot.itb@s16384、env@0xE00000、rootfs_a@p1（`conv=notrunc,sparse`）。
5. `xz -T0` 压缩到 `output/`。
- **产物**：`output/orangepi5-ab.img.xz`（**131M**，14.8GB 稀疏镜像）

### ⑦ rauc（build 部分）  `./build/build.sh rauc`
```bash
tar --numeric-owner --xattrs -C /state/rootfs -cf rootfs.tar .
# manifest.raucm: compatible=orangepi-5-rk3588s, format=plain, image.rootfs=rootfs.tar
rauc bundle --cert=build/certs/ca.cert.pem --key=build/certs/ca.key.pem bundle/ output/...raucb
```
- **产物**：`output/orangepi5-update.raucb`（**179M**），验签结果：
  ```
  Verified detached signature by 'O=OrangePi5, CN=OrangePi5 RAUC Dev'
  Compatible: orangepi-5-rk3588s   Version: 2026.06.30-1   Format: plain
  Image [rootfs]: rootfs.tar  659.8 MB
  ```

---

## 7. 最终产物（output/）

| 文件 | 大小 | 说明 |
|---|---|---|
| `orangepi5-ab.img.xz` | 131M | **可烧录 A/B 系统镜像** |
| `orangepi5-update.raucb` | 179M | **签名 OTA 升级包** |
| `idbloader.img` / `u-boot.itb` | 196K / 1.1M | bootloader |
| `kernel/Image` `kernel/*.dtb` `kernel/modules.tar.gz` | 44M / 75K / 84M | 内核 |
| `build/certs/{ca.cert.pem, ca.key.pem}` | — | 签名密钥（勿泄露） |

### 镜像结构验证（已通过）
| 检查 | 结果 |
|---|---|
| idbloader @ s64 | `52 4b 4e 53` = **"RKNS"** ✓ |
| u-boot.itb @ s16384 | `d0 0d fe ed` = **FIT** ✓ |
| env @ 0xE00000 | CRC 头 + `baudrate=150...` ✓ |
| rootfs_a | /boot/Image+dtb、modules `6.12.0-dirty`、fstab、RAUC 槽 ✓ |

---

## 8. Phase 6 — 烧录与启动测试（硬件）

### 烧录（macOS）
```bash
diskutil list
diskutil unmountDisk /dev/diskN
xz -dc output/orangepi5-ab.img.xz | sudo dd of=/dev/rdiskN bs=4m
sync
```
（或用 balenaEtcher 直接选 `.xz`）

### 串口与首启
- UART2，**1500000 8N1**。应看到 U-Boot `Boot slot A, N attempts left` → 内核启动 → 登录 `orangepi/orangepi`。

### A/B 升级 + 回滚验证（板上）
```bash
rauc status                         # booted=A
rauc install orangepi5-update.raucb # 写 B 槽，设 BOOT_ORDER="B A", BOOT_B_LEFT=3
reboot                              # 进入 B
rauc status mark-good               # B 正常→锁定；若 B 连续失败3次→自动回滚 A
fw_printenv BOOT_ORDER BOOT_A_LEFT BOOT_B_LEFT
```

### 首启需重点核对
1. **SD 设备号**：env 假定 SD = `mmcblk1`（U-Boot `mmc 1`）。若 root 挂载失败，改 `uboot/env/uboot-env.txt` 的 `mmcdev` 与 rootfs 内 `/etc/fw_env.config`，重跑 image。
2. **`saveenv` 是否成功**：`CONFIG_SYS_MMC_ENV_DEV=1` 须与实际 SD 设备一致，否则 A/B 计数无法持久化。

---

## 9. 构建过程关键踩坑与修复

| 问题 | 现象 | 修复 |
|---|---|---|
| DDR blob 文件名 | glob 匹配不到 `2736MHz` | 实为 `lp5_2400MHz`；`v*` 排除 `eyescan` |
| 供应链安全 | debootstrap `Cannot check Release signature` | 镜像加 `debian-archive-keyring` + `--keyring=` 强制验签 |
| **virtiofs 不支持 mknod/chown** | debootstrap `tar failed`（解包 apt） | rootfs 改建于 **Docker 命名卷** `opi5-state`（真实 ext4），引入 `STATE_DIR` |
| systemd-resolved | `systemctl enable` 报 unit 不存在 | bookworm 中为独立包，加入 `--include` |
| mkenvimage 缺失 | `command not found` | 用 U-Boot 编译产物 `build/u-boot/tools/mkenvimage` |
| 容器内 loop 分区 | `losetup -P` 不建分区节点 | 验证用 `mount -o loop,offset=$((sector*512))` |
| rauc info | virtiofs 报 `unsafe filesystem` | 先复制到 `/tmp`（真实 fs）再 `rauc info` |
| 长构建无输出 | sync 终端不回显 | `tee` 写日志 + `grep` 查完成标记，或用 async 模式 |

> 实测耗时（native arm64）：P1 ~2 min，P2 内核全量 modules ~26 min，P3/P4/P5 各数分钟。

---

## 10. Phase 7 — 可选加固（未实施）

- **Verified Boot**：FIT 镜像签名 + U-Boot 校验公钥；rootfs dm-verity。
- **OP-TEE**：构建 BL32（`TEE=rkbin/rk3588_tee.bin` 重编 U-Boot）启用安全世界。
- **data 自动扩容**：首启 `growpart` + `resize2fs` 让 data 用满整卡。
- **OTA 分发**：搭建 `.raucb` 分发服务 + 设备端定时拉取/校验。
- **稳定内核版本**：`CONFIG_LOCALVERSION_AUTO=n` 去掉 `-dirty` 后缀。

---

## 11. 安全说明

- `build/certs/ca.key.pem` 为**签名私钥**，已 `.gitignore`，**切勿提交或泄露**；生产环境应使用受保护的 CA 与 HSM。
- 默认登录 `orangepi/orangepi` 仅为开发默认值，**首次登录强制改密**，root 账户锁定；量产前应改用密钥登录并移除默认密码。
- debootstrap 已启用 Debian 归档**签名校验**，保证软件包供应链完整性。
