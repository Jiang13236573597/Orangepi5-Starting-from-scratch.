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
| Kernel | 主线 Linux（RK3588 HDMI 需 ≥v6.13） | v6.13 |
| RootFS | Ubuntu（debootstrap） | noble 24.04 / arm64 |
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
| p1 | `rootfs_a` | 32768–4227071 | 2.0 GiB | 槽 A，**已灌入**（含 /boot） |
| p2 | `rootfs_b` | 4227072–8421375 | 2.0 GiB | 槽 B，空，**RAUC 首次升级填充** |
| p3 | `data` | 8421376–9437150 | 496 MiB | 共享数据，**首启自动扩容填满整卡** + `x-systemd.makefs` 格式化 |

> **设计简化**：取消独立 boot 分区，每个 rootfs 槽自带 `/boot`（Image + dtb）；槽选择逻辑放进 U-Boot env，RAUC 通过 `fw_setenv` 管理。

---

## 4. 构建环境准备（Phase 0）

主机：Apple Silicon，macOS 26.5.1，已装 Homebrew。

```bash
# 1) 安装开源容器运行时
brew install colima docker
colima start --arch aarch64 --cpu 6 --memory 10 --disk 60   # 原生 arm64 VM

# 2) 构建构建镜像
docker build -t opi5-build ./build/docker

# 3) rootfs 暂存用的命名卷（真实 ext4，支持 mknod/chown）
docker volume create opi5-state
```

### 容器内工具链（验证结果）
```
native gcc target: aarch64-linux-gnu     gcc 13.3.0 / make 4.3 / dtc 1.7.0
debootstrap 1.0.134   rauc 1.11.3   nproc 6
```

### 容器运行约定

**推荐：一条命令**——[build.sh](../build.sh)（主机端）封装了 docker 参数（自动建镜像/卷、按需加 `--privileged`），无需再区分两套参数：
```bash
./build.sh all                 # 一键全量：bootloader→uboot→kernel→rootfs→app→image→rauc
./build.sh bootloader          # 单个部分
./build.sh kernel rootfs       # 多个部分（按序执行）
./build.sh env                 # 打印配置
./build.sh flash /dev/diskN    # 烧录镜像到 SD（macOS；含确认与自动 unmount/eject）
./build.sh sim systemd         # 起 app 层模拟（systemd + 弹窗）
./build.sh shell               # 进构建容器（/work=项目, /state=rootfs 卷）
./build.sh clean [target]      # 清理：artifacts(默认)|cache|output|volume|images|all
```

> 为什么能统一？原本「编译类（bootloader/uboot/kernel）」与「rootfs/镜像类」需要两套 docker
> 参数；其实 `--privileged` 和命名卷对编译阶段只是**无害的超集**（用不到也不影响），所以完全
> 可以用一套统一参数跑 `all`。wrapper 内部就是这一条（仅当所选部分含 `rootfs` 时才加 `--privileged`）：
> ```bash
> docker run --rm --privileged -e STATE_DIR=/state -v opi5-state:/state \
>   -v "$PWD":/work -w /work opi5-build bash -lc './build/build.sh all'
> ```

进容器手动逐条跑 / 自检工具链：
```bash
docker run --rm -it --privileged -e STATE_DIR=/state -v opi5-state:/state \
  -v "$PWD":/work -w /work opi5-build bash
# 进入后：
./build/build.sh bootloader
# 工具链自检：
./build/build.sh env; gcc -dumpmachine; make --version | head -1; dtc --version; rauc --version; nproc
```

---

## 5. 项目结构

```
orangepi/
├── config.env                  # 单一配置源：版本/分区/偏移
├── build.sh                    # 主机端一键封装：./build.sh all（自动 docker 参数）
├── bootloader/build.sh         # ① DDR(rkbin) + TF-A BL31 -> .cache/firmware/
├── uboot/                      # ② U-Boot(env-in-MMC)
│   ├── build.sh                #    -> output/{idbloader.img,u-boot.itb}
│   └── env/uboot-env.txt       #    A/B 启动 env（BOOT_ORDER/BOOT_x_LEFT + 回滚）
├── kernel/build.sh             # ③ Image + dtb + modules
├── rootfs/build.sh             # ④ Ubuntu(debootstrap) -> 命名卷 rootfs
├── app/                        # ⑤ 应用
│   ├── apps/<name>/{bin,*.service,overlay}
│   ├── install-apps.sh         #    把 apps/* 装进 rootfs
│   └── README.md
├── build/                      # ⑥ 编排 + 集成 + 容器 + 证书
│   ├── build.sh                #    编排器：env|bootloader|uboot|kernel|rootfs|app|image|rauc|all
│   ├── lib.sh                  #    公共函数 + 加载 config + STATE_DIR
│   ├── image.sh  rauc.sh       #    GPT A/B 镜像组装 / RAUC 升级包
│   ├── docker/Dockerfile       #    ubuntu:24.04 构建环境 + ubuntu-keyring
│   └── certs/                  #    RAUC 签名密钥（gitignore，勿泄露）
├── rk3588_docker_simulation/   # app 层 Docker 模拟（调试）
├── output/                     # 最终镜像/包（gitignore）
└── .cache/                     # 源码检出 + 中间产物（gitignore）
```

### 关键配置（config.env 摘录）
```bash
UBOOT_REF="v2025.01"        TFA_REF="v2.12.0"        KERNEL_REF="v6.13"
UBUNTU_SUITE="noble"        RKBIN_DDR_GLOB="bin/rk35/rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v*.bin"
IDBLOADER_OFFSET_SECTORS=64    UBOOT_ITB_OFFSET_SECTORS=16384
ENV_OFFSET_BYTES=0xE00000      ENV_SIZE_BYTES=0x8000     PART_START_MIB=16
ROOTFS_SIZE_MIB=2048           IMAGE_SIZE_MIB=4608     # 紧凑镜像~4.5GB，data 首启扩容
```

---

## 6. 分阶段构建

一键全量：主机端 `./build.sh all`（推荐），或容器内 `./build/build.sh all`。各部分说明如下。

### ① bootloader  `./build/build.sh bootloader`
1. 拉取 **rkbin**，定位 DDR TPL blob（`lp5_2400MHz`，`v*` 排除 `eyescan` 调试版）。
2. 拉取并编译 **mainline TF-A**（`make PLAT=rk3588 bl31`）得到 `bl31.elf`。
- **产物**：`.cache/firmware/{ddr.bin, bl31.elf}`（交给 uboot 部分）

### ② uboot  `./build/build.sh uboot`
拉取 **U-Boot**，`make orangepi-5-rk3588s_defconfig`，**叠加 env-in-MMC 配置**后编译：
   ```
   CONFIG_ENV_IS_IN_MMC=y  CONFIG_ENV_OFFSET=0xE00000  CONFIG_ENV_SIZE=0x8000
   CONFIG_SYS_MMC_ENV_DEV=0  CONFIG_CMD_SAVEENV=y  CONFIG_CMD_SETEXPR=y  CONFIG_FS_EXT4=y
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
  --keyring=/usr/share/keyrings/ubuntu-archive-keyring.gpg \
  --components=main,universe \
  --include=systemd-sysv,systemd-resolved,dbus,udev,kmod,iproute2,openssh-server,sudo,\
ca-certificates,e2fsprogs,parted,busybox,libubootenv-tool,u-boot-tools,rauc,squashfs-tools,... \
  noble /state/rootfs http://ports.ubuntu.com/ubuntu-ports
```
随后在 chroot 内配置：解压内核模块、放 `/boot`、生成 RAUC 签名密钥与 `/etc/rauc/{system.conf,keyring.pem}`、`/etc/fw_env.config`、`fstab`、networkd、串口 getty、用户。
- **产物**：`/state/rootfs`（638M，命名卷内）
- SSH 登录：`kaijjian/123456`（sudo）；root 密码 `3597`；`ssh` 开机自启。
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
- **产物**：`output/orangepi5-ab.img.xz`（**139M**，解压后 ~4.5GB 镜像；data 首启扩容填满卡）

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

## 7. 手动逐步构建（命令与参数详解）

`./build/build.sh <part>` 是**编排器**：把 `<part>` 映射到对应组件脚本并执行。

| 子命令 | 实际执行 | 作用 |
|---|---|---|
| `bootloader` | `bootloader/build.sh` | DDR + TF-A BL31 |
| `uboot` | `uboot/build.sh` | U-Boot |
| `kernel` | `kernel/build.sh` | 内核 |
| `rootfs` | `rootfs/build.sh` | 根文件系统 |
| `app` | `app/install-apps.sh` | 装应用 |
| `image` | `build/image.sh` | 组镜像 |
| `rauc` | `build/rauc.sh` | 升级包 |
| `all` | 上述全部（按序） | 一键 |
| `env` / `help` | — | 打印配置 / 帮助（主机也能跑）|

> 除 `env`/`help` 外，所有部分都必须在 **opi5-build 容器内**运行（用到 make/debootstrap/nproc 等）。主机端用 [build.sh](../build.sh)（`./build.sh <part...>`）会自动进容器，无需手写 docker 命令；下面逐步展开的 `docker run …` 即 wrapper 内部所做。

### docker run 包装与参数

```bash
docker run --rm [--privileged] [-e STATE_DIR=/state -v opi5-state:/state] \
  -v "$PWD":/work -w /work opi5-build bash -lc './build/build.sh <part>'
```

| 参数 | 作用 | 何时需要 |
|---|---|---|
| `--rm` | 退出即删容器，不留垃圾 | 总是 |
| `-v "$PWD":/work` | 项目挂到容器 `/work` | 总是 |
| `-w /work` | 设容器工作目录 | 总是 |
| `bash -lc '...'` | 以登录 shell 执行命令 | 总是 |
| `--privileged` | 允许 chroot + 挂载 /proc /sys /dev | **仅 rootfs** |
| `-e STATE_DIR=/state` | 让脚本把 rootfs/镜像暂存写到卷（真实 ext4） | rootfs/app/image/rauc |
| `-v opi5-state:/state` | 挂载命名卷 | rootfs/app/image/rauc |

**交互式**（进容器逐条跑，最方便调试）：
```bash
docker run --rm -it --privileged -e STATE_DIR=/state -v opi5-state:/state \
  -v "$PWD":/work -w /work opi5-build bash
# 进入后：
./build/build.sh bootloader
./build/build.sh uboot
# ...
```

### 步骤 1 — bootloader
```bash
docker run --rm -v "$PWD":/work -w /work opi5-build \
  bash -lc './build/build.sh bootloader'
```
`./build/build.sh bootloader` → 运行 `bootloader/build.sh`，依次：
1. `fetch_git` 浅克隆 **rkbin** → `.cache/rkbin`。
2. glob 匹配 DDR blob（`rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v*.bin`），`sort -V | tail -1` 取最新版 → 复制为 `.cache/firmware/ddr.bin`。
3. `fetch_git` **TF-A**(v2.12.0) → `make PLAT=rk3588 bl31 -j$NPROC` → 复制为 `.cache/firmware/bl31.elf`。
   - `PLAT=rk3588`：目标 SoC 平台；`bl31`：只编 BL31 目标；`-j$NPROC`：并行编译。
   - 想省编译：config.env 里设 `USE_RKBIN_BL31=1` 改用 rkbin 预编译 BL31。
- **产物**：`.cache/firmware/{ddr.bin, bl31.elf}`（交给 uboot）

### 步骤 2 — uboot
```bash
docker run --rm -v "$PWD":/work -w /work opi5-build \
  bash -lc './build/build.sh uboot'
```
`uboot/build.sh`：
1. 校验 `.cache/firmware/{ddr.bin,bl31.elf}` 存在（否则提示先跑 bootloader）。
2. `fetch_git` **U-Boot**(v2025.01) → `make orangepi-5-rk3588s_defconfig`。
3. `scripts/config` 叠加 **env-in-MMC**（让 `saveenv` 能持久化 A/B 状态）：
   - `-e ENV_IS_IN_MMC` / `-d ENV_IS_NOWHERE`：env 存 SD/eMMC。
   - `--set-val ENV_OFFSET 0xE00000` `ENV_SIZE 0x8000`：env 位置/大小（须与镜像一致）。
   - `--set-val SYS_MMC_ENV_DEV 0`：env 所在 mmc 设备号（**本板 SD=0**，无 eMMC，DTS `mmc0 = &sdmmc`）。
   - `-e CMD_EXT4 -e FS_EXT4`（`ext4load` 读内核）、`-e CMD_SETEXPR`（A/B 脚本做减法）、`-e CMD_SAVEENV`（持久化命令）。
4. `make olddefconfig` 固化配置。
5. `make -j$NPROC BL31=.../bl31.elf ROCKCHIP_TPL=.../ddr.bin`：binman 组装
   - `ROCKCHIP_TPL`(DDR) → `idbloader.img`（TPL+SPL）
   - `BL31` → `u-boot.itb`（FIT：BL31 + U-Boot + DTB）
- **产物**：`output/{idbloader.img, u-boot.itb}`

### 步骤 3 — kernel
```bash
docker run --rm -v "$PWD":/work -w /work opi5-build \
  bash -lc './build/build.sh kernel'
```
`kernel/build.sh`：
1. `fetch_git` **Linux**(v6.13)。
2. `make ARCH=arm64 defconfig`。
3. `scripts/config` 叠加 `EXT4_FS/SQUASHFS/SQUASHFS_XZ/ZSTD/OVERLAY_FS/BLK_DEV_LOOP/CONFIGFS_FS`（RAUC 与 rootfs 需要）+ `ROCKCHIP_DW_HDMI_QP/ROCKCHIP_VOP2/PHY_ROCKCHIP_SAMSUNG_HDPTX`（RK3588 HDMI 显示）→ `olddefconfig`。
4. `make -j$NPROC Image dtbs modules`。
5. `make INSTALL_MOD_PATH=staging modules_install` → `tar` 成 `modules.tar.gz`。
   - `ARCH=arm64`：目标架构；`CROSS_COMPILE` 为空（原生 aarch64 编译）。
- **产物**：`output/kernel/{Image, rk3588s-orangepi-5.dtb, modules.tar.gz, kernel-release.txt}`

### 步骤 4 — rootfs（需 `--privileged` + 卷）
```bash
docker run --rm --privileged -e STATE_DIR=/state -v opi5-state:/state \
  -v "$PWD":/work -w /work opi5-build \
  bash -lc './build/build.sh rootfs'
```
`rootfs/build.sh`（root + privileged，因 chroot/挂载）：
1. `debootstrap --arch=arm64 --variant=minbase --keyring=... --components=main,universe --include=<pkgs> noble /state/rootfs <mirror>`
   - `--variant=minbase`：最小基础系统；`--include=`：一次装 systemd/openssh-server/sudo/rauc/busybox…；`--components=main,universe`：universe 提供 rauc/htop/libubootenv-tool 等；`--keyring=`：**强制校验** Ubuntu 归档签名。
2. 解压 `modules.tar.gz`；放 `/boot/{Image,dtb}`。
3. 生成/复用 RAUC 密钥（`build/certs/`）；写 `/etc/rauc/{system.conf,keyring.pem}` 与 `/etc/fw_env.config`。
4. 写 `hostname/hosts/fstab`（data 用 `x-systemd.makefs` 首启格式化）、networkd(DHCP)。
5. chroot 配置用户/服务：`useradd -G sudo,dialout kaijjian` + `chpasswd`(123456)；`echo root:3597 | chpasswd`；`systemctl enable ssh systemd-networkd systemd-resolved serial-getty@ttyS2`；`depmod -a`。
6. 清 apt 缓存瘦身。
- **产物**：`/state/rootfs`（命名卷内）

### 步骤 5 — app
```bash
docker run --rm -e STATE_DIR=/state -v opi5-state:/state \
  -v "$PWD":/work -w /work opi5-build \
  bash -lc './build/build.sh app'
```
`app/install-apps.sh`：遍历 `app/apps/*/`，每个 app：`bin/*`→`/usr/local/bin`(755)；`*.service`→`/etc/systemd/system` 并建 `multi-user.target.wants` 软链（开机自启）；`overlay/`→根叠加。
- **产物**：apps 装入 `/state/rootfs`（示例 `hello` 每 10s 打印心跳）

### 步骤 6 — image
```bash
docker run --rm -e STATE_DIR=/state -v opi5-state:/state \
  -v "$PWD":/work -w /work opi5-build \
  bash -lc './build/build.sh image'
```
`build/image.sh`（无需 loop/privileged）：
1. `mke2fs -F -t ext4 -d /state/rootfs rootfs_a.ext4`：`-d` 直接从目录填 ext4（保留属主/设备节点）。
2. `mkenvimage -s 0x8000`：把 `uboot/env/uboot-env.txt`（去注释）编译成带 CRC 的 env 镜像。
3. `truncate` 空盘 → `sgdisk`：`-n` 建分区、`-c` 设 PARTLABEL、`-t 8300` Linux fs。
4. `dd conv=notrunc,sparse`：写 idbloader@s64、u-boot.itb@s16384、env@0xE00000、rootfs_a@p1。
5. `xz -T0 -2` 压缩。
- **产物**：`output/orangepi5-ab.img.xz`

### 步骤 7 — rauc
```bash
docker run --rm -e STATE_DIR=/state -v opi5-state:/state \
  -v "$PWD":/work -w /work opi5-build \
  bash -lc './build/build.sh rauc'
```
`build/rauc.sh`：
1. `tar --numeric-owner --xattrs -C /state/rootfs -cf rootfs.tar .`。
2. 写 `manifest.raucm`（`compatible` / `version` / `format=plain` / `image.rootfs=rootfs.tar`）。
3. `rauc bundle --cert=build/certs/ca.cert.pem --key=build/certs/ca.key.pem <dir> output/orangepi5-update.raucb`（签名）。
4. `rauc info --keyring=...` 验签。
- **产物**：`output/orangepi5-update.raucb`

### 一键全量
主机端一条命令（推荐，等价于下面的 docker 命令）：
```bash
./build.sh all
```
或显式 docker：
```bash
docker run --rm --privileged -e STATE_DIR=/state -v opi5-state:/state \
  -v "$PWD":/work -w /work opi5-build bash -lc './build/build.sh all'
```
`all` = bootloader → uboot → kernel → rootfs → app → image → rauc（用 `--privileged`，因 rootfs 阶段需要）。首次全量约 30 分钟（内核 modules 最久）；后续增量（`.cache` 缓存检出）快得多。

---

## 8. 最终产物（output/）

| 文件 | 大小 | 说明 |
|---|---|---|
| `orangepi5-ab.img.xz` | 139M | **可烧录 A/B 系统镜像**（~4.5GB，烧录快） |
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

## 9. Phase 6 — 烧录与启动测试（硬件）

### 烧录（macOS）
一条命令（推荐，含确认提示 + 自动 unmount/eject）：
```bash
./build.sh flash /dev/diskN        # 先用 diskutil list 找到 SD 卡的 diskN
```
或手动：
```bash
diskutil list
diskutil unmountDisk /dev/diskN
xz -dc output/orangepi5-ab.img.xz | sudo dd of=/dev/rdiskN bs=4m
sync
```
（或用 balenaEtcher 直接选 `.xz`）

> **卡容量自适应**：镜像仅 ~4.5GB（烧录快），烧到更大的卡（如 32/64GB）后，`data` 分区会在**首启自动扩容**（`grow-data.service`：`growpart` + `resize2fs`）填满整卡——无需手动、无需改分区大小。

### 串口与首启
- UART2，**1500000 8N1**。应看到 U-Boot `Boot slot A, N attempts left` → 内核启动 → SSH/串口登录 `kaijjian/123456`。

### A/B 升级 + 回滚验证（板上）
```bash
rauc status                         # booted=A
rauc install orangepi5-update.raucb # 写 B 槽，设 BOOT_ORDER="B A", BOOT_B_LEFT=3
reboot                              # 进入 B
rauc status mark-good               # B 正常→锁定；若 B 连续失败3次→自动回滚 A
fw_printenv BOOT_ORDER BOOT_A_LEFT BOOT_B_LEFT
```

### 首启需重点核对
1. **SD 设备号 = 0（已上板确认）**：本板无 eMMC，DTS `mmc0 = &sdmmc`，故 SD 在 U-Boot 为 `mmc 0`、Linux 为 `mmcblk0`。三处必须一致：`uboot/build.sh` 的 `SYS_MMC_ENV_DEV=0`、`uboot/env/uboot-env.txt` 的 `mmcdev=0`、rootfs `/etc/fw_env.config` 的 `/dev/mmcblk0`。若设成 1 → U-Boot `MMC Device 1 not found` → 回落默认 distro 启动 → `Boot failed (err=-14)`。
2. **`saveenv` 是否成功**：`CONFIG_SYS_MMC_ENV_DEV=0` 须与实际 SD 设备一致，否则 A/B 计数无法持久化。
3. **板载 SPI 残留引导**：若 BootROM 从 SPI 的厂商 bootloader（如 `U-Boot SPL 2017.09-orangepi`）启动，它会再从 SD 的 `0x4000` 扇区加载我们的 `u-boot.itb`，链路仍可用；如需纯 SD 启动可擦除 SPI。

---

## 10. 构建过程关键踩坑与修复

| 问题 | 现象 | 修复 |
|---|---|---|
| DDR blob 文件名 | glob 匹配不到 `2736MHz` | 实为 `lp5_2400MHz`；`v*` 排除 `eyescan` |
| 供应链安全 | debootstrap `Cannot check Release signature` | 镜像加 `ubuntu-keyring` + `--keyring=` 强制验签 |
| **virtiofs 不支持 mknod/chown** | debootstrap `tar failed`（解包 apt） | rootfs 改建于 **Docker 命名卷** `opi5-state`（真实 ext4），引入 `STATE_DIR` |
| systemd-resolved | `systemctl enable` 报 unit 不存在 | noble 中为独立包，加入 `--include` |
| arm64 包源 | debootstrap `Couldn't download ... Packages` | Ubuntu arm64 在 `ports.ubuntu.com/ubuntu-ports`（非 `archive.ubuntu.com`）；`rauc/htop` 等在 `universe`，加 `--components=main,universe` |
| mkenvimage 缺失 | `command not found` | 用 U-Boot 编译产物 `build/u-boot/tools/mkenvimage` |
| 容器内 loop 分区 | `losetup -P` 不建分区节点 | 验证用 `mount -o loop,offset=$((sector*512))` |
| HDMI 无显示 | 串口/SSH 正常，屏幕全黑 | v6.12 无 RK3588 显示支持（驱动+DT 均缺）；`KERNEL_REF≥v6.13` + `-e ROCKCHIP_DW_HDMI_QP`；`console=tty1` 让启动日志上屏 |
| rauc info | virtiofs 报 `unsafe filesystem` | 先复制到 `/tmp`（真实 fs）再 `rauc info` |
| 长构建无输出 | sync 终端不回显 | `tee` 写日志 + `grep` 查完成标记，或用 async 模式 |

> 实测耗时（native arm64）：P1 ~2 min，P2 内核全量 modules ~26 min，P3/P4/P5 各数分钟。

---

## 11. Phase 7 — 可选加固（未实施）

- **Verified Boot**：FIT 镜像签名 + U-Boot 校验公钥；rootfs dm-verity。
- **OP-TEE**：构建 BL32（`TEE=rkbin/rk3588_tee.bin` 重编 U-Boot）启用安全世界。
- **OTA 分发**：搭建 `.raucb` 分发服务 + 设备端定时拉取/校验。
- **稳定内核版本**：`CONFIG_LOCALVERSION_AUTO=n` 去掉 `-dirty` 后缀。

---

## 12. 安全说明

- `build/certs/ca.key.pem` 为**签名私钥**，已 `.gitignore`，**切勿提交或泄露**；生产环境应使用受保护的 CA 与 HSM。
- 登录 `kaijjian/123456`、root `3597` 为**弱口令开发默认值**（可用 `ROOTFS_PASSWORD`/`ROOT_PASSWORD` env 覆盖）；量产前务必改强口令、改用 SSH 密钥并禁用密码登录。
- debootstrap 已启用 Debian 归档**签名校验**，保证软件包供应链完整性。
