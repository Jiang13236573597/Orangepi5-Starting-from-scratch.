# Orange Pi 5 (RK3588S) 从 0 到 1 构建：Bootloader + Kernel + RootFS + A/B 升级

本文档记录在 **Apple Silicon macOS** 上，使用 Docker 原生 arm64 容器，从源码完整构建一套
支持 **A/B 双分区升级（RAUC）** 的 Orange Pi 5 系统镜像的全过程，可一键复现。

---

## 1. 目标硬件

| 项 | 值 |
|---|---|
| 板卡 | Orange Pi 5（默认）；Orange Pi 5 Pro 可用 `--board orangepi-5-pro` 切换 |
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
| DDR 初始化 (TPL) | rkbin（闭源，唯一来源） | `master` 中匹配 glob 的最高 `v*` 版本 |
| BL31 (ATF) | 主线 Trusted Firmware-A（源码编译） | v2.12.0 |
| Bootloader | 主线 U-Boot（env-in-MMC） | v2025.01 |
| Kernel | 主线 Linux（RK3588 HDMI 需 ≥v6.13） | v6.15 |
| RootFS | Ubuntu（debootstrap） | noble 24.04 / arm64 |
| A/B 升级 | RAUC + U-Boot env | 版本由 Ubuntu 24.04 仓库解析，不在工程中硬编码 |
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

## 4. 构建环境准备

主机：Apple Silicon macOS，已装 Homebrew。Linux 主机也可用 Docker；若容器是 x86_64，应在 `config.toml` 设置 `cross_compile = "aarch64-linux-gnu-"`（或显式 `docker run -e CROSS_COMPILE=...`），RootFS 阶段还会用到 qemu/binfmt。主机 shell 的 `CROSS_COMPILE` 不会被 `make.py` 自动转发进容器。

```bash
# 1) 安装开源容器运行时
brew install colima docker
colima start --arch aarch64 --cpu 6 --memory 10 --disk 60   # 原生 arm64 VM

# 2) 构建构建镜像
docker build -t opi5-build ./build/docker

# 3) rootfs 暂存用的命名卷（真实 ext4，支持 mknod/chown）
docker volume create opi5-state
```

### 容器内工具链检查

工具版本随 `ubuntu:24.04` 基础镜像和 apt 仓库更新，构建完镜像后现场检查：

```bash
docker run --rm opi5-build bash -lc \
  'gcc -dumpmachine; gcc --version | head -1; make --version | head -1; dtc --version; debootstrap --version; rauc --version; nproc'
```

### 容器运行约定

**推荐：一条命令**——[make.py](../make.py)（主机端）封装了 docker 参数（自动建镜像/卷、按需加 `--privileged`），无需再区分两套参数：
```bash
uv run make.py all                 # 一键全量：bootloader→uboot→kernel→rootfs→app→image→rauc
uv run make.py --board orangepi-5-pro all  # 为 Orange Pi 5 Pro 构建独立镜像
uv run make.py bootloader          # 单个部分
uv run make.py kernel rootfs       # 多个部分（按序执行）
uv run make.py env                 # 打印配置
uv run make.py flash /dev/diskN    # 烧录镜像到 SD（macOS；含确认与自动 unmount/eject）
uv run make.py sim systemd         # 起 app 层模拟（systemd + 弹窗）
uv run make.py shell               # 进构建容器（/work=项目, /state=rootfs 卷）
uv run make.py clean [target]      # 清理：artifacts(默认)|cache|output|volume|images|all
```

> wrapper 始终挂载项目目录和 `opi5-state` 卷；仅当所选部分包含 `rootfs`/`app` 时加 `--privileged`。全量构建的等价容器形态如下：
> ```bash
> docker run --rm --privileged -e STATE_DIR=/state -e OPI5_IN_CONTAINER=1 -v opi5-state:/state \
>   -v "$PWD":/work -w /work opi5-build uv run make.py all
> ```

进容器手动逐条跑 / 自检工具链：
```bash
docker run --rm -it --privileged -e STATE_DIR=/state -e OPI5_IN_CONTAINER=1 -v opi5-state:/state \
  -v "$PWD":/work -w /work opi5-build bash
# 进入后：
uv run make.py bootloader
# 工具链自检：
uv run make.py env; gcc -dumpmachine; make --version | head -1; dtc --version; rauc --version; nproc
```

---

## 5. 项目结构

```
orangepi/
├── config.toml                 # 单一配置源：版本/分区/偏移（CFG.<段>.<键>）
├── make.py                     # 主机端一键封装：uv run make.py all（自动 docker 参数）
├── pyproject.toml / uv.lock    # uv 项目定义（纯 stdlib，无第三方依赖）
├── uboot/env/uboot-env.txt     # ② A/B 启动 env（BOOT_ORDER/BOOT_x_LEFT + 回滚）
├── app/                        # ⑤ 应用
│   ├── apps/<name>/{bin,*.service,overlay}
│   └── README.md
├── build/                      # ★ Python 构建系统（编排 + 各 part + 集成 + 容器 + 证书）
│   ├── orchestrator.py         #    编排器：part → build.parts.<name>.main()（env|...|all）
│   ├── lib.py                  #    公共函数 + 加载 config.toml(CFG) + STATE_DIR
│   ├── sim.py                  #    app 层 Docker 模拟（uv run make.py sim）
│   ├── parts/                  #    7 个 part 模块：
│   │   ├── bootloader.py       #    ① DDR(rkbin) + TF-A BL31 -> .cache/firmware/
│   │   ├── uboot.py            #    ② U-Boot(env-in-MMC) -> output/{idbloader.img,u-boot.itb}
│   │   ├── kernel.py           #    ③ Image + dtb + modules
│   │   ├── rootfs.py           #    ④ Ubuntu(debootstrap) -> 命名卷 rootfs
│   │   ├── app.py              #    ⑤ 把 apps/* 装进 rootfs
│   │   ├── image.py            #    ⑥ GPT A/B 镜像组装 -> output/*.img.xz (+ .bmap)
│   │   └── rauc.py             #    ⑦ 签名 RAUC 升级包 -> output/*.raucb
│   ├── docker/Dockerfile       #    ubuntu:24.04 构建环境 + ubuntu-keyring + bmap-tools
│   └── certs/                  #    RAUC 签名密钥（gitignore，勿泄露）
├── rk3588_docker_simulation/   # app 层 Docker 模拟镜像（Dockerfile；逻辑在 build/sim.py）
├── output/                     # 最终镜像/包（gitignore）
└── .cache/                     # 源码检出 + 中间产物（gitignore）
```

### 关键配置（config.toml 摘录）
```toml
[uboot]
ref = "v2025.01"
[tfa]
ref = "v2.12.0"
[kernel]
ref = "v6.15"          # HDMI DDC 改进，并含 Orange Pi 5 Pro DTB
[rootfs]
suite = "noble"
mirror = "http://mirrors.ustc.edu.cn/ubuntu-ports"
[rkbin]
ddr_glob = "bin/rk35/rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v*.bin"
[storage]
idbloader_offset_sectors = 64
uboot_itb_offset_sectors = 16384
env_offset_bytes = 0xE00000
env_size_bytes   = 0x8000
part_start_mib   = 16
[partition]
rootfs_size_mib = 2048
[image]
size_mib = 4608        # 紧凑镜像~4.5GB，data 首启扩容
```

---

## 6. 分阶段构建

一键全量：主机端 `uv run make.py all`（推荐）。各部分说明如下。

### ① bootloader  `uv run make.py bootloader`
1. 拉取 **rkbin**，定位 DDR TPL blob（`lp5_2400MHz`，`v*` 排除 `eyescan` 调试版）。
2. 拉取并编译 **mainline TF-A**（`make PLAT=rk3588 bl31`）得到 `bl31.elf`。
- **产物**：`.cache/firmware/{ddr.bin, bl31.elf}`（交给 uboot 部分）

### ② uboot  `uv run make.py uboot`
拉取 **U-Boot**，`make orangepi-5-rk3588s_defconfig`，**叠加 env-in-MMC 配置**后编译：
   ```
   CONFIG_ENV_IS_IN_MMC=y  CONFIG_ENV_OFFSET=0xE00000  CONFIG_ENV_SIZE=0x8000
   CONFIG_SYS_MMC_ENV_DEV=0  CONFIG_CMD_SAVEENV=y  CONFIG_CMD_SETEXPR=y  CONFIG_FS_EXT4=y
   make BL31=bl31.elf ROCKCHIP_TPL=rk3588_ddr_*.bin
   ```
- **产物**：`output/idbloader.img`、`output/u-boot.itb`（体积以本次构建为准）
- OP-TEE（tee-os / BL32）为**可选**，缺失不影响启动。

### ③ kernel  `uv run make.py kernel`
```bash
make defconfig
# 叠加：ext4 / squashfs / overlay / loop（RAUC 与 rootfs 需要）
make -j6 Image dtbs modules
make INSTALL_MOD_PATH=staging modules_install
```
- **产物**：`output/kernel/{Image, rk3588s-orangepi-5.dtb, modules.tar.gz, kernel-release.txt}`；实际 KREL 读取 `kernel-release.txt`，不应写死。
- **构建后应核对的内核 `.config`**（决定能否无 initramfs 从 SD 挂 root；以 v6.15 本次构建结果为准）：

| 选项 | 值 | 影响 |
|---|---|---|
| `EXT4_FS` | `=y` | root 直挂 ext4 ✓ |
| `MMC_DW` / `MMC_DW_ROCKCHIP` | `=y` | SD 控制器内建，`rootwait` 能找到卡 ✓ |
| `MMC_SDHCI_OF_DWCMSHC` | `=y` | eMMC 控制器内建 ✓ |
| `DWMAC_ROCKCHIP` / `STMMAC_ETH` | `=m` | 网卡为模块，从 rootfs 加载（不影响本地 root 启动） |

### ④ rootfs  `uv run make.py rootfs`（需 `--privileged` + 命名卷）
```bash
debootstrap --arch=arm64 --variant=minbase \
  --keyring=/usr/share/keyrings/ubuntu-archive-keyring.gpg \
  --components=main,universe \
  --include=systemd-sysv,systemd-resolved,dbus,udev,kmod,iproute2,openssh-server,sudo,\
ca-certificates,curl,e2fsprogs,cloud-guest-utils,procps,nano,python3,\
libubootenv-tool,rauc,rauc-service \
  noble /state/rootfs http://mirrors.ustc.edu.cn/ubuntu-ports
```
随后在 chroot 内配置：解压内核模块、放 `/boot`、生成 RAUC 签名密钥与 `/etc/rauc/{system.conf,keyring.pem}`、`/etc/fw_env.config`、`fstab`、networkd、串口 getty、用户。
- **产物**：`/state/rootfs`（命名卷内；体积用 `du -sh` 查看）
- SSH 登录：`kaijjian/123456`（sudo）；root 密码 `3597`；`ssh` 开机自启。
- RAUC `system.conf` 关键：
  ```
  compatible=orangepi-5-rk3588s     bootloader=uboot
  [slot.rootfs.0] device=/dev/disk/by-partlabel/rootfs_a  type=ext4  bootname=A
  [slot.rootfs.1] device=/dev/disk/by-partlabel/rootfs_b  type=ext4  bootname=B
  ```

### ⑤ app  `uv run make.py app`
把 `app/apps/<name>/` 安装进 rootfs（`bin/*`→`/usr/local/bin`、`*.service`→开机自启、`overlay/`→根叠加、`requirements.txt`→用 uv 建 `/opt/<name>/venv`）。示例 `hello` 每 10s 向 journal 打印心跳，`otaweb` 在 `:10005` 提供 RAUC 上传页。顺序 `rootfs → app → image/rauc`。

### ⑥ image（build 部分）  `uv run make.py image`（命名卷，无需 privileged）
全程**不用 loop 设备**：
1. `truncate` + `mke2fs -F -t ext4 -d /state/rootfs` 直接从目录构建 `rootfs_a.ext4`。
2. `.cache/u-boot/tools/mkenvimage` 把 `uboot/env/uboot-env.txt` 编译成 env 镜像。
3. `truncate` 空盘 → `sgdisk` 建 GPT（rootfs_a / rootfs_b / data，设 PARTLABEL）。
4. `dd` 写入 idbloader@s64、u-boot.itb@s16384、env@0xE00000、rootfs_a@p1（`conv=notrunc,sparse`）。
5. 若 `bmaptool` 可用，生成 `.bmap`；再以 `xz -T0 -2` 压缩到 `output/`。
- **产物**：`output/orangepi5-ab.img.xz` 和可选的 `output/orangepi5-ab.img.bmap`（解压后 4.5 GiB；压缩体积取决于 RootFS 内容）

### ⑦ rauc（build 部分）  `uv run make.py rauc`
```bash
tar --numeric-owner --xattrs -C /state/rootfs -cf rootfs.tar .
# manifest.raucm: compatible=orangepi-5-rk3588s, format=plain, image.rootfs=rootfs.tar
rauc bundle --cert=build/certs/ca.cert.pem --key=build/certs/ca.key.pem bundle/ output/...raucb
```
- **产物**：`output/orangepi5-update.raucb`。使用下面的命令查看本次构建的验签结果，而不是依赖固定体积/版本：
  ```
  rauc info --keyring=build/certs/ca.cert.pem output/orangepi5-update.raucb
  ```

---

## 7. 使用 wrapper 分步构建（命令与参数详解）

`uv run make.py <part>` 是**编排器**：把 `<part>` 映射到对应 part 模块 `build.parts.<name>.main()` 并执行（[build/orchestrator.py](../build/orchestrator.py)）。

> 本节仍然使用 `make.py` 和 part 模块，只是把 wrapper 的调用方式分步展开。若要完全不调用这些 Python 构建脚本，请直接看 [IMAGE-BUILD-STUDY.md 第 12 节](IMAGE-BUILD-STUDY.md#12-不借助-makepy-等构建脚本纯命令行逐步构建)。

| 子命令 | 实际执行 | 作用 |
|---|---|---|
| `bootloader` | `build/parts/bootloader.py` | DDR + TF-A BL31 |
| `uboot` | `build/parts/uboot.py` | U-Boot |
| `kernel` | `build/parts/kernel.py` | 内核 |
| `rootfs` | `build/parts/rootfs.py` | 根文件系统 |
| `app` | `build/parts/app.py` | 装应用 |
| `image` | `build/parts/image.py` | 组镜像 |
| `rauc` | `build/parts/rauc.py` | 升级包 |
| `all` | 上述全部（按序） | 一键 |
| `env` / `help` | — | 打印配置 / 帮助（主机也能跑）|

> 除 `env`/`help` 外，所有部分都必须在 **opi5-build 容器内**运行（用到 make/debootstrap/nproc 等）。主机端用 [make.py](../make.py)（`uv run make.py <part...>`）会自动进容器，无需手写 docker 命令；下面逐步展开的 `docker run …` 即 wrapper 内部所做。

### docker run 包装与参数

```bash
docker run --rm [--privileged] [-e STATE_DIR=/state -v opi5-state:/state] \
  -e OPI5_IN_CONTAINER=1 -v "$PWD":/work -w /work opi5-build uv run make.py <part>
```

| 参数 | 作用 | 何时需要 |
|---|---|---|
| `--rm` | 退出即删容器，不留垃圾 | 总是 |
| `-v "$PWD":/work` | 项目挂到容器 `/work` | 总是 |
| `-w /work` | 设容器工作目录 | 总是 |
| `uv run make.py <part>` | 在容器内跑对应 part（uv 复用/装项目 venv） | 总是 |
| `-e OPI5_IN_CONTAINER=1` | 告诉 make.py 已在容器内，直接分发 part（不再套一层 docker） | 总是 |
| `--privileged` | 允许 chroot + 挂载 /proc /sys /dev | **仅 rootfs/app** |
| `-e STATE_DIR=/state` | 让各 part 把 rootfs/镜像暂存写到卷（真实 ext4） | rootfs/app/image/rauc |
| `-v opi5-state:/state` | 挂载命名卷 | rootfs/app/image/rauc |

**交互式**（进容器逐条跑，最方便调试）：
```bash
docker run --rm -it --privileged -e STATE_DIR=/state -e OPI5_IN_CONTAINER=1 -v opi5-state:/state \
  -v "$PWD":/work -w /work opi5-build bash
# 进入后：
uv run make.py bootloader
uv run make.py uboot
# ...
```

### 步骤 1 — bootloader
```bash
docker run --rm -e OPI5_IN_CONTAINER=1 -v "$PWD":/work -w /work opi5-build \
  uv run make.py bootloader
```
`uv run make.py bootloader` → 运行 `build/parts/bootloader.py`，依次：
1. `fetch_git` 浅克隆 **rkbin** → `.cache/rkbin`。
2. glob 匹配 DDR blob（`rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v*.bin`），`sort -V | tail -1` 取最新版 → 复制为 `.cache/firmware/ddr.bin`。
3. `fetch_git` **TF-A**(v2.12.0) → `make PLAT=rk3588 bl31 -j$NPROC` → 复制为 `.cache/firmware/bl31.elf`。
   - `PLAT=rk3588`：目标 SoC 平台；`bl31`：只编 BL31 目标；`-j$NPROC`：并行编译。
   - 想省编译：config.toml 里设 `[tfa] use_rkbin_bl31 = true` 改用 rkbin 预编译 BL31。
- **产物**：`.cache/firmware/{ddr.bin, bl31.elf}`（交给 uboot）

### 步骤 2 — uboot
```bash
docker run --rm -e OPI5_IN_CONTAINER=1 -v "$PWD":/work -w /work opi5-build \
  uv run make.py uboot
```
`build/parts/uboot.py`：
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
docker run --rm -e OPI5_IN_CONTAINER=1 -v "$PWD":/work -w /work opi5-build \
  uv run make.py kernel
```
`build/parts/kernel.py`：
1. `fetch_git` **Linux**(v6.15)。
2. `make ARCH=arm64 defconfig`。
3. `scripts/config` 叠加 `EXT4_FS/SQUASHFS/SQUASHFS_XZ/ZSTD/OVERLAY_FS/BLK_DEV_LOOP/CONFIGFS_FS`（RAUC 与 rootfs 需要）+ `ROCKCHIP_DW_HDMI_QP/ROCKCHIP_VOP2/PHY_ROCKCHIP_SAMSUNG_HDPTX`（RK3588 HDMI 显示）→ `olddefconfig`。
4. `make -j$NPROC Image dtbs modules`。
5. `make INSTALL_MOD_PATH=staging modules_install` → `tar` 成 `modules.tar.gz`。
   - `ARCH=arm64`：目标架构；`CROSS_COMPILE` 为空（原生 aarch64 编译）。
- **产物**：`output/kernel/{Image, rk3588s-orangepi-5.dtb, modules.tar.gz, kernel-release.txt}`

### 步骤 4 — rootfs（需 `--privileged` + 卷）
```bash
docker run --rm --privileged -e STATE_DIR=/state -e OPI5_IN_CONTAINER=1 -v opi5-state:/state \
  -v "$PWD":/work -w /work opi5-build \
  uv run make.py rootfs
```
`build/parts/rootfs.py`（root + privileged，因 chroot/挂载）：
1. `debootstrap --arch=arm64 --variant=minbase --keyring=... --components=main,universe --include=<pkgs> noble /state/rootfs <mirror>`
   - `--variant=minbase`：最小基础系统；`--include=`：一次装 systemd/openssh-server/sudo/rauc/rauc-service/libubootenv-tool 等；`--components=main,universe`：提供目标包；`--keyring=`：**强制校验** Ubuntu 归档签名。
2. 解压 `modules.tar.gz`；放 `/boot/{Image,dtb}`。
3. 生成/复用 RAUC 密钥（`build/certs/`）；写 `/etc/rauc/{system.conf,keyring.pem}` 与 `/etc/fw_env.config`。
4. 写 `hostname/hosts/fstab`（data 用 `x-systemd.makefs` 首启格式化）、networkd(DHCP)。
5. chroot 配置用户/服务：`useradd -G sudo,dialout kaijjian` + `chpasswd`(123456)；`echo root:3597 | chpasswd`；`systemctl enable ssh systemd-networkd systemd-resolved serial-getty@ttyS2`；`depmod -a`。
6. 清 apt 缓存瘦身。
- **产物**：`/state/rootfs`（命名卷内）

### 步骤 5 — app
```bash
docker run --rm --privileged -e STATE_DIR=/state -e OPI5_IN_CONTAINER=1 -v opi5-state:/state \
  -v "$PWD":/work -w /work opi5-build \
  uv run make.py app
```
`build/parts/app.py`：遍历 `app/apps/*/`，每个 app：`bin/*`→`/usr/local/bin`(755)；`*.service`→`/etc/systemd/system` 并建 `multi-user.target.wants` 软链（开机自启）；`overlay/`→根叠加；如有 `requirements.txt`，在 chroot 内用 uv 建 venv 并安装依赖。
- **产物**：apps 装入 `/state/rootfs`（示例 `hello` 每 10s 打印心跳）

### 步骤 6 — image
```bash
docker run --rm -e STATE_DIR=/state -e OPI5_IN_CONTAINER=1 -v opi5-state:/state \
  -v "$PWD":/work -w /work opi5-build \
  uv run make.py image
```
`build/parts/image.py`（无需 loop/privileged）：
1. `mke2fs -F -t ext4 -d /state/rootfs rootfs_a.ext4`：`-d` 直接从目录填 ext4（保留属主/设备节点）。
2. `mkenvimage -s 0x8000`：把 `uboot/env/uboot-env.txt`（去注释）编译成带 CRC 的 env 镜像。
3. `truncate` 空盘 → `sgdisk`：`-n` 建分区、`-c` 设 PARTLABEL、`-t 8300` Linux fs。
4. `dd conv=notrunc,sparse`：写 idbloader@s64、u-boot.itb@s16384、env@0xE00000、rootfs_a@p1。
5. `bmaptool create`（可用时）生成块映射，再用 `xz -T0 -2` 压缩。
- **产物**：`output/orangepi5-ab.img.xz` 和可选 `.bmap`

### 步骤 7 — rauc
```bash
docker run --rm -e STATE_DIR=/state -e OPI5_IN_CONTAINER=1 -v opi5-state:/state \
  -v "$PWD":/work -w /work opi5-build \
  uv run make.py rauc
```
`build/parts/rauc.py`：
1. `tar --numeric-owner --xattrs -C /state/rootfs -cf rootfs.tar .`。
2. 写 `manifest.raucm`（`compatible` / `version` / `format=plain` / `image.rootfs=rootfs.tar`）。
3. `rauc bundle --cert=build/certs/ca.cert.pem --key=build/certs/ca.key.pem <dir> output/orangepi5-update.raucb`（签名）。
4. `rauc info --keyring=...` 验签。
- **产物**：`output/orangepi5-update.raucb`

### 一键全量
主机端一条命令（推荐，等价于下面的 docker 命令）：
```bash
uv run make.py all
```
或显式 docker：
```bash
docker run --rm --privileged -e STATE_DIR=/state -e OPI5_IN_CONTAINER=1 -v opi5-state:/state \
  -v "$PWD":/work -w /work opi5-build uv run make.py all
```
`all` = bootloader → uboot → kernel → rootfs → app → image → rauc（用 `--privileged`，因 rootfs/app 阶段需要）。内核 modules 通常最耗时；实际时长取决于 CPU、Docker 资源、网络和缓存。

---

## 8. 最终产物（output/）

| 文件 | 说明 |
|---|---|
| `orangepi5-ab.img.xz` | **可烧录 A/B 系统镜像**（解压后 4608 MiB） |
| `orangepi5-ab.img.bmap` | 可选块映射；让 bmaptool 跳过空白块快速烧录 |
| `orangepi5-update.raucb` | **签名 OTA 升级包** |
| `idbloader.img` / `u-boot.itb` | bootloader |
| `kernel/Image` `kernel/*.dtb` `kernel/modules.tar.gz` | 内核、板级 DTB、模块 |
| `build/certs/{ca.cert.pem, ca.key.pem}` | RAUC 开发签名材料（不在 `output/`；勿泄露） |

实际体积用 `ls -lh output/ output/kernel/` 检查；它会随内核配置、包仓库版本和 app 内容变化。

### 镜像结构验证（已通过）
| 检查 | 结果 |
|---|---|
| idbloader @ s64 | `52 4b 4e 53` = **"RKNS"** ✓ |
| u-boot.itb @ s16384 | `d0 0d fe ed` = **FIT** ✓ |
| env @ 0xE00000 | CRC 头 + `baudrate=150...` ✓ |
| rootfs_a | `/boot/Image`+DTB、与 `kernel-release.txt` 一致的 modules、fstab、RAUC 槽 ✓ |

---

## 9. 烧录与启动测试（硬件）

### 烧录（macOS）
一条命令（推荐，含确认提示 + 自动 unmount/eject；有 `.bmap` 时只写已用块，跳过空白分区，烧得更快）：
```bash
uv run make.py flash /dev/diskN    # 先用 diskutil list 找到 SD 卡的 diskN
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
1. **默认 Orange Pi 5 的 SD 设备号 = 0（已上板确认）**：该板无 eMMC，DTS `mmc0 = &sdmmc`，故 SD 在 U-Boot 为 `mmc 0`、Linux 为 `mmcblk0`。三处必须一致：`build/parts/uboot.py` 的 `SYS_MMC_ENV_DEV=0`、`uboot/env/uboot-env.txt` 的 `mmcdev=0`、rootfs `/etc/fw_env.config` 的 `/dev/mmcblk0`。Orange Pi 5 Pro 带 eMMC，不能直接套用这个实测结论，必须先核对枚举结果。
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
| arm64 包源 | debootstrap `Couldn't download ... Packages` | Ubuntu arm64 使用 `ubuntu-ports`；当前配置为 USTC 镜像，可按 `config.toml` 注释切回官方/其他镜像；保留 `--components=main,universe` |
| mkenvimage 缺失 | `command not found` | 用 U-Boot 编译产物 `.cache/u-boot/tools/mkenvimage` |
| 容器内 loop 分区 | `losetup -P` 不建分区节点 | 验证用 `mount -o loop,offset=$((sector*512))` |
| HDMI 无显示 | 串口/SSH 正常，屏幕全黑 | 当前固定 v6.15 并启用 `ROCKCHIP_DW_HDMI_QP` 等 fragment；检查实际 `.config`、DTB、EDID/DDC 日志和 `console=tty1` |
| rauc info | virtiofs 报 `unsafe filesystem` | 先复制到 `/tmp`（真实 fs）再 `rauc info` |
| 长构建不易回看 | 内核输出很多或部分命令长时间安静 | 前台运行时用 `2>&1 | tee build.log` 留档，另开终端用 `tail -f build.log` 查看 |

> 构建耗时高度依赖 Docker 分配的 CPU/内存、镜像源速度和缓存状态；不要用旧的单次耗时判断卡死。

---

## 11. 可选加固（未实施）

- **Verified Boot**：FIT 镜像签名 + U-Boot 校验公钥；rootfs dm-verity。
- **OP-TEE**：构建 BL32（`TEE=rkbin/rk3588_tee.bin` 重编 U-Boot）启用安全世界。
- **OTA 分发**：搭建 `.raucb` 分发服务 + 设备端定时拉取/校验。
- **稳定内核版本**：`CONFIG_LOCALVERSION_AUTO=n` 去掉 `-dirty` 后缀。

---

## 12. 安全说明

- `build/certs/ca.key.pem` 为**签名私钥**，已 `.gitignore`，**切勿提交或泄露**；生产环境应使用受保护的 CA 与 HSM。
- 登录 `kaijjian/123456`、root `3597` 为**弱口令开发默认值**。`ROOTFS_PASSWORD`/`ROOT_PASSWORD` 必须在构建容器内设置，或通过显式 `docker run -e ...` 传入；主机直接执行 `uv run make.py rootfs` 不会自动转发这两个变量。量产前务必改强口令、改用 SSH 密钥并禁用密码登录。
- debootstrap 已通过 Ubuntu archive keyring 启用归档**签名校验**，保证软件包供应链完整性。

---

*更新于 2026-07-16；版本、镜像源和包清单以当前 `config.toml` 与 `build/parts/*.py` 为准。*
