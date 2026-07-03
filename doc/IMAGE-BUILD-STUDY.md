# Orange Pi 5 (RK3588S) 镜像构建 —— 学习笔记

> 目标：搞懂这套工程是**怎么把一张可烧录的 SD 卡镜像 build 出来的**。
> 本文结合仓库脚本 + `.cache/*.log` 真实构建日志，逐模块拆解：代码在哪、怎么编译、产物是什么、模块之间怎么串起来。
>
> ⚠️ 日志说明：`.cache/` 里的日志是 **2026-06-30 的一次真实构建**，早于最近两处改动（RootFS 由 Debian bookworm 换成 **Ubuntu 24.04 noble**、内核由 **v6.12 升到 v6.13**（为了 RK3588 HDMI））。所以“流程/脚本”按**当前代码**讲，“日志证据”里遇到 `bookworm`/`v6.12`/`14800 MiB` 这些旧值我会标注出来。

---

## 0. 一句话总览

把 7 个相互独立的“部分（part）”按顺序跑完，各自产出中间件，最后由 `image` 部分拼成一张 GPT A/B 镜像：

```
bootloader → uboot → kernel → rootfs → app → image → rauc
   固件        引导    内核    根文件系统  应用   拼镜像   升级包
```

- **单一入口**：主机上 `./build.sh all`（[build.sh](../build.sh)）。
- **全在容器里编译**：`opi5-build` 容器（`FROM ubuntu:24.04`），Apple Silicon 上是**原生 arm64**，所以内核/U-Boot/TF-A 都是**原生 aarch64 编译**（无需交叉工具链），debootstrap 第二阶段也**无需 qemu**。
- **配置单一真源**：所有版本/尺寸/偏移都在 [config.env](../config.env)。

---

## 1. 分层结构：入口 → 编排器 → 各部分脚本

三层调用关系：

```mermaid
flowchart LR
    A["主机 ./build.sh all"] --> B["容器 build/build.sh part 编排器"]
    B --> C1["bootloader/build.sh"]
    B --> C2["uboot/build.sh"]
    B --> C3["kernel/build.sh"]
    B --> C4["rootfs/build.sh"]
    B --> C5["app/install-apps.sh"]
    B --> C6["build/image.sh"]
    B --> C7["build/rauc.sh"]
    C1 --> L["build/lib.sh 公共函数 + config.env"]
    C4 --> L
    C7 --> L
```

> 主机封装内部实际执行的是：`docker run --rm --privileged -e STATE_DIR=/state -v opi5-state:/state -v $PWD:/work -w /work opi5-build bash -lc './build/build.sh <part>'`。

| 层 | 文件 | 职责 |
|---|---|---|
| ① 主机封装 | [build.sh](../build.sh) | 建镜像/建卷、按需加 `--privileged`、`flash`/`sim`/`clean` 等子命令；进容器跑编排器 |
| ② 编排器 | [build/build.sh](../build/build.sh) | `part → 脚本路径` 映射；`all` 时按序 `run` 每个 part |
| ③ 公共库 | [build/lib.sh](../build/lib.sh) | `log/warn/die`、`fetch_git`（浅克隆）、`NPROC`、载入 `config.env`、定义 `BUILD_DIR/OUT_DIR/STATE_DIR` |
| ④ 各部分 | `<part>/build.sh` | 真正干活的 7 个脚本 |

**关键目录约定**（[build/lib.sh](../build/lib.sh)）：

- `ROOT_DIR` = 仓库根
- `BUILD_DIR` = `.cache/`（源码检出 + 中间产物，gitignore）
- `OUT_DIR` = `output/`（最终可烧录产物，gitignore）
- `STATE_DIR` = `/state`（**Docker 命名卷 `opi5-state`**）——rootfs/image 需要真实 ext4（`mknod/chown/xattr`），macOS 的 virtiofs 绑定挂载做不到，所以放命名卷。

**为什么要进容器？** 除 `env`/`help` 外都用到 `make/debootstrap/mke2fs/rauc/nproc` 等 Linux 工具链。`--privileged` 只有 rootfs/app（chroot + bind mount）真正需要，编排器对编译类部分加上也无害，于是统一一套参数跑 `all`。

---

## 2. 配置单一真源 `config.env`

所有脚本 `source` 它。核心变量（当前值）：

| 分类 | 变量 | 值 | 含义 |
|---|---|---|---|
| 板/架构 | `BOARD`/`SOC` | `orangepi-5`/`rk3588s` | 目标板 |
| | `UBOOT_DEFCONFIG` | `orangepi-5-rk3588s_defconfig` | U-Boot 板配置 |
| | `KERNEL_DTB` | `rockchip/rk3588s-orangepi-5.dtb` | 设备树 |
| | `ARCH`/`CROSS_COMPILE` | `arm64`/`空` | 原生 arm64 编译 |
| 固件 | `RKBIN_DDR_GLOB` | `...rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v*.bin` | DDR 初始化 TPL（闭源，唯一来源） |
| | `TFA_REF` | `v2.12.0` | 主线 TF-A（BL31） |
| U-Boot | `UBOOT_REF` | `v2025.01` | 主线 U-Boot |
| 内核 | `KERNEL_REF` | `v6.13` | 主线内核（≥v6.13 才有 RK3588 HDMI） |
| RootFS | `UBUNTU_SUITE`/`UBUNTU_MIRROR` | `noble` / `ports.ubuntu.com/ubuntu-ports` | Ubuntu 24.04，arm64 走 ports |
| | `UBUNTU_COMPONENTS` | `main,universe` | rauc/htop 等在 universe |
| 存储几何 | `IDBLOADER_OFFSET_SECTORS` | `64` (32 KiB) | idbloader 落盘扇区 |
| | `UBOOT_ITB_OFFSET_SECTORS` | `16384` (8 MiB) | u-boot.itb 落盘扇区 |
| | `ENV_OFFSET_BYTES`/`ENV_SIZE_BYTES` | `0xE00000` (14 MiB) / `0x8000` (32 KiB) | U-Boot 环境区 |
| | `PART_START_MIB` | `16` | 第一个 GPT 分区起点 |
| 分区 | `ROOTFS_SIZE_MIB` | `2048` | 每个 A/B 槽 2 GiB |
| | `IMAGE_SIZE_MIB` | `4608` | 紧凑镜像 ~4.5 GiB（data 首启扩容） |

> 📝 日志里是旧值：`ROOTFS_SIZE_MIB=4096`、`IMAGE_SIZE_MIB=14800`（见 [p4-image.log](../.cache/p4-image.log)）。逻辑不变，只是尺寸调小了。

---

## 3. 构建环境镜像（Docker）

代码：[build/docker/Dockerfile](../build/docker/Dockerfile) —— `FROM ubuntu:24.04`，一层大 `apt-get install` 装齐工具链。

**日志证据**（[docker-build.log](../.cache/docker-build.log)）：

```
Step 1/5 : FROM ubuntu:24.04
Step 3/5 : RUN apt-get update && apt-get install -y ...
  build-essential bc bison flex libssl-dev gcc/g++      # 编译基础
  device-tree-compiler swig python3 pyelftools           # DTB + U-Boot/TF-A 依赖
  gcc-aarch64-linux-gnu g++-aarch64-linux-gnu            # 交叉工具链（x86_64 host 回退用）
  debootstrap qemu-user-static binfmt-support            # rootfs 构建
  parted gdisk dosfstools e2fsprogs mtools kpartx fdisk  # 分区/镜像组装
  rauc squashfs-tools                                    # A/B 升级
Get:172 http://ports.ubuntu.com/ubuntu-ports noble/universe arm64 rauc 1.11.3-2  # 容器本身是 arm64
Setting up debootstrap (1.0.134ubuntu1)
```

> 这个容器**只是构建环境**，跟目标机 rootfs（也是 Ubuntu，但独立 debootstrap 出来）是两码事。

---

## 4. 七个构建阶段逐一拆解

> 阶段编号说明：脚本里保留了历史“Phase”命名 `P1–P5`（内核=P2、rootfs=P3、image=P4、rauc=P5），而 `bootloader+uboot` 合起来对应 `P1`。日志文件名 `p1..p5` 与此对应。下面按 `./build.sh <part>` 的 7 个真实粒度来讲。

### ④-1 `bootloader` —— DDR 初始化 TPL + TF-A BL31

- **代码**：[bootloader/build.sh](../bootloader/build.sh)
- **做什么**：准备 U-Boot 之前的两块固件。
  1. **DDR TPL**（`ddr.bin`）：从 `rkbin` 仓库按 glob 选最新版 DDR 初始化 blob。**闭源、唯一来源**，无主线替代。
  2. **BL31**（`bl31.elf`）：默认从 **主线 TF-A** 源码编译 `make PLAT=rk3588 bl31`；`USE_RKBIN_BL31=1` 可回退用 rkbin 预编译 blob。
- **产物**：`.cache/firmware/{ddr.bin, bl31.elf}`
- **日志证据**（[p1-bootloader.log](../.cache/p1-bootloader.log)）：
  ```
  [+] DDR TPL : bin/rk35/rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v1.21.bin
  [+] Building TF-A BL31 (PLAT=rk3588)
  [+] BL31    : mainline TF-A v2.12.0
  ```

### ④-2 `uboot` —— 主线 U-Boot（env 存到 MMC）

- **代码**：[uboot/build.sh](../uboot/build.sh)
- **输入**：上一步的 `ddr.bin` + `bl31.elf`
- **怎么编译**：
  1. `make orangepi-5-rk3588s_defconfig`
  2. 用 `scripts/config` 打开 **env-in-MMC**（关 `ENV_IS_NOWHERE`、开 `ENV_IS_IN_MMC`，设 `ENV_OFFSET/ENV_SIZE/SYS_MMC_ENV_DEV=0`，开 `CMD_EXT4/FS_EXT4/CMD_SETEXPR/CMD_SAVEENV`）→ `olddefconfig`。这样 U-Boot 的 `saveenv` 能把 RAUC 管理的 A/B 状态（`BOOT_ORDER/BOOT_x_LEFT`）持久化到 SD。
  3. `make BL31=$bl31.elf ROCKCHIP_TPL=$ddr.bin`：把 DDR TPL 和 BL31 打进最终镜像。
- **产物**：`output/{idbloader.img, u-boot.itb}`
  - `idbloader.img` = **TPL(DDR) + SPL**（落盘 s64）
  - `u-boot.itb` = **BL31 + U-Boot proper + DTB** 的 FIT 镜像（落盘 s16384）
- **日志证据**（[p1-bootloader.log](../.cache/p1-bootloader.log)，与 bootloader 同一次运行）：
  ```
  [+] Configuring U-Boot: orangepi-5-rk3588s_defconfig
  [+] Enabling env-in-MMC (offset 0xE00000, size 0x8000, dev 1=SD)   ← 旧日志误设 dev 1，后修为 dev 0
  [+] Building U-Boot (BL31 + ROCKCHIP_TPL, -j6)
    CC      arch/arm/mach-rockchip/rk3588/rk3588.o ...
  ```

### ④-3 `kernel` —— 主线 Linux：Image + DTB + 模块

- **代码**：[kernel/build.sh](../kernel/build.sh)
- **怎么编译**：
  1. `fetch_git` 浅克隆 `KERNEL_REF`（当前 v6.13）到 `.cache/linux`。
  2. `make ARCH=arm64 defconfig`（通用 arm64 defconfig）。
  3. **叠加 config fragment**（`scripts/config`）：
     - rootfs/RAUC 需要：`EXT4_FS / SQUASHFS(+XZ+ZSTD) / OVERLAY_FS / BLK_DEV_LOOP / CONFIGFS_FS`
     - **RK3588 HDMI 显示**（新加）：`DRM_ROCKCHIP / ROCKCHIP_VOP2 / ROCKCHIP_DW_HDMI_QP / PHY_ROCKCHIP_SAMSUNG_HDPTX / DRM_FBDEV_EMULATION` → `olddefconfig`
  4. `make -j Image dtbs modules`；再 `modules_install` 到 staging 打包。
- **产物**：`output/kernel/{Image, rk3588s-orangepi-5.dtb, modules.tar.gz, kernel-release.txt}`
- **内容/规模**（[p2-kernel.log](../.cache/p2-kernel.log)，共 15272 行）：
  ```
  [+] Kernel defconfig: defconfig
  [+] Applying config fragment (ext4/squashfs/overlay/loop)   ← 旧日志还没有 HDMI 片段
  [+] Building Image + dtbs + modules (-j6)
    DTC     arch/arm64/boot/dts/rockchip/rk3588s-orangepi-5.dtb   (line 1228)
  [+] Kernel release: 6.12.0-dirty                               ← 旧内核版本
  Image 44M | modules.tar.gz 84M | rk3588s-orangepi-5.dtb 75K
  ```
  > 注意 `make dtbs` 会编译**全部** arm64 DTB（日志里几千行 `DTC ...`），但只有 `rk3588s-orangepi-5.dtb` 被 `config.env` 挑出来用。

### ④-4 `rootfs` —— 根文件系统（Ubuntu via debootstrap）

- **代码**：[rootfs/build.sh](../rootfs/build.sh) —— 需 **root + `--privileged`**（chroot + bind mount）。
- **流程**：
  1. `debootstrap --arch=arm64 --variant=minbase --components=main,universe --include=<一长串基础工具> noble /state/rootfs ports.ubuntu.com`。原生 arm64，第二阶段无需 qemu。`--include` 装齐：`systemd-sysv/openssh-server/sudo/rauc/u-boot-tools/libubootenv-tool/busybox/python3/curl/vim/htop/...`。
  2. 写 `/etc/apt/sources.list`（noble + updates + security，全组件）。
  3. 解压内核 `modules.tar.gz`，拷 `Image` + dtb 到 `/boot`。
  4. 装 `uv`（快速 Python 包管理器，给 app venv 用）。
  5. 生成/复用 **RAUC 开发签名密钥** 到 `build/certs/`，写 `/etc/rauc/{system.conf,keyring.pem}`、`/etc/fw_env.config`（libubootenv 后端）。
  6. 写 `hostname/hosts/fstab`（data 分区 `x-systemd.makefs` 首启格式化）、`grow-data.service`（首启扩容 data 填满整卡）、`rauc-mark-good.service`、networkd(DHCP)。
  7. chroot 内建用户、设密码、`systemctl enable ssh/networkd/串口 getty/rauc/...`、`depmod`。
  8. 瘦身（`apt-get clean` + 删缓存）。
- **产物**：`/state/rootfs`（暂存树，交给 image/rauc）
- **日志证据**（[p3-rootfs.log](../.cache/p3-rootfs.log)，783 行）：
  ```
  [+] debootstrap bookworm (arm64, native)      ← 旧日志是 Debian bookworm
  I: Installing core packages...
  [+] Installing kernel 6.12.0-dirty modules + /boot
  [+] RootFS staged at: /state/rootfs  (639M)
  ```

### ④-5 `app` —— 把应用装进 rootfs

- **代码**：[app/install-apps.sh](../app/install-apps.sh)；应用在 `app/apps/<name>/`
- **约定**（每个 app 目录）：
  | 目录/文件 | 安装到 | 说明 |
  |---|---|---|
  | `bin/*` | `/usr/local/bin/`（+x） | 可执行文件 |
  | `*.service` | `/etc/systemd/system/` + 软链到 `multi-user.target.wants/` | 开机自启 |
  | `overlay/` | `/`（原样叠加） | 任意文件，如 `opt/<name>/app.py` |
  | `requirements.txt` | `/opt/<name>/{requirements.txt,venv}` | chroot 内用 `uv` 建 venv 预装依赖（需 root+privileged+联网） |
- **现有 app**：
  - `hello`：静态可执行 + [hello.service](../app/apps/hello/hello.service)（`ExecStart=/usr/local/bin/hello`）
  - `otaweb`：OTA 网页升级器，venv 跑 [app.py](../app/apps/otaweb/overlay/opt/otaweb/app.py)，[otaweb.service](../app/apps/otaweb/otaweb.service)（`http://<ip>:10005/update`）
- **顺序**：必须在 `rootfs` 之后、`image` 之前（`build.sh all` 已保证）。

### ④-6 `image` —— 拼装 GPT A/B 可烧录镜像（无需 loop 设备）

- **代码**：[build/image.sh](../build/image.sh)
- **输入**：`idbloader.img`、`u-boot.itb`、`uboot/env/uboot-env.txt`、`/state/rootfs`
- **步骤**：
  1. `mke2fs -d /state/rootfs` 直接从暂存树**离线**造 `rootfs_a.ext4`（不挂载、不需要 loop）。
  2. `mkenvimage`（去注释后）把 [uboot-env.txt](../uboot/env/uboot-env.txt) 编成 `env.img`。
  3. `truncate` 空镜像 + `sgdisk` 建 3 个 GPT 分区：`rootfs_a` / `rootfs_b`（空，RAUC 首升填充）/ `data`。
  4. `dd` 把 idbloader(s64)、u-boot.itb(s16384)、env(14 MiB) 写进 GPT 与分区 1 之间的**裸区**；再把 `rootfs_a.ext4` `dd` 进分区 1。
  5. `xz -T0 -2` 压缩到 `output/orangepi5-ab.img.xz`。
- **日志证据**（[p4-image.log](../.cache/p4-image.log)）：
  ```
  [+] Building rootfs_a.ext4 (4096 MiB) from /state/rootfs     ← 旧尺寸
  [+] Creating 14800 MiB image + GPT                          ← 旧尺寸(现 4608)
     1  rootfs_a 4.0G | 2  rootfs_b 4.0G | 3  data 6.4G
  [+] Compressing -> output/orangepi5-ab.img.xz   →  131M
  ```

### ④-7 `rauc` —— 签名 A/B 升级包

- **代码**：[build/rauc.sh](../build/rauc.sh)
- **步骤**：`tar`（numeric owner + xattrs）打包 `/state/rootfs` → 写 `manifest.raucm`（`compatible=orangepi-5-rk3588s`, `format=plain`, `image.rootfs=rootfs.tar`）→ `rauc bundle --cert --key`（用 rootfs 阶段生成的 `build/certs/` 开发密钥签名）。
- **产物**：`output/orangepi5-update.raucb`
- **日志证据**（[p5-rauc.log](../.cache/p5-rauc.log)）：
  ```
  [+] Building + signing bundle -> orangepi5-update.raucb (version 2026.06.30-1)
  Creating 'plain' format bundle
  orangepi5-update.raucb  →  180M
  ```

---

## 5. 模块间数据流（产物怎么串起来）

```mermaid
flowchart TD
    RKBIN["rkbin DDR blob"] --> BL["bootloader"]
    TFA["主线 TF-A"] --> BL
    BL -->|"ddr.bin + bl31.elf"| UB["uboot"]
    K["kernel"] -->|"Image + dtb + modules"| RF["rootfs"]
    RF --> APP["app"]
    UB -->|"idbloader.img + u-boot.itb"| IMG["image"]
    APP -->|"rootfs 已装应用"| IMG
    APP --> RAUC["rauc"]
    ENVTXT["uboot-env.txt"] -->|"mkenvimage"| IMG
    CERTS["build/certs 密钥"] --> RAUC
    IMG --> FLASH["orangepi5-ab.img.xz 烧录SD"]
    RAUC --> OTA["orangepi5-update.raucb 在机升级"]
```

要点：
- `bootloader → uboot`：`ddr.bin` 当 `ROCKCHIP_TPL`、`bl31.elf` 当 `BL31` 打进 U-Boot。
- `kernel → rootfs`：内核模块 + Image + dtb 进 rootfs 的 `/boot` 和 `/lib/modules`。
- `rootfs`（含 app）**同时喂给** `image`（做 rootfs_a 分区）和 `rauc`（做升级 tar）——所以首次镜像和 OTA 包内容一致。

---

## 6. 落盘布局与启动链

### 裸区偏移（GPT 之前）

| 内容 | 偏移 | 来源 |
|---|---|---|
| `idbloader.img`（TPL+SPL） | sector 64 = 32 KiB | uboot |
| `u-boot.itb`（BL31+U-Boot+DTB） | sector 16384 = 8 MiB | uboot |
| U-Boot env | 14 MiB（`0xE00000`），32 KiB | image（mkenvimage） |

### GPT 分区

| # | PARTLABEL | 大小 | 用途 |
|---|---|---|---|
| 1 | `rootfs_a` | 2 GiB | 槽 A（已灌入，自带 `/boot`） |
| 2 | `rootfs_b` | 2 GiB | 槽 B（空，RAUC 首升填充） |
| 3 | `data` | 余量 | 共享数据，首启 `grow-data` 扩容填满整卡 + `x-systemd.makefs` 格式化 |

### 启动链

```mermaid
flowchart TD
    A["BootROM BL1"] --> B["TPL / DDR 初始化 (rkbin ddr.bin)"]
    B --> C["U-Boot SPL"]
    C --> D["BL31 (主线 TF-A)"]
    D --> E["U-Boot proper"]
    E --> F{"读 env @14MiB · BOOT_ORDER + BOOT_x_LEFT"}
    F -->|"slot A"| G["rootfs_a p1 · /boot/Image + dtb"]
    F -->|"slot B"| H["rootfs_b p2"]
    F -.->|"连续失败超限"| I["回滚另一槽"]
```

> **注意**：主线 U-Boot 对 RK3588 无 HDMI 输出，屏幕在**内核 DRM 驱动加载后**才点亮（详见近期变更）。

---

## 7. A/B + RAUC 升级流程

1. 拷 `orangepi5-update.raucb` 到板子 → `rauc install ...`：写**非活动槽**（B），设 `BOOT_ORDER="B A"`、`BOOT_B_LEFT=3`。
2. 重启 → U-Boot 启 B（每次尝试 `BOOT_B_LEFT--`）。
3. 正常 → `rauc status mark-good`（锁定 B、重置计数，由 `rauc-mark-good.service` 每次成功启动自动做）。
4. B 连续 3 次启动失败 → U-Boot 自动回滚 A。

支撑机制：`/etc/rauc/system.conf`（A/B 槽映射到 partlabel）+ `/etc/fw_env.config`（libubootenv 读写 U-Boot env）+ U-Boot `env-in-MMC`。

---

## 8. 主要目录分析

```
orangepi/
├── build.sh                    # 主机入口：all / <part> / flash / sim / shell / clean
├── config.env                  # ★ 单一配置真源（版本/尺寸/偏移）
├── bootloader/build.sh         # ① rkbin DDR + 主线 TF-A BL31 → .cache/firmware/
├── uboot/
│   ├── build.sh                # ② U-Boot(env-in-MMC) → output/{idbloader.img,u-boot.itb}
│   └── env/uboot-env.txt       #   A/B 启动脚本（BOOT_ORDER/BOOT_x_LEFT + 回滚 + bootargs）
├── kernel/build.sh             # ③ Image + dtb + modules → output/kernel/
├── rootfs/build.sh             # ④ Ubuntu(debootstrap) → 命名卷 /state/rootfs
├── app/
│   ├── install-apps.sh         # ⑤ 把 apps/* 装进 rootfs
│   └── apps/<name>/            #   bin/ + *.service + overlay/ + requirements.txt
├── build/                      # ⑥⑦ 编排 + 集成 + 容器 + 证书
│   ├── build.sh                #   编排器（part → 脚本）
│   ├── lib.sh                  #   公共函数 + 载入 config + STATE_DIR
│   ├── image.sh                #   ⑥ GPT A/B 镜像组装 → output/*.img.xz
│   ├── rauc.sh                 #   ⑦ 签名 RAUC 升级包 → output/*.raucb
│   ├── docker/Dockerfile       #   ubuntu:24.04 构建环境 + ubuntu-keyring
│   └── certs/                  #   RAUC 签名密钥（gitignore，勿泄露）
├── rk3588_docker_simulation/   # app 层 Docker 模拟（不烧硬件，调试用户态）
├── output/                     # 最终产物（gitignore）：*.img.xz, *.raucb, idbloader.img, u-boot.itb, kernel/
└── .cache/                     # 源码检出 + 中间产物 + 构建日志（gitignore）
    ├── linux/ u-boot/ arm-trusted-firmware/ rkbin/   # 各上游源码浅克隆
    ├── firmware/{ddr.bin,bl31.elf}                   # bootloader 产物
    ├── modules-staging/                              # 内核模块安装暂存
    └── p1..p5 / docker-build.log                     # ★ 构建日志
```

---

## 9. 日志分析汇总

| 日志 | 行数 | 记录阶段 | 关键证据 |
|---|---|---|---|
| [docker-build.log](../.cache/docker-build.log) | 1139 | 构建镜像 | `FROM ubuntu:24.04`；一层 apt 装齐工具链；`rauc 1.11.3`/`debootstrap 1.0.134`（arm64 从 ports） |
| [p1-bootloader.log](../.cache/p1-bootloader.log) | 356 | bootloader+uboot | DDR `v1.21`；`TF-A v2.12.0`；U-Boot `v2025.01` defconfig + env-in-MMC + 编译 |
| [p2-kernel.log](../.cache/p2-kernel.log) | 15272 | kernel | defconfig + fragment；编译全部 DTB（`rk3588s-orangepi-5.dtb` @1228）；release `6.12.0-dirty`；Image 44M / modules 84M |
| [p3-rootfs.log](../.cache/p3-rootfs.log) | 783 | rootfs | `debootstrap bookworm`；装内核模块；staged **639M** |
| [p4-image.log](../.cache/p4-image.log) | 24 | image | rootfs_a.ext4 → GPT(rootfs_a/rootfs_b/data) → dd 裸区 → xz **131M** |
| [p5-rauc.log](../.cache/p5-rauc.log) | 17 | rauc | plain bundle，version `2026.06.30-1` → **180M** |

> 复现日志与当前脚本的差异（均因近期改动）：`bookworm`→`noble`、`6.12`→`6.13`、镜像 `14800`→`4608 MiB`。

---

## 10. 动手：自己构建一遍

```bash
# 全量（进容器，自动建镜像/卷）
./build.sh all

# 单个/多个部分（按序）
./build.sh bootloader
./build.sh kernel rootfs image

# 看解析后的配置
./build.sh env

# 烧录（macOS: /dev/diskN；Linux: /dev/sdX）
./build.sh flash /dev/diskN

# 只调应用层，不烧硬件（Docker 模拟 systemd）
./build.sh sim systemd
```

依赖关系（谁必须先跑）：`uboot`←`bootloader`；`rootfs`←`kernel`；`app`←`rootfs`；`image`/`rauc`←`app(rootfs)` + `uboot`。`all` 已按 `bootloader→uboot→kernel→rootfs→app→image→rauc` 排好序。

---

## 11. 附：本仓库近期两处改动（与日志差异来源）

1. **RootFS：Debian bookworm → Ubuntu 24.04 (noble)**
   - arm64 包在 `ports.ubuntu.com/ubuntu-ports`（非 `archive.ubuntu.com`）；`rauc/htop` 等在 `universe`，故 debootstrap 加 `--components=main,universe`、`--keyring=ubuntu-archive-keyring.gpg`。
2. **Kernel：v6.12 → v6.13（为了 RK3588 HDMI 显示）**
   - v6.12 主线**根本没有** RK3588 显示支持（无 `dw-hdmi-qp` 驱动、`rk3588s.dtsi` 无 hdmi/vop 节点）→ 串口/SSH 正常但屏幕全黑。
   - v6.13 起有了 `ROCKCHIP_DW_HDMI_QP` + Orange Pi 5 dtsi 的 `&hdmi0/&vop/&vp0/hdmi0-con`；[kernel/build.sh](../kernel/build.sh) 追加了显示 config fragment，[uboot-env.txt](../uboot/env/uboot-env.txt) 的 bootargs 加了 `console=tty1` 让启动日志上屏。

---

*生成于学习目的；流程以仓库当前脚本为准，日志为 2026-06-30 的历史运行快照。*
