# Orange Pi 5 (RK3588S) 镜像构建 —— 学习笔记

> 目标：搞懂这套工程是**怎么把一张可烧录的 SD 卡镜像 build 出来的**。
> 本文以当前 [config.toml](../config.toml)、[make.py](../make.py) 和 [build/parts/](../build/parts/) 为准，逐模块拆解：代码在哪、怎么编译、产物是什么、模块之间怎么串起来。

---

## 0. 一句话总览

把 7 个相互独立的“部分（part）”按顺序跑完，各自产出中间件，最后由 `image` 部分拼成一张 GPT A/B 镜像：

```
bootloader → uboot → kernel → rootfs → app → image → rauc
   固件        引导    内核    根文件系统  应用   拼镜像   升级包
```

- **单一入口**：主机上 `uv run make.py all`（[make.py](../make.py)）。
- **全在容器里编译**：`opi5-build` 容器（`FROM ubuntu:24.04`），Apple Silicon 上是**原生 arm64**，所以内核/U-Boot/TF-A 都是**原生 aarch64 编译**（无需交叉工具链），debootstrap 第二阶段也**无需 qemu**。
- **配置单一真源**：所有版本/尺寸/偏移都在 [config.toml](../config.toml)。

---

## 1. 分层结构：入口 → 编排器 → 各 part 模块

三层调用关系：

```mermaid
flowchart LR
    A["主机 uv run make.py all"] --> B["容器 build/orchestrator.py 编排器"]
    B --> C1["build/parts/bootloader.py"]
    B --> C2["build/parts/uboot.py"]
    B --> C3["build/parts/kernel.py"]
    B --> C4["build/parts/rootfs.py"]
    B --> C5["build/parts/app.py"]
    B --> C6["build/parts/image.py"]
    B --> C7["build/parts/rauc.py"]
    C1 --> L["build/lib.py 公共函数 + config.toml"]
    C4 --> L
    C7 --> L
```

> 主机封装内部实际执行的是：`docker run --rm [--privileged] -e STATE_DIR=/state -e OPI5_IN_CONTAINER=1 -e UV_PROJECT_ENVIRONMENT=/opt/opi5-venv -v opi5-state:/state -v $PWD:/work -w /work opi5-build uv run make.py <part>`。只有请求中包含 `rootfs` 或 `app` 时才加 `--privileged`。

| 层 | 文件 | 职责 |
|---|---|---|
| ① 主机封装 | [make.py](../make.py) | 建镜像/建卷、按需加 `--privileged`、`flash`/`sim`/`clean` 等子命令；进容器跑编排器 |
| ② 编排器 | [build/orchestrator.py](../build/orchestrator.py) | `part → build.parts.<name>.main()` 分发；`all` 时按序 `run_part` 每个 part |
| ③ 公共库 | [build/lib.py](../build/lib.py) | `log/warn/die`、`fetch_git`（浅克隆）、`NPROC`、载入 `config.toml`（`CFG.<段>.<键>`）、定义 `BUILD_DIR/OUT_DIR/STATE_DIR` |
| ④ 各部分 | [build/parts/*.py](../build/parts/) | 真正干活的 7 个模块（每个含 `main()`） |

**关键目录约定**（[build/lib.py](../build/lib.py)）：

- `ROOT_DIR` = 仓库根
- `BUILD_DIR` = `.cache/`（源码检出 + 中间产物，gitignore）
- `OUT_DIR` = `output/`（最终可烧录产物，gitignore）
- `STATE_DIR` = `/state`（**Docker 命名卷 `opi5-state`**）——rootfs/image 需要真实 ext4（`mknod/chown/xattr`），macOS 的 virtiofs 绑定挂载做不到，所以放命名卷。

**为什么要进容器？** 除 `env`/`help` 外都用到 `make/debootstrap/mke2fs/rauc/nproc` 等 Linux 工具链。`--privileged` 只有 rootfs/app（chroot + bind mount）真正需要，[make.py](../make.py) 仅当所选 part 含 `rootfs`/`app` 时才加。

---

## 2. 配置单一真源 `config.toml`

所有部分通过 [build/lib.py](../build/lib.py) 的 `CFG` 读它（`CFG.<段>.<键>`）。核心变量（当前值）：

| 分类 | 键（`CFG.…`） | 值 | 含义 |
|---|---|---|---|
| 板/架构 | `board.board`/`board.soc` | `orangepi-5`/`rk3588s` | 目标板 |
| | `board.uboot_defconfig` | `orangepi-5-rk3588s_defconfig` | U-Boot 板配置 |
| | `board.kernel_dtb` | `rockchip/rk3588s-orangepi-5.dtb` | 设备树 |
| | `board.arch`/`board.cross_compile` | `arm64`/`空` | 原生 arm64 编译 |
| 固件 | `rkbin.ddr_glob` | `...rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v*.bin` | DDR 初始化 TPL（闭源，唯一来源） |
| | `tfa.ref` | `v2.12.0` | 主线 TF-A（BL31） |
| U-Boot | `uboot.ref` | `v2025.01` | 主线 U-Boot |
| 内核 | `kernel.ref` | `v6.15` | 主线内核；包含 RK3588 HDMI 改进和 Orange Pi 5 Pro DTB |
| RootFS | `rootfs.suite`/`rootfs.mirror` | `noble` / `mirrors.ustc.edu.cn/ubuntu-ports` | Ubuntu 24.04；当前用 USTC arm64 ports 镜像 |
| | `rootfs.components` | `main,universe` | `rauc`、`rauc-service`、`libubootenv-tool` 等需要 universe |
| 存储几何 | `storage.idbloader_offset_sectors` | `64` (32 KiB) | idbloader 落盘扇区 |
| | `storage.uboot_itb_offset_sectors` | `16384` (8 MiB) | u-boot.itb 落盘扇区 |
| | `storage.env_offset_bytes`/`storage.env_size_bytes` | `0xE00000` (14 MiB) / `0x8000` (32 KiB) | U-Boot 环境区 |
| | `storage.part_start_mib` | `16` | 第一个 GPT 分区起点 |
| 分区 | `partition.rootfs_size_mib` | `2048` | 每个 A/B 槽 2 GiB |
| | `image.size_mib` | `4608` | 紧凑镜像 ~4.5 GiB（data 首启扩容） |

`--board orangepi-5-pro` 会通过 `OPI5_BOARD` 同时切换 U-Boot defconfig、内核 DTB 和 RAUC compatible；未指定时使用表中的 Orange Pi 5 默认值。

---

## 3. 构建环境镜像（Docker）

代码：[build/docker/Dockerfile](../build/docker/Dockerfile) —— `FROM ubuntu:24.04`，安装以下几类工具：

```
build-essential / bc / bison / flex / libssl-dev       # 编译基础
device-tree-compiler / swig / python3-pyelftools        # DTB、U-Boot 依赖
gcc-aarch64-linux-gnu / g++-aarch64-linux-gnu          # x86_64 容器交叉编译备用
debootstrap / qemu-user-static / ubuntu-keyring         # RootFS 装配与签名校验
gdisk / e2fsprogs / xz-utils / bmap-tools               # 分区、ext4、压缩和块映射
rauc / squashfs-tools                                   # A/B 升级包
```

> 这个容器**只是构建环境**，跟目标机 rootfs（也是 Ubuntu，但独立 debootstrap 出来）是两码事。

---

## 4. 七个构建阶段逐一拆解

> 部分完成消息仍保留 `P2`～`P5` 的历史叫法，但实际编排粒度是下面 7 个 part；应以 `uv run make.py <part>` 的名称为准。

### ④-1 `bootloader` —— DDR 初始化 TPL + TF-A BL31

- **代码**：[build/parts/bootloader.py](../build/parts/bootloader.py)
- **做什么**：准备 U-Boot 之前的两块固件。
  1. **DDR TPL**（`ddr.bin`）：从 `rkbin` 仓库按 glob 选最新版 DDR 初始化 blob。**闭源、唯一来源**，无主线替代。
  2. **BL31**（`bl31.elf`）：默认从 **主线 TF-A** 源码编译 `make PLAT=rk3588 bl31`；`config.toml` 里 `[tfa] use_rkbin_bl31 = true` 可回退用 rkbin 预编译 blob。
- **产物**：`.cache/firmware/{ddr.bin, bl31.elf}`
- **检查**：`ls -l .cache/firmware/{ddr.bin,bl31.elf}`；实际 DDR blob 版本取决于 `rkbin.ref` 下 glob 匹配到的最高版本。

### ④-2 `uboot` —— 主线 U-Boot（env 存到 MMC）

- **代码**：[build/parts/uboot.py](../build/parts/uboot.py)
- **输入**：上一步的 `ddr.bin` + `bl31.elf`
- **怎么编译**：
  1. `make orangepi-5-rk3588s_defconfig`
  2. 用 `scripts/config` 打开 **env-in-MMC**（关 `ENV_IS_NOWHERE`、开 `ENV_IS_IN_MMC`，设 `ENV_OFFSET/ENV_SIZE/SYS_MMC_ENV_DEV=0`，开 `CMD_EXT4/FS_EXT4/CMD_SETEXPR/CMD_SAVEENV`）→ `olddefconfig`。这样 U-Boot 的 `saveenv` 能把 RAUC 管理的 A/B 状态（`BOOT_ORDER/BOOT_x_LEFT`）持久化到 SD。
  3. `make BL31=$bl31.elf ROCKCHIP_TPL=$ddr.bin`：把 DDR TPL 和 BL31 打进最终镜像。
- **产物**：`output/{idbloader.img, u-boot.itb}`
  - `idbloader.img` = **TPL(DDR) + SPL**（落盘 s64）
  - `u-boot.itb` = **BL31 + U-Boot proper + DTB** 的 FIT 镜像（落盘 s16384）
- **检查**：`ls -lh output/{idbloader.img,u-boot.itb}`，以及 `grep -E 'CONFIG_(ENV_IS_IN_MMC|SYS_MMC_ENV_DEV|ENV_OFFSET|ENV_SIZE)' .cache/u-boot/.config`。

### ④-3 `kernel` —— 主线 Linux：Image + DTB + 模块

- **代码**：[build/parts/kernel.py](../build/parts/kernel.py)
- **怎么编译**：
  1. `fetch_git` 浅克隆 `CFG.kernel.ref`（当前 v6.15）到 `.cache/linux`。
  2. `make ARCH=arm64 defconfig`（通用 arm64 defconfig）。
  3. **叠加 config fragment**（`scripts/config`）：
     - rootfs/RAUC 需要：`EXT4_FS / SQUASHFS(+XZ+ZSTD) / OVERLAY_FS / BLK_DEV_LOOP / CONFIGFS_FS`
     - **RK3588 HDMI 显示**（新加）：`DRM_ROCKCHIP / ROCKCHIP_VOP2 / ROCKCHIP_DW_HDMI_QP / PHY_ROCKCHIP_SAMSUNG_HDPTX / DRM_FBDEV_EMULATION` → `olddefconfig`
  4. `make -j Image dtbs modules`；再 `modules_install` 到 staging 打包。
- **产物**：`output/kernel/{Image, rk3588s-orangepi-5.dtb, modules.tar.gz, kernel-release.txt}`
- **检查**：`cat output/kernel/kernel-release.txt && ls -lh output/kernel/`。`make dtbs` 会编译全部 arm64 DTB，但只有 `board.kernel_dtb` 指定的文件会被拷入 `output/kernel/`。

### ④-4 `rootfs` —— 根文件系统（Ubuntu via debootstrap）

- **代码**：[build/parts/rootfs.py](../build/parts/rootfs.py) —— 需 **root + `--privileged`**（chroot + bind mount）。
- **流程**：
  1. `debootstrap --arch=arm64 --variant=minbase --components=main,universe --include=<基础工具> noble /state/rootfs http://mirrors.ustc.edu.cn/ubuntu-ports`。原生 arm64 容器中第二阶段无需 qemu。当前包清单包括 systemd、SSH、sudo、网络、证书、ext4/扩容工具、Python、`libubootenv-tool`、`rauc` 和 `rauc-service`；不再预装 busybox/vim/htop 等调试工具。
  2. 写 `/etc/apt/sources.list`（noble + updates + security，全组件）。
  3. 解压内核 `modules.tar.gz`，拷 `Image` + dtb 到 `/boot`。
  4. 装 `uv`（快速 Python 包管理器，给 app venv 用）。
  5. 生成/复用 **RAUC 开发签名密钥** 到 `build/certs/`，写 `/etc/rauc/{system.conf,keyring.pem}`、`/etc/fw_env.config`（libubootenv 后端）。
  6. 写 `hostname/hosts/fstab`（data 分区 `x-systemd.makefs` 首启格式化）、`grow-data.service`（首启扩容 data 填满整卡）、`rauc-mark-good.service`、networkd(DHCP)。
  7. chroot 内建用户、设密码、`systemctl enable ssh/networkd/串口 getty/rauc/...`、`depmod`。
  8. 瘦身（`apt-get clean` + 删缓存）。
- **产物**：`/state/rootfs`（暂存树，交给 image/rauc）
- **检查**：进入挂载了 `opi5-state` 的容器后执行 `du -sh /state/rootfs`、`cat /state/rootfs/etc/os-release` 和 `ls /state/rootfs/lib/modules/`。

### ④-5 `app` —— 把应用装进 rootfs

- **代码**：[build/parts/app.py](../build/parts/app.py)；应用在 `app/apps/<name>/`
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
- **顺序**：必须在 `rootfs` 之后、`image` 之前（`uv run make.py all` 已保证）。

### ④-6 `image` —— 拼装 GPT A/B 可烧录镜像（无需 loop 设备）

- **代码**：[build/parts/image.py](../build/parts/image.py)
- **输入**：`idbloader.img`、`u-boot.itb`、`uboot/env/uboot-env.txt`、`/state/rootfs`
- **步骤**：
  1. `mke2fs -d /state/rootfs` 直接从暂存树**离线**造 `rootfs_a.ext4`（不挂载、不需要 loop）。
  2. `mkenvimage`（去注释后）把 [uboot-env.txt](../uboot/env/uboot-env.txt) 编成 `env.img`。
  3. `truncate` 空镜像 + `sgdisk` 建 3 个 GPT 分区：`rootfs_a` / `rootfs_b`（空，RAUC 首升填充）/ `data`。
  4. `dd` 把 idbloader(s64)、u-boot.itb(s16384)、env(14 MiB) 写进 GPT 与分区 1 之间的**裸区**；再把 `rootfs_a.ext4` `dd` 进分区 1。
  5. 若有 `bmaptool`，先为稀疏 raw 镜像生成 `output/orangepi5-ab.img.bmap`；再用 `xz -T0 -2` 压缩到 `output/orangepi5-ab.img.xz`。
- **检查**：`ls -lh output/orangepi5-ab.img.xz output/orangepi5-ab.img.bmap`（未安装 bmaptool 时只有 `.xz`）。

### ④-7 `rauc` —— 签名 A/B 升级包

- **代码**：[build/parts/rauc.py](../build/parts/rauc.py)
- **步骤**：`tar`（numeric owner + xattrs）打包 `/state/rootfs` → 写 `manifest.raucm`（`compatible=orangepi-5-rk3588s`, `format=plain`, `image.rootfs=rootfs.tar`）→ `rauc bundle --cert --key`（用 rootfs 阶段生成的 `build/certs/` 开发密钥签名）。
- **产物**：`output/orangepi5-update.raucb`
- **检查**：`rauc info --keyring=build/certs/ca.cert.pem output/orangepi5-update.raucb`；包版本默认按构建日期生成。要覆盖版本，需在构建容器内设置 `BUNDLE_VERSION`，或显式用 `docker run -e BUNDLE_VERSION=...` 传入；主机 wrapper 不会自动转发该变量。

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
├── make.py                     # 主机入口：all / <part> / flash / sim / shell / clean
├── config.toml                 # ★ 单一配置真源（版本/尺寸/偏移）
├── pyproject.toml / uv.lock    #   uv 项目定义（纯 stdlib，无第三方依赖）
├── uboot/env/uboot-env.txt     #   A/B 启动脚本（BOOT_ORDER/BOOT_x_LEFT + 回滚 + bootargs）
├── app/apps/<name>/            #   bin/ + *.service + overlay/ + requirements.txt
├── build/                      # ★ Python 构建系统（编排 + 各 part + 集成 + 容器 + 证书）
│   ├── orchestrator.py         #   编排器（part → build.parts.<name>.main()）
│   ├── lib.py                  #   公共函数 + 载入 config.toml(CFG) + STATE_DIR
│   ├── sim.py                  #   app 层 Docker 模拟（uv run make.py sim）
│   ├── parts/                  #   7 个 part 模块：
│   │   ├── bootloader.py       #   ① rkbin DDR + 主线 TF-A BL31 → .cache/firmware/
│   │   ├── uboot.py            #   ② U-Boot(env-in-MMC) → output/{idbloader.img,u-boot.itb}
│   │   ├── kernel.py           #   ③ Image + dtb + modules → output/kernel/
│   │   ├── rootfs.py           #   ④ Ubuntu(debootstrap) → 命名卷 /state/rootfs
│   │   ├── app.py              #   ⑤ 把 apps/* 装进 rootfs
│   │   ├── image.py            #   ⑥ GPT A/B 镜像组装 → output/*.img.xz (+ .bmap)
│   │   └── rauc.py             #   ⑦ 签名 RAUC 升级包 → output/*.raucb
│   ├── docker/Dockerfile       #   ubuntu:24.04 构建环境 + ubuntu-keyring + bmap-tools
│   └── certs/                  #   RAUC 签名密钥（gitignore，勿泄露）
├── rk3588_docker_simulation/   # app 层 Docker 模拟镜像（Dockerfile；构建/运行在 build/sim.py）
├── output/                     # 最终产物（gitignore）：*.img.xz, *.bmap, *.raucb, idbloader.img, u-boot.itb, kernel/
└── .cache/                     # 源码检出 + 中间产物（gitignore）
    ├── linux/ u-boot/ arm-trusted-firmware/ rkbin/   # 各上游源码浅克隆
    ├── firmware/{ddr.bin,bl31.elf}                   # bootloader 产物
    └── modules-staging/                              # 内核模块安装暂存
```

---

## 9. 构建后验证

产物体积、Linux release、RAUC 版本会随上游 ref 和 Ubuntu 仓库变化，不应把某次构建的数字当成固定值。每次构建后用下面的命令检查实际结果：

```bash
cat output/kernel/kernel-release.txt
ls -lh output/idbloader.img output/u-boot.itb output/kernel/*
ls -lh output/orangepi5-ab.img.xz
test ! -f output/orangepi5-ab.img.bmap || ls -lh output/orangepi5-ab.img.bmap
ls -lh output/orangepi5-update.raucb

# 在构建容器内验签和查看 manifest
rauc info --keyring=build/certs/ca.cert.pem output/orangepi5-update.raucb

# 查看 raw 镜像 GPT（raw 文件位于 opi5-state 卷的 /state/image/）
sgdisk -p /state/image/orangepi5-ab.img
```

未安装 `bmaptool` 时不会有 `.bmap`，烧录会退回完整 `dd`；这不是构建失败。

---

## 10. 动手：自己构建一遍

```bash
# 全量（进容器，自动建镜像/卷）
uv run make.py all

# 单个/多个部分（按序）
uv run make.py bootloader
uv run make.py kernel rootfs image

# 看解析后的配置
uv run make.py env

# 烧录（macOS: /dev/diskN；Linux: /dev/sdX）
uv run make.py flash /dev/diskN

# 只调应用层，不烧硬件（Docker 模拟 systemd）
uv run make.py sim systemd
```

硬依赖关系：`uboot`←`bootloader`；`rootfs`←`kernel`；`app`←`rootfs`；`image`←`uboot + rootfs + uboot-env.txt`；`rauc`←`rootfs + RAUC 密钥`。`app` 是对 rootfs 的可选修改，但要让应用同时进入首刷镜像和 OTA 包，应在 `image`、`rauc` 前执行。`all` 已按正确顺序排好。

---

## 11. 当前实现的几个注意点

1. RootFS 是 Ubuntu 24.04 noble/arm64，当前从 USTC 的 `ubuntu-ports` 镜像下载；官方源和清华、阿里镜像地址保留在 [config.toml](../config.toml) 注释中，网络环境变化时可切换。
2. 内核固定为 v6.15。v6.13 是 RK3588 主线 HDMI 支持的起点，v6.15 进一步改善 HDMI DDC，并包含 Orange Pi 5 Pro 设备树；显示 fragment 仍由 [build/parts/kernel.py](../build/parts/kernel.py) 显式叠加。
3. `--board orangepi-5-pro` 会联动选择 Pro 的 U-Boot defconfig、DTB 和 RAUC compatible；但 Pro 带 eMMC，正式烧录前必须确认 SD 在 U-Boot/Linux 中仍分别是 `mmc 0`/`mmcblk0`，否则要同步调整 env 和 `/etc/fw_env.config`。

---

## 12. 不借助 `make.py` 等构建脚本，纯命令行逐步构建

下面不调用 `make.py`、`build/orchestrator.py` 或 `build/parts/*.py`，而是把它们实际执行的外部命令展开。仍然使用仓库的 [Dockerfile](../build/docker/Dockerfile)、[uboot-env.txt](../uboot/env/uboot-env.txt) 和 app 源文件；否则还要手工安装整套 Linux 工具链、重写 A/B env 和应用源码，已不是同一构建输入。后文用 heredoc 写入的 `grow-data` 是目标机首启时运行的系统文件，不是用来代替这些命令的构建脚本。

基线是 **arm64 主机上的 Orange Pi 5 默认配置**。所有主机命令都在仓库根目录执行；进入容器后，所有命令都在 `/work` 执行，源码/中间产物写 `/work/.cache`，可交付产物写 `/work/output`，RootFS 和 raw 镜像写 Docker 卷中的 `/state`。

| 步骤 | 终端与当前目录 | 主要读取 | 主要写入 |
|---|---|---|---|
| 准备环境 | 主机：仓库根目录 | `build/docker/Dockerfile` | 镜像 `opi5-build`、卷 `opi5-state` |
| bootloader | 容器：`/work` | rkbin、TF-A 源码 | `.cache/firmware/{ddr.bin,bl31.elf}` |
| U-Boot | 容器：`/work` | U-Boot 源码、上一步固件 | `output/{idbloader.img,u-boot.itb}` |
| kernel | 容器：`/work` | Linux 源码 | `output/kernel/*`、`.cache/modules-staging/` |
| rootfs | 容器：`/work`，root/privileged | Ubuntu 包、内核产物 | `/state/rootfs`、`build/certs/*` |
| app | 容器：`/work`，root/privileged | `app/apps/*` | 修改 `/state/rootfs` |
| image | 容器：`/work` | RootFS、U-Boot 产物/env | `/state/image/*`、`output/*.img.{xz,bmap}` |
| RAUC | 容器：`/work` | RootFS、签名证书/私钥 | `/state/bundle/*`、`output/*.raucb` |

### 12.1 主机：创建构建环境并进入容器

所在目录：**主机的仓库根目录**。

```bash
docker build -t opi5-build ./build/docker
docker volume create opi5-state
docker run --rm -it --privileged \
  -v opi5-state:/state \
  -v "$PWD":/work \
  -w /work \
  opi5-build bash
```

`--privileged` 是后面 debootstrap/chroot 挂载 `/proc`、`/sys`、`/dev` 所需。这个容器从此一直用到 12.9；不要在中途退出，否则重新进入时要用同一卷和同一组挂载参数。

### 12.2 容器：设置本次手工构建参数

所在目录：**容器 `/work`**。这些值逐项对应当前 [config.toml](../config.toml)。

```bash
cd /work

export BUILD=/work/.cache
export OUT=/work/output
export STATE=/state
export ARCH=arm64
export CROSS_COMPILE=
export NPROC="$(nproc)"

export UBOOT_DEFCONFIG=orangepi-5-rk3588s_defconfig
export KERNEL_DTB=rockchip/rk3588s-orangepi-5.dtb
export DTB_NAME=rk3588s-orangepi-5.dtb
export RAUC_COMPAT=orangepi-5-rk3588s

export ROOTFS=/state/rootfs
export ROOTFS_USER=kaijjian
export ROOTFS_PASSWORD="${ROOTFS_PASSWORD:-123456}"
export ROOT_PASSWORD="${ROOT_PASSWORD:-3597}"
export SUITE=noble
export MIRROR=http://mirrors.ustc.edu.cn/ubuntu-ports

mkdir -p "$BUILD" "$OUT/kernel" "$STATE"
```

如果是在 x86_64 容器中交叉编译固件和内核，先改成 `export CROSS_COMPILE=aarch64-linux-gnu-`。这个前缀会让构建系统使用:
```
gcc      → aarch64-linux-gnu-gcc
g++      → aarch64-linux-gnu-g++
ld       → aarch64-linux-gnu-ld
as       → aarch64-linux-gnu-as
ar       → aarch64-linux-gnu-ar
objcopy  → aarch64-linux-gnu-objcopy
strip    → aarch64-linux-gnu-strip
```
RootFS 的 arm64 debootstrap 还需要 qemu/binfmt；当前文档的完整命令按 Apple Silicon/arm64 容器的原生执行路径编写:
```
gcc、ld、as、objcopy ... ...

# gcc -dumpmachine
aarch64-linux-gnu
```

Orange Pi 5 Pro 改用下面四个值；其余命令不变，但烧录前仍须核对 SD/eMMC 设备号：

```bash
export UBOOT_DEFCONFIG=orangepi-5-pro-rk3588s_defconfig
export KERNEL_DTB=rockchip/rk3588s-orangepi-5-pro.dtb
export DTB_NAME=rk3588s-orangepi-5-pro.dtb
export RAUC_COMPAT=orangepi-5-pro-rk3588s
```

### 12.3 bootloader：准备 DDR TPL，编译 TF-A BL31

所在目录：**容器 `/work`**。以下 `git clone` 按全新 `.cache` 编写；若目标目录已存在，应改用 `git -C <目录> fetch --depth 1 origin <ref>` 和 `git -C <目录> checkout FETCH_HEAD`。

```bash
cd /work
git clone --depth 1 --branch master \
  https://github.com/rockchip-linux/rkbin.git "$BUILD/rkbin"

mkdir -p "$BUILD/firmware"
DDR_BIN="$(find "$BUILD/rkbin/bin/rk35" -maxdepth 1 -type f \
  -name 'rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v*.bin' | sort -V | tail -1)"
test -n "$DDR_BIN" && test -f "$DDR_BIN"
cp "$DDR_BIN" "$BUILD/firmware/ddr.bin"

git clone --depth 1 --branch v2.12.0 \
  https://github.com/ARM-software/arm-trusted-firmware.git \
  "$BUILD/arm-trusted-firmware"
make -C "$BUILD/arm-trusted-firmware" -j"$NPROC" \
  CROSS_COMPILE="$CROSS_COMPILE" PLAT=rk3588 bl31
cp "$BUILD/arm-trusted-firmware/build/rk3588/release/bl31/bl31.elf" \
  "$BUILD/firmware/bl31.elf"

ls -l "$BUILD/firmware/ddr.bin" "$BUILD/firmware/bl31.elf"
```

`DDR_BIN` 是 rkbin 提供的闭源 DDR 初始化 blob，只做选择和复制；TF-A 的 C/汇编源码则被编译成 EL3 固件 `bl31.elf`。二者是下一步 U-Boot/binman 的输入。

### 12.4 U-Boot：配置 env-in-MMC 并生成落盘镜像

所在目录：**容器 `/work`**。

```bash
cd /work
test -f "$BUILD/firmware/ddr.bin"
test -f "$BUILD/firmware/bl31.elf"

git clone --depth 1 --branch v2025.01 \
  https://github.com/u-boot/u-boot.git "$BUILD/u-boot"

make -C "$BUILD/u-boot" CROSS_COMPILE="$CROSS_COMPILE" "$UBOOT_DEFCONFIG"

"$BUILD/u-boot/scripts/config" --file "$BUILD/u-boot/.config" \
  -d ENV_IS_NOWHERE -e ENV_IS_IN_MMC
"$BUILD/u-boot/scripts/config" --file "$BUILD/u-boot/.config" \
  --set-val ENV_OFFSET 0xE00000
"$BUILD/u-boot/scripts/config" --file "$BUILD/u-boot/.config" \
  --set-val ENV_SIZE 0x8000
"$BUILD/u-boot/scripts/config" --file "$BUILD/u-boot/.config" \
  --set-val SYS_MMC_ENV_DEV 0
"$BUILD/u-boot/scripts/config" --file "$BUILD/u-boot/.config" \
  -e CMD_EXT4 -e FS_EXT4 -e CMD_SETEXPR -e CMD_SAVEENV

make -C "$BUILD/u-boot" CROSS_COMPILE="$CROSS_COMPILE" olddefconfig
make -C "$BUILD/u-boot" -j"$NPROC" CROSS_COMPILE="$CROSS_COMPILE" \
  BL31="$BUILD/firmware/bl31.elf" \
  ROCKCHIP_TPL="$BUILD/firmware/ddr.bin"

cp "$BUILD/u-boot/idbloader.img" "$OUT/idbloader.img"
cp "$BUILD/u-boot/u-boot.itb" "$OUT/u-boot.itb"
ls -lh "$OUT/idbloader.img" "$OUT/u-boot.itb"
```

#### 12.4.1 `orangepi-5-rk3588s_defconfig` 解析

`orangepi-5-rk3588s_defconfig` 位于 U-Boot 源码的
`configs/orangepi-5-rk3588s_defconfig`。它是 Orange Pi 5 的**板级最小配置种子**，
不是最终参与编译的完整配置。下面这条命令读取它并根据各级 Kconfig 的默认值、
依赖和 `select/imply` 关系生成完整的 `.cache/u-boot/.config`：

```bash
make -C "$BUILD/u-boot" CROSS_COMPILE="$CROSS_COMPILE" \
  orangepi-5-rk3588s_defconfig
```

当前 U-Boot v2025.01 中，该 defconfig 的配置可按功能分成以下几组。表里的
“关闭”对应 `# CONFIG_... is not set`。

| 配置 | 含义 |
|---|---|
| `CONFIG_ARM=y` | 构建 ARM 架构的 U-Boot。RK3588S 实际运行在 AArch64/ARM64 模式。 |
| `CONFIG_ARCH_ROCKCHIP=y` | 启用 Rockchip SoC 公共代码、驱动和构建规则。 |
| `CONFIG_ROCKCHIP_RK3588=y` | 选择 RK3588/RK3588S SoC 系列支持。 |
| `CONFIG_TARGET_EVB_RK3588=y` | 使用 RK3588 EVB 公共板级 target；Orange Pi 5 的差异主要由设备树描述。 |
| `CONFIG_DEFAULT_DEVICE_TREE="rockchip/rk3588s-orangepi-5"` | 指定 U-Boot 自身编译、binman 打包时使用的默认设备树，不带 `.dtb` 后缀。 |
| `CONFIG_DEFAULT_FDT_FILE="rockchip/rk3588s-orangepi-5.dtb"` | 设置默认传给 Linux 的 DTB 文件名。项目的 A/B env 后续也显式设置 `fdtfile`。 |
| `CONFIG_SKIP_LOWLEVEL_INIT=y` | U-Boot proper 跳过已由 BootROM/TPL/SPL 完成的底层初始化，避免重复初始化。 |
| `CONFIG_COUNTER_FREQUENCY=24000000` | ARM 通用计数器频率为 24 MHz，供延时和时间计算使用。 |
| `CONFIG_SYS_LOAD_ADDR=0xc00800` | `load` 等命令未另给地址时采用的默认内存加载地址。项目启动脚本会另外指定 `kernel_addr_r`。 |

| 配置 | 含义 |
|---|---|
| `CONFIG_SPL_MAX_SIZE=0x40000` | 限制 SPL 最大尺寸为 256 KiB，防止超出启动介质布局允许的空间。 |
| `CONFIG_SPL_PAD_TO=0x7f8000` | 按 Rockchip 镜像布局把 SPL 相关输出填充到指定边界，供后续镜像拼装。 |
| `CONFIG_SPL_ATF=y` | SPL 能装载并跳转到 ARM Trusted Firmware；这里对应上一阶段生成的 `bl31.elf`。 |
| `CONFIG_SPL_LOAD_FIT=y` | SPL 从 FIT 容器加载 U-Boot proper、BL31、设备树等后续镜像。 |
| `CONFIG_SPL_FIT_SIGNATURE=y` | 给 SPL 加入 FIT 签名校验能力；是否真正强制验签还取决于 FIT 和密钥配置。 |
| `CONFIG_SPL_RAW_IMAGE_SUPPORT` 关闭 | 不走裸的 U-Boot proper 镜像加载路径，主要使用 FIT。 |
| `CONFIG_SPL_OF_CONTROL=y` | SPL 使用设备树描述硬件。 |
| `CONFIG_OF_LIVE=y` | U-Boot proper 使用可动态访问和修改的 live device tree，而不只通过扁平 FDT 接口读取原始 blob。 |
| `CONFIG_OF_SPL_REMOVE_PROPS="..."` | 构建精简 SPL 设备树时删除不需要的属性，降低 SPL 体积。 |
| `CONFIG_SPL_DM_SEQ_ALIAS=y` | SPL 的 Driver Model 按设备树 alias 保持设备序号稳定，例如 MMC 编号。 |
| `CONFIG_SPL_REGMAP=y`、`CONFIG_SPL_SYSCON=y` | SPL 可通过 regmap/syscon 访问 SoC 控制寄存器。 |
| `CONFIG_SPL_CLK=y`、`CONFIG_SPL_PINCTRL=y` | SPL 阶段启用时钟和 pinctrl 框架。 |
| `CONFIG_SPL_RAM=y` | SPL 阶段启用 RAM 设备模型；实际 DRAM 初始化首先依赖传入的 Rockchip DDR TPL。 |
| `CONFIG_SPL_SERIAL=y` | SPL 阶段提供串口输出，便于查看早期启动日志。 |
| `CONFIG_SPL_DOS_PARTITION` 关闭 | SPL 不加入 DOS/MBR 分区解析，减少早期阶段体积；本项目的 Linux 分区使用 GPT。 |

| 配置 | 含义 |
|---|---|
| `CONFIG_ROCKCHIP_SPI_IMAGE=y` | 支持生成 Rockchip SPI 启动布局的镜像格式。 |
| `CONFIG_SPL_SPI=y`、`CONFIG_SPL_SPI_FLASH_SUPPORT=y` | SPL 能访问 SPI 总线和 SPI NOR flash。 |
| `CONFIG_SPL_SPI_LOAD=y` | SPL 能从 SPI flash 装载后续阶段。 |
| `CONFIG_SYS_SPI_U_BOOT_OFFS=0x60000` | 走 SPI 启动路径时，后续 U-Boot 镜像位于 SPI flash 的 `0x60000` 偏移。它不是本项目 SD 卡上 `u-boot.itb` 的 8 MiB 偏移。 |
| `CONFIG_SF_DEFAULT_BUS=5` | `sf` 命令默认使用 SPI 总线 5。 |
| `CONFIG_SF_DEFAULT_SPEED=24000000` | SPI flash 默认时钟为 24 MHz。 |
| `CONFIG_SF_DEFAULT_MODE=0x2000` | SPI flash 默认 mode flags；`0x2000` 表示接收方向使用 quad 数据线能力。 |
| `CONFIG_SPI_FLASH_SFDP_SUPPORT=y` | 读取 SFDP 参数表识别 SPI NOR 的容量、擦写能力和时序。 |
| `CONFIG_SPI_FLASH_XMC=y` | 启用 XMC 品牌 SPI NOR 支持。 |
| `CONFIG_ROCKCHIP_SFC=y` | 启用 Rockchip Serial Flash Controller 驱动。 |

| 配置 | 含义 |
|---|---|
| `CONFIG_DEBUG_UART=y` | 启用完整串口驱动建立前可用的早期调试 UART。 |
| `CONFIG_DEBUG_UART_BASE=0xFEB50000` | RK3588S 调试 UART 寄存器基地址。 |
| `CONFIG_DEBUG_UART_CLOCK=24000000` | 调试 UART 输入时钟为 24 MHz。 |
| `CONFIG_DEBUG_UART_SHIFT=2` | UART 寄存器间距为 `1 << 2`，即 4 字节。 |
| `CONFIG_SYS_NS16550_MEM32=y` | 使用 32 位内存访问方式操作 NS16550 兼容 UART。 |
| `CONFIG_BAUDRATE=1500000` | U-Boot 控制台默认波特率为 1,500,000。串口终端也必须使用相同波特率。 |
| `CONFIG_DISPLAY_CPUINFO` 关闭 | 启动时不打印通用 CPU 信息，减少日志。 |
| `CONFIG_DISPLAY_BOARDINFO_LATE=y` | 在较晚阶段、板级信息准备好后打印板信息。 |
| `CONFIG_ERRNO_STR=y` | 命令报错时可显示 errno 对应的可读字符串。 |

| 配置 | 含义 |
|---|---|
| `CONFIG_FIT=y`、`CONFIG_FIT_VERBOSE=y` | 支持 FIT 镜像并输出较详细的 FIT 解析信息。 |
| `CONFIG_LEGACY_IMAGE_FORMAT=y` | 同时保留旧式 U-Boot image 格式支持。 |
| `CONFIG_CMD_GPIO=y` | 提供 `gpio` 命令。 |
| `CONFIG_CMD_GPT=y` | 提供 GPT 分区查看和修改命令。 |
| `CONFIG_CMD_I2C=y` | 提供 I²C 调试命令。 |
| `CONFIG_CMD_MMC=y` | 提供 `mmc` 命令，是从 SD/eMMC 启动和排查设备编号的基础。 |
| `CONFIG_CMD_PCI=y` | 提供 PCI/PCIe 枚举命令。 |
| `CONFIG_CMD_USB=y` | 提供 USB 枚举与存储访问命令。 |
| `CONFIG_CMD_REGULATOR=y` | 提供 regulator 查看和控制命令。 |
| `CONFIG_CMD_SETEXPR` 关闭 | 上游默认没有表达式计算命令；项目后面会打开，用于递减 A/B 剩余启动次数。 |

| 配置 | 含义 |
|---|---|
| `CONFIG_PCI=y` | 启用 PCI 总线框架。 |
| `CONFIG_PCIE_DW_ROCKCHIP=y` | 启用 Rockchip DesignWare PCIe 控制器。 |
| `CONFIG_NVME_PCI=y` | 支持 PCIe NVMe 存储。 |
| `CONFIG_AHCI=y`、`CONFIG_AHCI_PCI=y` | 启用 AHCI 及 PCI AHCI 存储支持。 |
| `CONFIG_DWC_AHCI=y` | 启用 DesignWare AHCI 控制器驱动。 |
| `CONFIG_SCSI=y` | 提供 SCSI 层，供 SATA/USB 等块设备路径使用。 |
| `CONFIG_MMC_DW=y`、`CONFIG_MMC_DW_ROCKCHIP=y` | 启用 DesignWare MMC 控制器及 Rockchip 适配层，访问 SD/eMMC。 |
| `CONFIG_SUPPORT_EMMC_RPMB=y` | 支持 eMMC Replay Protected Memory Block；Orange Pi 5 无板载 eMMC，但公共 RK3588 配置保留该能力。 |
| `CONFIG_USB=y` | 启用 USB 核心。 |
| `CONFIG_USB_XHCI_HCD=y` | 启用 USB 3.x xHCI host。 |
| `CONFIG_USB_EHCI_HCD=y`、`CONFIG_USB_EHCI_GENERIC=y` | 启用 USB 2.0 EHCI host 及通用适配。 |
| `CONFIG_USB_OHCI_HCD=y`、`CONFIG_USB_OHCI_GENERIC=y` | 启用 USB 1.x OHCI host 及通用适配。 |
| `CONFIG_USB_DWC3=y`、`CONFIG_USB_DWC3_GENERIC=y` | 启用 DesignWare USB3 控制器及通用 glue 驱动。 |

| 配置 | 含义 |
|---|---|
| `CONFIG_ROCKCHIP_GPIO=y` | 启用 Rockchip GPIO 控制器。 |
| `CONFIG_SYS_I2C_ROCKCHIP=y` | 启用 Rockchip I²C 控制器。 |
| `CONFIG_MISC=y` | 启用 U-Boot miscellaneous device class，供部分 SoC/板级设备使用。 |
| `CONFIG_PHY_MOTORCOMM=y` | 支持 Motorcomm 以太网 PHY。 |
| `CONFIG_DWC_ETH_QOS=y`、`CONFIG_DWC_ETH_QOS_ROCKCHIP=y` | 启用 DesignWare EQoS 网卡及 Rockchip 适配层。 |
| `CONFIG_PHY_ROCKCHIP_INNO_USB2=y` | 启用 Rockchip Innosilicon USB2 PHY。 |
| `CONFIG_PHY_ROCKCHIP_NANENG_COMBOPHY=y` | 启用 Rockchip Naneng Combo PHY，服务 PCIe/SATA/USB3 等高速接口。 |
| `CONFIG_PHY_ROCKCHIP_USBDP=y` | 启用 Rockchip USB/DisplayPort Combo PHY。 |
| `CONFIG_PWM_ROCKCHIP=y` | 启用 Rockchip PWM 控制器。 |
| `CONFIG_SYSRESET=y` | 启用统一系统复位框架，使 `reset` 等路径可调用 SoC reset 驱动。 |

这些选项说明上游 defconfig 主要解决“U-Boot 能在 Orange Pi 5/RK3588S 上运行并访问
MMC、USB、PCIe、网络等硬件”。它默认没有完整实现本项目需要的“把 RAUC A/B 状态
持久保存到 SD 卡并按 ext4 分区启动”，所以还要进行下一层修改。

#### 12.4.2 为什么二次修改 `.config`

`scripts/config` 是非交互修改 Kconfig 文件的工具：`-d` 表示 disable，`-e` 表示
enable，`--set-val` 设置数值。修改后必须运行 `olddefconfig`，让 Kconfig 重新检查依赖、
补齐新选项的默认值并生成一致的最终 `.config`。

| 修改 | 最终配置 | 作用 |
|---|---|---|
| `-d ENV_IS_NOWHERE` | `CONFIG_ENV_IS_NOWHERE` 关闭 | 取消“环境变量只存在于内存、每次重启恢复默认值”的后端。否则 `saveenv`、RAUC 和 Linux 写入的 A/B 状态不会跨重启保存。 |
| `-e ENV_IS_IN_MMC` | `CONFIG_ENV_IS_IN_MMC=y` | 把 U-Boot environment 保存到 MMC 类设备的原始区域。这里的 MMC 包括 SD/eMMC，并不是把 env 保存成 ext4 文件。 |
| `ENV_OFFSET=0xE00000` | `CONFIG_ENV_OFFSET=0xE00000` | env 从所选 MMC user area 起点偏移 14 MiB；本项目把它放在第一个 GPT 分区 16 MiB 起点之前的 raw 区域。 |
| `ENV_SIZE=0x8000` | `CONFIG_ENV_SIZE=0x8000` | env 区域大小为 32 KiB，包含 CRC 和 `name=value` 数据。`mkenvimage -s` 和 Linux 的 `fw_env.config` 必须使用相同大小。 |
| `SYS_MMC_ENV_DEV=0` | `CONFIG_SYS_MMC_ENV_DEV=0` | 在 U-Boot 的设备编号空间中选择 `mmc 0` 保存 env。Orange Pi 5 默认假定它是 SD；5 Pro 有 eMMC，必须实机确认枚举。 |
| `-e CMD_EXT4` | `CONFIG_CMD_EXT4=y` | 提供 `ext4load` 等命令；`uboot-env.txt` 用它从 `rootfs_a` 或 `rootfs_b` 分区加载 `/boot/Image` 和 DTB。 |
| `-e FS_EXT4` | `CONFIG_FS_EXT4=y` | 加入 ext4 读取实现。`CMD_EXT4` 当前也会自动 `select FS_EXT4`，这里显式开启是为了把启动依赖写清楚。 |
| `-e CMD_SETEXPR` | `CONFIG_CMD_SETEXPR=y` | 提供整数/表达式计算；A/B 脚本用 `setexpr BOOT_A_LEFT ... - 1` 或 `BOOT_B_LEFT` 递减剩余启动次数。 |
| `-e CMD_SAVEENV` | `CONFIG_CMD_SAVEENV=y` | 提供 `saveenv`，把递减后的尝试次数和启动顺序写回 14 MiB env 区；断电或重启后仍能据此回滚。 |

整个 A/B 状态链路如下：

```text
image 阶段：uboot-env.txt
  → mkenvimage -s 0x8000
  → env.img 写到 SD 偏移 0xE00000
  → U-Boot 从 mmc 0 的同一位置读取 BOOT_ORDER/BOOT_x_LEFT
  → setexpr 递减次数，saveenv 写回
  → ext4load 从选中的 rootfs_a/rootfs_b 加载 Image 和 DTB

Linux/RAUC：
  /etc/fw_env.config = /dev/mmcblk0 0xE00000 0x8000
  → fw_printenv/fw_setenv 读写同一 env
  → RAUC 调整 BOOT_ORDER/BOOT_x_LEFT
  → 下次重启由 U-Boot 执行新槽尝试或失败回滚
```

因此 `SYS_MMC_ENV_DEV=0`、`ENV_OFFSET=0xE00000` 和 `ENV_SIZE=0x8000`
不是可以各自独立修改的普通参数。它们必须同时与以下位置一致：

1. `config.toml` 的 `storage.env_offset_bytes` 和 `storage.env_size_bytes`；
2. image 阶段 `dd env.img` 的落盘偏移；
3. RootFS 中 `/etc/fw_env.config` 的设备、偏移和大小；
4. 实机上 U-Boot `mmc 0` 与 Linux `/dev/mmcblk0` 是否确实指向同一张卡。

这一步最终修改 `.cache/u-boot/.config`，编译 U-Boot SPL/proper，并把
`ddr.bin`、`bl31.elf` 打包为 `idbloader.img` 和 `u-boot.itb`。

#### 12.4.3 `idbloader.img` 与 `u-boot.itb` 的区别

它们是 RK3588S 启动链中两个不同阶段的镜像，职责、内容和落盘位置都不同：

```text
RK3588S BootROM
  → idbloader.img（DDR TPL + SPL）
  → u-boot.itb（BL31 + U-Boot proper + U-Boot DTB）
  → Linux Image + Linux DTB
  → RootFS
```

| 文件 | 主要内容 | 核心用途 |
|---|---|---|
| `.cache/u-boot/idbloader.img` | Rockchip DDR TPL + U-Boot SPL | 初始化 DRAM 和最基本的硬件，然后装载下一阶段 |
| `.cache/u-boot/u-boot.itb` | TF-A BL31 + U-Boot proper + U-Boot DTB | 运行完整 U-Boot，执行 A/B 选槽并加载 Linux |

##### `idbloader.img`：让 DRAM 可用并启动 SPL

`idbloader.img` 的逻辑组成是：

```text
idbloader.img
├── Rockchip DDR TPL
└── U-Boot SPL
```

- **DDR TPL** 来自 `.cache/firmware/ddr.bin`。CPU 上电时 DRAM 尚不可用，
  它负责配置 RK3588S 的内存控制器和 LPDDR4X 时序。
- **SPL（Secondary Program Loader）** 是精简的 U-Boot 早期阶段。DRAM 初始化
  完成后，它初始化装载下一阶段所需的少量设备，从存储介质读取并解析
  `u-boot.itb`。

本项目把它写到 SD 卡第 64 个 512 字节扇区，也就是 32 KiB 偏移：

```text
64 × 512 B = 32768 B = 32 KiB
```

对应配置和等价写入命令是：

```toml
idbloader_offset_sectors = 64
```

```bash
dd if=output/idbloader.img \
   of=/state/image/orangepi5-ab.img \
   bs=512 seek=64 conv=notrunc
```

如果它缺失或损坏，BootROM 无法进入正常的 DDR/SPL 阶段，通常表现为完全不启动、
串口没有输出，或者只有 BootROM/loader 级错误。

##### `u-boot.itb`：运行完整 U-Boot 并启动 Linux

ITB 是 **Image Tree Blob**，即 FIT（Flattened Image Tree）格式的多组件镜像容器：

```text
u-boot.itb
├── TF-A BL31
├── U-Boot proper
└── U-Boot DTB
```

- **TF-A BL31** 来自 `.cache/firmware/bl31.elf`，运行在 ARM EL3，提供 PSCI、
  CPU 电源管理和 Secure Monitor 等服务。
- **U-Boot proper** 是功能完整的 U-Boot，包含命令解释器、MMC/ext4 等驱动和
  本项目需要的 A/B 启动逻辑。
- **U-Boot DTB** 描述 U-Boot 阶段要访问的 Orange Pi 5/RK3588S 硬件。

SPL 解析 FIT 后加载 BL31、U-Boot proper 和设备树；控制流先进入 BL31，再进入
合适异常级上的 U-Boot proper。完整 U-Boot 随后执行 `uboot-env.txt` 中的逻辑：

```text
读取 BOOT_ORDER
  → 检查 BOOT_A_LEFT / BOOT_B_LEFT
  → 选择 rootfs_a 或 rootfs_b
  → 递减尝试次数并 saveenv
  → ext4load /boot/Image
  → ext4load /boot/<Linux DTB>
  → 设置 bootargs
  → booti 启动 Linux
```

本项目把 `u-boot.itb` 写到第 16384 个 512 字节扇区，也就是 8 MiB 偏移：

```text
16384 × 512 B = 8388608 B = 8 MiB
```

对应配置和等价写入命令是：

```toml
uboot_itb_offset_sectors = 16384
```

```bash
dd if=output/u-boot.itb \
   of=/state/image/orangepi5-ab.img \
   bs=512 seek=16384 conv=notrunc
```

如果它缺失或损坏，BootROM、DDR TPL 和 SPL 可能已经正常运行，但 SPL 无法找到、
校验或解析后续 FIT，因而不能进入完整 U-Boot；串口通常可以看到 SPL/FIT 装载错误。

##### 两个 DTB 不能混为一谈

`u-boot.itb` 内的 DTB 与 RootFS `/boot` 下的 Linux DTB 用途不同：

| DTB | 使用者 | 用途 |
|---|---|---|
| `u-boot.itb` 内的 U-Boot DTB | U-Boot 自身 | 让 SPL/U-Boot 识别启动阶段所需的 MMC、串口、时钟、GPIO 等硬件 |
| `/boot/rk3588s-orangepi-5.dtb` | Linux 内核 | 由 U-Boot 和 `Image` 一起加载并传给 Linux，描述 Linux 接管后的整机硬件 |

二者通常来自同一块板的设备树体系，但由不同源码和构建阶段生成，不能因为文件名或
硬件目标相近就任意互换。

最终镜像中，这些内容位于第一个 GPT 分区之前的 raw 区域：

```text
SD/raw image
├── 32 KiB：idbloader.img
├── 8 MiB ：u-boot.itb
├── 14 MiB：U-Boot env（32 KiB）
└── 16 MiB：GPT 分区 1 rootfs_a 开始
```

一句话概括：

```text
idbloader.img：让内存可用，并把完整 U-Boot 加载起来。
u-boot.itb：运行完整启动管理逻辑，并把 Linux 加载起来。
```

### 12.5 kernel：编译 Image、DTB 和模块

所在目录：**容器 `/work`**。

```bash
cd /work
git clone --depth 1 --branch v6.15 \
  https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git \
  "$BUILD/linux"

make -C "$BUILD/linux" ARCH="$ARCH" CROSS_COMPILE="$CROSS_COMPILE" defconfig

"$BUILD/linux/scripts/config" --file "$BUILD/linux/.config" \
  -e EXT4_FS -e SQUASHFS -e SQUASHFS_XZ -e SQUASHFS_ZSTD \
  -e OVERLAY_FS -e BLK_DEV_LOOP -e CONFIGFS_FS
"$BUILD/linux/scripts/config" --file "$BUILD/linux/.config" \
  -m DRM_ROCKCHIP -e ROCKCHIP_VOP2 -e ROCKCHIP_DW_HDMI_QP \
  -m PHY_ROCKCHIP_SAMSUNG_HDPTX -e DRM_FBDEV_EMULATION

make -C "$BUILD/linux" ARCH="$ARCH" CROSS_COMPILE="$CROSS_COMPILE" olddefconfig
make -C "$BUILD/linux" -j"$NPROC" ARCH="$ARCH" \
  CROSS_COMPILE="$CROSS_COMPILE" Image dtbs modules

KREL="$(make -s -C "$BUILD/linux" ARCH="$ARCH" \
  CROSS_COMPILE="$CROSS_COMPILE" kernelrelease)"
rm -rf "$BUILD/modules-staging"
mkdir -p "$BUILD/modules-staging" "$OUT/kernel"
make -C "$BUILD/linux" ARCH="$ARCH" CROSS_COMPILE="$CROSS_COMPILE" \
  INSTALL_MOD_PATH="$BUILD/modules-staging" modules_install

cp "$BUILD/linux/arch/arm64/boot/Image" "$OUT/kernel/Image"
cp "$BUILD/linux/arch/arm64/boot/dts/$KERNEL_DTB" "$OUT/kernel/$DTB_NAME"
printf '%s\n' "$KREL" > "$OUT/kernel/kernel-release.txt"
tar -C "$BUILD/modules-staging" -czf "$OUT/kernel/modules.tar.gz" lib/modules

cat "$OUT/kernel/kernel-release.txt"
ls -lh "$OUT/kernel"
```

输入是 Linux v6.15 源码和两段 config fragment；输出的 `Image`/DTB 会进入 RootFS 的 `/boot`，`modules.tar.gz` 会解到 `/lib/modules/$KREL`。

#### 12.5.1 `defconfig`、config fragment 与最终 `.config`

这里使用的是 Linux 的通用 ARM64 配置：

```bash
make -C "$BUILD/linux" ARCH=arm64 defconfig
```

它读取 `arch/arm64/configs/defconfig`，生成 `.cache/linux/.config`。与 U-Boot 的
`orangepi-5-rk3588s_defconfig` 不同，Linux 主线没有为 Orange Pi 5 单独执行一个
板级 defconfig；通用 ARM64 defconfig 同时包含 Rockchip、Qualcomm、NXP、Allwinner
等多种 ARM64 平台。具体选择 Orange Pi 5 硬件的是后面编译和加载的
`rk3588s-orangepi-5.dtb`。

内核配置值有三种常见状态：

| 状态 | 含义 | 产物位置 |
|---|---|---|
| `y` | 内建进内核 | 位于 `Image` 中，启动早期即可使用 |
| `m` | 编译成可加载模块 | 位于 `modules.tar.gz`，解压后在 `/lib/modules/$KREL/` |
| `n` 或未出现 | 不编译该功能 | 没有对应内核代码或模块 |

`scripts/config -e NAME` 把选项设为 `y`，`-m NAME` 把 tristate 选项设为 `m`。
这两段命令是本项目叠加在 ARM64 defconfig 上的 config fragment：

```bash
"$BUILD/linux/scripts/config" --file "$BUILD/linux/.config" \
  -e EXT4_FS -e SQUASHFS -e SQUASHFS_XZ -e SQUASHFS_ZSTD \
  -e OVERLAY_FS -e BLK_DEV_LOOP -e CONFIGFS_FS

"$BUILD/linux/scripts/config" --file "$BUILD/linux/.config" \
  -m DRM_ROCKCHIP -e ROCKCHIP_VOP2 -e ROCKCHIP_DW_HDMI_QP \
  -m PHY_ROCKCHIP_SAMSUNG_HDPTX -e DRM_FBDEV_EMULATION
```

随后执行：

```bash
make -C "$BUILD/linux" ARCH="$ARCH" \
  CROSS_COMPILE="$CROSS_COMPILE" olddefconfig
```

`olddefconfig` 会检查依赖、执行 Kconfig 的 `select/imply`、为新出现的选项采用默认值，
并生成内部一致的最终 `.config`。因此不要把 `scripts/config` 后、`olddefconfig` 前的
临时文件直接视为最终构建配置。

#### 12.5.2 RootFS、RAUC 和文件系统配置

| 显式设置 | v6.15 ARM64 基线 | 最终状态 | 用途 |
|---|---:|---:|---|
| `CONFIG_EXT4_FS` | `y` | `y` | ext4 驱动。A/B 槽 `rootfs_a/rootfs_b` 都是 ext4；必须内建，内核挂载根文件系统时还不能依赖根文件系统里的模块。 |
| `CONFIG_SQUASHFS` | `y` | `y` | 读取 SquashFS 只读压缩文件系统。RAUC bundle 外层使用 SquashFS，RAUC 校验并挂载 bundle 时需要它。 |
| `CONFIG_SQUASHFS_XZ` | `n` | `y` | 读取采用 XZ 压缩的 SquashFS，并自动选择 `CONFIG_XZ_DEC`。压缩率较高，但解压更消耗 CPU/内存。 |
| `CONFIG_SQUASHFS_ZSTD` | `n` | `y` | 读取采用 Zstandard 压缩的 SquashFS，并自动选择 `CONFIG_ZSTD_DECOMPRESS`。通常比 XZ 解压更快。 |
| `CONFIG_OVERLAY_FS` | `m` | `y` | 把只读 lower layer 与可写 upper layer 合成一个文件系统。当前首刷 RootFS 直接使用 ext4，但将它内建可支持只读系统、容器或应用 overlay 等扩展路径。 |
| `CONFIG_BLK_DEV_LOOP` | `y` | `y` | 把普通文件映射成块设备。RAUC/SquashFS bundle 的挂载和常见镜像操作会使用 loop device。 |
| `CONFIG_CONFIGFS_FS` | `y` | `y` | 提供由用户空间创建和配置内核对象的 configfs。USB gadget 等子系统会使用它；它不是 ext4 或 RAUC A/B 状态本身的直接依赖，但项目显式保留这一系统能力。 |

这里需要区分“脚本显式设置”和“相对基线真的改变”：

```text
真正改变：
  SQUASHFS_XZ   n → y
  SQUASHFS_ZSTD n → y
  OVERLAY_FS    m → y

再次锁定为基线已有状态：
  EXT4_FS       y → y
  SQUASHFS      y → y
  BLK_DEV_LOOP  y → y
  CONFIGFS_FS   y → y
```

后面四项虽然在 v6.15 ARM64 defconfig 中已经启用，项目仍显式设置它们。这样将来切换
内核版本或上游 defconfig 默认值变化时，构建所需能力不会无意消失。

#### 12.5.3 RK3588 HDMI 显示配置

RK3588 的 HDMI 输出不是一个单独驱动，而是一条由显示控制器、DRM/KMS、HDMI-QP
控制器和物理层组成的链路：

```text
应用/控制台
  → DRM/KMS
  → Rockchip DRM
  → RK3588 VOP2 显示控制器
  → Synopsys DesignWare HDMI QP
  → Samsung HDPTX PHY
  → HDMI 显示器
```

| 显式设置 | v6.15 ARM64 基线 | 最终状态 | 用途 |
|---|---:|---:|---|
| `CONFIG_DRM_ROCKCHIP` | `m` | `m` | Rockchip DRM/KMS 主驱动，负责显示模式设置和 framebuffer/GEM 管理。生成 `rockchipdrm.ko`。 |
| `CONFIG_ROCKCHIP_VOP2` | `y` | `y` | 启用 VOP2 显示控制器代码；RK3588 使用 VOP2 合成图层并产生显示时序。它是 `DRM_ROCKCHIP` 下的布尔功能开关，代码最终编入 `rockchipdrm.ko`，不是独立的内建驱动文件。 |
| `CONFIG_ROCKCHIP_DW_HDMI_QP` | `y` | `y` | 启用 Rockchip 对 Synopsys DesignWare HDMI QP 的适配；RK3588 HDMI 使用 QP 版本，不是旧 RK3288/RK3399 的普通 DW-HDMI 路径。其代码同样进入 `rockchipdrm.ko`，并选择通用 `DRM_DW_HDMI_QP` bridge 支持。 |
| `CONFIG_PHY_ROCKCHIP_SAMSUNG_HDPTX` | `m` | `m` | HDMI/eDP Combo PHY，负责高速物理信号、PLL 和链路输出；生成 `phy-rockchip-samsung-hdptx.ko`。 |
| `CONFIG_DRM_FBDEV_EMULATION` | `y`（由 Kconfig 默认关系得到） | `y` | 在现代 DRM/KMS 驱动之上提供兼容 fbdev 的接口和 framebuffer console 支持，让传统 `/dev/fb*` 用户及 `tty1` 控制台能使用显示输出。 |

这五项在 v6.15 ARM64 基线中已经是目标状态，所以当前脚本主要是在**明确锁定 RK3588
HDMI 能力**，而不是相对该版本打开原本完全关闭的 HDMI 驱动。这样切换内核版本时，
即使通用 ARM64 defconfig 调整，也仍会请求这些选项。

`DRM_ROCKCHIP=m` 与其内部的 `ROCKCHIP_VOP2=y`、`ROCKCHIP_DW_HDMI_QP=y`
并不矛盾：

```text
DRM_ROCKCHIP=m
  → 整个 Rockchip DRM 主体生成 rockchipdrm.ko

ROCKCHIP_VOP2=y
ROCKCHIP_DW_HDMI_QP=y
  → 决定哪些功能对象被链接进 rockchipdrm.ko
```

因此 `modules_install` 和后续把 `modules.tar.gz` 解压进 RootFS 是显示正常工作的必要
步骤。只更新 `/boot/Image` 而没有同步 `/lib/modules/$KREL`，可能导致 HDMI、PHY
或其他模块缺失，或者模块版本与内核不匹配。

#### 12.5.4 最终配置及依赖检查

可以用下面的命令检查 `olddefconfig` 之后真正参与编译的状态：

```bash
grep -E '^CONFIG_(EXT4_FS|SQUASHFS|SQUASHFS_XZ|SQUASHFS_ZSTD|OVERLAY_FS|BLK_DEV_LOOP|CONFIGFS_FS|DRM_ROCKCHIP|ROCKCHIP_VOP2|ROCKCHIP_DW_HDMI_QP|PHY_ROCKCHIP_SAMSUNG_HDPTX|DRM_FBDEV_EMULATION)=' \
  "$BUILD/linux/.config"
```

当前期望输出是：

```text
CONFIG_BLK_DEV_LOOP=y
CONFIG_DRM_FBDEV_EMULATION=y
CONFIG_DRM_ROCKCHIP=m
CONFIG_ROCKCHIP_VOP2=y
CONFIG_ROCKCHIP_DW_HDMI_QP=y
CONFIG_PHY_ROCKCHIP_SAMSUNG_HDPTX=m
CONFIG_EXT4_FS=y
CONFIG_OVERLAY_FS=y
CONFIG_CONFIGFS_FS=y
CONFIG_SQUASHFS=y
CONFIG_SQUASHFS_XZ=y
CONFIG_SQUASHFS_ZSTD=y
```

还可以确认两个关键显示模块确实进入模块安装暂存目录：

```bash
find "$BUILD/modules-staging/lib/modules/$KREL" -type f \
  \( -name 'rockchipdrm.ko' \
     -o -name 'phy-rockchip-samsung-hdptx.ko' \
     -o -name 'dw-hdmi-qp.ko' \) -print
```

需要留意：`scripts/config` 只表达“请求这个状态”。如果依赖不满足，例如关闭了
`DRM`、`ROCKCHIP_IOMMU`、`OF` 或 `COMMON_CLK`，`olddefconfig` 可能改变或隐藏相应
选项。因此应以最后生成的 `.config` 和实际 `.ko` 文件为准，而不是只看 fragment 命令。

### 12.6 rootfs：用 debootstrap 装配 Ubuntu 24.04

所在目录：**容器 `/work`**，必须是 root 且容器带 `--privileged`。开头会删除卷中已有的 `/state/rootfs`，先确认没有要保留的手工修改。

```bash
cd /work
test "$(id -u)" -eq 0
test -f "$OUT/kernel/modules.tar.gz"
test -f "$OUT/kernel/Image"
KREL="$(cat "$OUT/kernel/kernel-release.txt")"

for m in dev/pts dev sys proc; do
  mountpoint -q "$ROOTFS/$m" && umount -lf "$ROOTFS/$m" || true
done
rm -rf "$ROOTFS"
mkdir -p "$ROOTFS"

INCLUDE=systemd-sysv,systemd-resolved,dbus,udev,kmod,iproute2,openssh-server,sudo,ca-certificates,curl,e2fsprogs,cloud-guest-utils,procps,nano,python3,libubootenv-tool,rauc,rauc-service
debootstrap --arch=arm64 --variant=minbase \
  --keyring=/usr/share/keyrings/ubuntu-archive-keyring.gpg \
  --components=main,universe \
  --include="$INCLUDE" \
  "$SUITE" "$ROOTFS" "$MIRROR"
```

上面下载/校验 Ubuntu arm64 `.deb`，并在 `/state/rootfs` 中完成基础系统安装。接着写 apt 源、内核文件和 uv：

```bash
cat > "$ROOTFS/etc/apt/sources.list" <<EOF
deb $MIRROR $SUITE main restricted universe multiverse
deb $MIRROR $SUITE-updates main restricted universe multiverse
deb $MIRROR $SUITE-security main restricted universe multiverse
EOF

tar -C "$ROOTFS" -xzf "$OUT/kernel/modules.tar.gz"
mkdir -p "$ROOTFS/boot" "$ROOTFS/usr/local/bin"
cp "$OUT/kernel/Image" "$ROOTFS/boot/Image"
cp "$OUT/kernel/$DTB_NAME" "$ROOTFS/boot/$DTB_NAME"

curl -fsSL \
  https://github.com/astral-sh/uv/releases/latest/download/uv-aarch64-unknown-linux-gnu.tar.gz \
  | tar -xz -C "$ROOTFS/usr/local/bin" --strip-components=1
test -x "$ROOTFS/usr/local/bin/uv"
```

生成开发用 RAUC 证书，并写目标机的槽位与 U-Boot env 后端配置：

```bash
mkdir -p /work/build/certs "$ROOTFS/etc/rauc"
if [ ! -f /work/build/certs/ca.cert.pem ] || [ ! -f /work/build/certs/ca.key.pem ]; then
  openssl req -x509 -newkey rsa:4096 -nodes \
    -keyout /work/build/certs/ca.key.pem \
    -out /work/build/certs/ca.cert.pem \
    -subj '/O=OrangePi5/CN=OrangePi5 RAUC Dev' -days 3650
  chmod 600 /work/build/certs/ca.key.pem
fi
cp /work/build/certs/ca.cert.pem "$ROOTFS/etc/rauc/keyring.pem"

cat > "$ROOTFS/etc/rauc/system.conf" <<EOF
[system]
compatible=$RAUC_COMPAT
bootloader=uboot
data-directory=/data/rauc

[keyring]
path=/etc/rauc/keyring.pem

[slot.rootfs.0]
device=/dev/disk/by-partlabel/rootfs_a
type=ext4
bootname=A

[slot.rootfs.1]
device=/dev/disk/by-partlabel/rootfs_b
type=ext4
bootname=B
EOF

cat > "$ROOTFS/etc/fw_env.config" <<'EOF'
# Device        Offset          Env size
/dev/mmcblk0    0xE00000       0x8000
EOF
```

然后写主机名、挂载表、首次扩容脚本和 systemd unit：

```bash
printf 'orangepi5\n' > "$ROOTFS/etc/hostname"
cat > "$ROOTFS/etc/hosts" <<'EOF'
127.0.0.1   localhost
127.0.1.1   orangepi5
::1         localhost ip6-localhost ip6-loopback
EOF
: > "$ROOTFS/etc/machine-id"

cat > "$ROOTFS/etc/fstab" <<'EOF'
# <file system>                    <dir>   <type>  <options>                              <dump> <pass>
/dev/disk/by-partlabel/data        /data   ext4    defaults,nofail,x-systemd.makefs       0      2
EOF
mkdir -p "$ROOTFS/data" "$ROOTFS/usr/local/sbin" "$ROOTFS/etc/systemd/system"

cat > "$ROOTFS/usr/local/sbin/grow-data" <<'EOF'
#!/bin/sh
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
udevadm settle --timeout=10 2>/dev/null || true
DATA=/dev/disk/by-partlabel/data
[ -e "$DATA" ] || exit 0
DEV=$(readlink -f "$DATA")
case "$DEV" in
  *[0-9]p[0-9]*) DISK="${DEV%p*}"; PART="${DEV##*p}" ;;
  *) PART=$(printf '%s' "$DEV" | sed 's/.*[^0-9]\([0-9]\{1,\}\)$/\1/'); DISK="${DEV%"$PART"}" ;;
esac
[ -b "$DISK" ] && [ -n "$PART" ] || exit 0
if command -v growpart >/dev/null 2>&1; then
  growpart "$DISK" "$PART" 2>/dev/null || true
  udevadm settle --timeout=10 2>/dev/null || true
fi
blkid "$DATA" >/dev/null 2>&1 && resize2fs "$DATA" 2>/dev/null || true
exit 0
EOF
chmod 755 "$ROOTFS/usr/local/sbin/grow-data"

cat > "$ROOTFS/etc/systemd/system/grow-data.service" <<'EOF'
[Unit]
Description=Grow the data partition + filesystem to fill the disk
DefaultDependencies=no
Conflicts=shutdown.target
After=systemd-udevd.service
Before=local-fs-pre.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/sbin/grow-data

[Install]
WantedBy=local-fs-pre.target
EOF

cat > "$ROOTFS/etc/systemd/system/rauc-mark-good.service" <<'EOF'
[Unit]
Description=Mark current A/B boot slot good (reset U-Boot BOOT_x_LEFT)
After=rauc.service
Wants=rauc.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/bin/rauc status mark-good

[Install]
WantedBy=multi-user.target
EOF

mkdir -p "$ROOTFS/etc/systemd/network"
cat > "$ROOTFS/etc/systemd/network/10-wired.network" <<'EOF'
[Match]
Name=en* eth*

[Network]
DHCP=yes
EOF
ln -sf /run/systemd/resolve/stub-resolv.conf "$ROOTFS/etc/resolv.conf"
```

最后挂载伪文件系统，在 chroot 内创建用户、启用服务并生成模块依赖。无论中途是否报错，结束前都要执行最后四条 `umount`：

```bash
mount -t proc proc "$ROOTFS/proc"
mount -t sysfs sys "$ROOTFS/sys"
mount --bind /dev "$ROOTFS/dev"
mount --bind /dev/pts "$ROOTFS/dev/pts"

chroot "$ROOTFS" useradd -m -s /bin/bash -G sudo,dialout "$ROOTFS_USER"
printf '%s:%s\n' "$ROOTFS_USER" "$ROOTFS_PASSWORD" | chroot "$ROOTFS" chpasswd
printf 'root:%s\n' "$ROOT_PASSWORD" | chroot "$ROOTFS" chpasswd
chroot "$ROOTFS" systemctl enable ssh
chroot "$ROOTFS" systemctl enable systemd-networkd systemd-resolved
chroot "$ROOTFS" systemctl enable serial-getty@ttyS2.service
chroot "$ROOTFS" systemctl enable rauc.service
chroot "$ROOTFS" systemctl enable grow-data.service
chroot "$ROOTFS" systemctl enable rauc-mark-good.service
chroot "$ROOTFS" depmod -a "$KREL"
chroot "$ROOTFS" apt-get clean
rm -rf "$ROOTFS/var/lib/apt/lists/"* "$ROOTFS/var/cache/apt/archives/"*.deb "$ROOTFS/tmp/"*

umount -lf "$ROOTFS/dev/pts"
umount -lf "$ROOTFS/dev"
umount -lf "$ROOTFS/sys"
umount -lf "$ROOTFS/proc"

du -sh "$ROOTFS"
```

#### 12.6.1 APT 软件源是怎么写入的

debootstrap 和目标机后续使用的 APT 源是两个相关但不同的阶段。

第一阶段由构建容器执行 debootstrap：

```bash
debootstrap --arch=arm64 --variant=minbase \
  --keyring=/usr/share/keyrings/ubuntu-archive-keyring.gpg \
  --components=main,universe \
  --include="$INCLUDE" \
  "$SUITE" "$ROOTFS" "$MIRROR"
```

当前变量展开为：

```text
SUITE=noble
MIRROR=http://mirrors.ustc.edu.cn/ubuntu-ports
ARCH=arm64
```

它从 Ubuntu ports 镜像下载 ARM64 包，并用构建容器中的 Ubuntu archive keyring
校验仓库 Release 签名。`--variant=minbase` 只安装最小基础系统，再由 `--include`
加入 systemd、SSH、网络、RAUC 等目标机必需包。此处只开放 `main,universe`，
因为初始清单中的 `rauc`、`rauc-service`、`libubootenv-tool` 等包需要 `universe`。

第二阶段直接生成目标 RootFS 内的传统 `/etc/apt/sources.list`：

```bash
cat > "$ROOTFS/etc/apt/sources.list" <<EOF
deb $MIRROR $SUITE main restricted universe multiverse
deb $MIRROR $SUITE-updates main restricted universe multiverse
deb $MIRROR $SUITE-security main restricted universe multiverse
EOF
```

这里使用的是未加单引号的 `<<EOF`，所以 shell 会在构建时展开 `$MIRROR` 和
`$SUITE`。目标文件的实际内容是：

```text
deb http://mirrors.ustc.edu.cn/ubuntu-ports noble main restricted universe multiverse
deb http://mirrors.ustc.edu.cn/ubuntu-ports noble-updates main restricted universe multiverse
deb http://mirrors.ustc.edu.cn/ubuntu-ports noble-security main restricted universe multiverse
```

三个 pocket 的作用如下：

| pocket | 作用 |
|---|---|
| `noble` | Ubuntu 24.04 发布时的基础软件包 |
| `noble-updates` | 发布后的稳定更新和重要错误修复 |
| `noble-security` | 安全更新 |

目标机的软件源开放 `main restricted universe multiverse` 全部组件，比 debootstrap
初装阶段的 `main,universe` 更宽，方便设备启动后安装驱动、固件或调试工具。
ARM64 包必须使用同步 `ubuntu-ports` 的镜像，不能直接换成只承载 x86 Ubuntu 包的
普通 `archive.ubuntu.com/ubuntu` 路径。

RootFS 中的：

```bash
ln -sf /run/systemd/resolve/stub-resolv.conf "$ROOTFS/etc/resolv.conf"
```

不是 APT 仓库配置，而是让目标机启动后由 `systemd-resolved` 提供 DNS。构建 chroot
若要联网，必须临时放入构建容器可用的 `resolv.conf`；12.7 安装 Python 包时就是这样
处理，完成后再恢复上述 symlink。

#### 12.6.2 `/etc/fstab` 挂载表是怎么设计的

本项目只在 RootFS 的 `/etc/fstab` 中写共享 `data` 分区：

```text
# <file system>                    <dir>   <type>  <options>                              <dump> <pass>
/dev/disk/by-partlabel/data        /data   ext4    defaults,nofail,x-systemd.makefs       0      2
```

各字段含义如下：

| 字段 | 值 | 含义 |
|---|---|---|
| 文件系统 | `/dev/disk/by-partlabel/data` | 按 GPT 分区标签定位 data，不依赖它最终枚举成 `/dev/mmcblk0p3` 还是其他设备名 |
| 挂载点 | `/data` | A/B 槽共享的持久数据目录；RAUC 的 `data-directory` 也设为 `/data/rauc` |
| 类型 | `ext4` | data 分区使用 ext4 |
| `defaults` | 默认挂载选项 | 大致包含 `rw,suid,dev,exec,auto,nouser,async` |
| `nofail` | 失败不阻断启动 | data 缺失或格式化失败时，系统仍可进入正常启动流程 |
| `x-systemd.makefs` | 首次自动建文件系统 | systemd 发现分区没有文件系统签名时，先运行 `systemd-makefs` 创建 ext4，再挂载 |
| dump | `0` | 不使用传统 `dump` 备份 |
| fsck pass | `2` | 根文件系统之后检查该 ext4 文件系统 |

`rootfs_a`/`rootfs_b` 没有写进 fstab，因为当前启动槽已经由 U-Boot 写入内核命令行：

```text
root=/dev/mmcblk${mmcdev}p${slot_part} rootfstype=ext4 rootwait rw
```

内核在启动 systemd 之前就按 `root=` 挂载当前根文件系统。把两个 A/B 根槽再写进
fstab 既没有必要，也可能误把未启动的另一个槽挂载到错误位置。

`data` 使用分区标签而根文件系统仍使用 `/dev/mmcblk...` 是当前实现的一个不对称点。
如果实机的 SD/eMMC 编号不是预期值，data 仍可能被标签找到，但内核的 `root=` 可能
失败；Orange Pi 5 Pro 尤其需要核对 U-Boot 和 Linux 的设备枚举。

#### 12.6.3 首次启动如何扩容 `data`

发布的 raw 镜像只有 4608 MiB。GPT 中 `data` 已经是最后一个分区，并占据镜像末尾
的剩余空间；把镜像烧到更大的 SD 卡后，卡尾还有尚未分配的容量。首次启动服务负责
让 `data` 使用这些空间：

```text
烧录 4608 MiB 镜像到更大的 SD 卡
  → udev 建立 /dev/disk/by-partlabel/data
  → grow-data.service 在本地文件系统挂载前运行
  → growpart 扩大 GPT 中最后一个 data 分区
  → 若已有 ext4，resize2fs 扩大文件系统
  → 若分区仍为空，x-systemd.makefs 在扩大后的分区上首次创建 ext4
  → systemd 把它挂载到 /data
```

脚本首先等待 udev 完成设备节点和 by-partlabel symlink 的建立：

```bash
udevadm settle --timeout=10 2>/dev/null || true
DATA=/dev/disk/by-partlabel/data
[ -e "$DATA" ] || exit 0
DEV=$(readlink -f "$DATA")
```

例如 Orange Pi 5 上通常得到：

```text
/dev/disk/by-partlabel/data → /dev/mmcblk0p3
```

接着从分区设备名拆出整盘设备和分区号。脚本同时兼容两种命名：

| 分区设备 | 整盘 | 分区号 | 匹配分支 |
|---|---|---:|---|
| `/dev/mmcblk0p3`、`/dev/nvme0n1p3` | `/dev/mmcblk0`、`/dev/nvme0n1` | `3` | 名称中带 `p` 的分支 |
| `/dev/sda3` | `/dev/sda` | `3` | 从末尾提取数字的分支 |

然后执行两个不同层次的扩容动作：

```bash
growpart "$DISK" "$PART"
resize2fs "$DATA"
```

二者不能互相替代：

| 命令 | 修改对象 | 作用 |
|---|---|---|
| `growpart` | GPT 分区表 | 把最后一个 data 分区的结束扇区扩展到磁盘可用末尾 |
| `resize2fs` | ext4 元数据 | 让已有 ext4 文件系统使用分区新增的块 |

首次启动时，image 阶段只创建了 `data` 的 GPT 分区，通常还没有文件系统签名。因此：

```bash
blkid "$DATA" >/dev/null 2>&1 && resize2fs "$DATA"
```

会跳过 `resize2fs`，随后由 fstab 的 `x-systemd.makefs` 直接在**已经扩大的完整分区**
上创建 ext4。以后如果分区中已经存在 ext4，再次运行脚本时会执行 `resize2fs`。
因此该脚本是幂等设计：分区已经最大、文件系统已经最大时，重复执行不会继续改变容量。

对应 systemd unit 的关键顺序是：

```ini
DefaultDependencies=no
After=systemd-udevd.service
Before=local-fs-pre.target
WantedBy=local-fs-pre.target
```

它保证扩分区发生在本地文件系统准备和 `/data` 挂载之前。`Type=oneshot` 表示运行一次，
`RemainAfterExit=yes` 让成功执行后保持 active 状态。

脚本对 `udevadm`、`growpart` 和 `resize2fs` 使用了 `|| true`，最后也固定 `exit 0`。
优点是扩容失败不会阻断设备启动；代价是 systemd 可能显示服务成功，但 data 实际没有
扩到预期大小。实机首次启动后应检查：

```bash
systemctl status grow-data.service
lsblk -o NAME,SIZE,FSTYPE,LABEL,MOUNTPOINTS
findmnt /data
df -h /data
```

#### 12.6.4 为什么挂载伪文件系统，以及为什么最后必须卸载

`chroot "$ROOTFS" ...` 只把进程看到的 `/` 切换到 RootFS 目录，不会自动创建
`/proc`、`/sys`、`/dev`。目标 RootFS 此时只是磁盘上的目录树，还没有运行自己的
内核；所以构建过程把**构建容器当前内核提供的接口**临时映射进去：

```bash
mount -t proc proc "$ROOTFS/proc"
mount -t sysfs sys "$ROOTFS/sys"
mount --bind /dev "$ROOTFS/dev"
mount --bind /dev/pts "$ROOTFS/dev/pts"
```

| 挂载 | 类型 | chroot 中提供的能力 |
|---|---|---|
| `/proc` | 新挂载的 procfs | 进程、内核参数、mount 信息等；许多安装脚本和系统工具默认它存在 |
| `/sys` | 新挂载的 sysfs | 设备、驱动、总线和内核对象视图；udev/systemd 相关工具可能查询它 |
| `/dev` | bind mount | 复用构建容器的 `/dev/null`、`/dev/urandom`、终端和其他设备节点 |
| `/dev/pts` | `/dev` 下的嵌套 bind mount | 提供伪终端设备；它必须在 `/dev` 之后挂载 |

这些挂载不会成为最终镜像内容；它们只是构建期间 chroot 的临时运行环境。chroot 内的
`chpasswd`、包维护脚本、`systemctl enable`、`depmod` 等命令因此能在更接近正常
Linux 系统的环境中运行。这里的 `systemctl enable` 主要创建 unit symlink，并不会在
构建容器中真正启动目标服务。

最后四条卸载命令按照与挂载相反的顺序执行：

```bash
umount -lf "$ROOTFS/dev/pts"
umount -lf "$ROOTFS/dev"
umount -lf "$ROOTFS/sys"
umount -lf "$ROOTFS/proc"
```

必须先卸载 `/dev/pts`，因为它是 `/dev` 下面的嵌套挂载；如果先卸载 `/dev`，父挂载
会因为仍有子挂载而 busy，或者留下难以察觉的挂载点。`/sys` 和 `/proc` 没有相互嵌套，
但继续采用完整的反向顺序便于可靠清理。

如果不卸载，可能产生以下问题：

1. `/state/rootfs` 仍引用构建容器的 procfs、sysfs 和 `/dev`，导致 Docker volume
   或后续构建无法干净释放；
2. 下次 `rm -rf "$ROOTFS"`、重新 debootstrap 或 image 打包时遇到
   `Device or resource busy`；
3. 打包工具可能遍历 `/proc`、`/sys` 或真实设备节点，造成异常、内容污染甚至安全风险；
4. 在同一个长时间运行的构建容器中流程中断后留下 stale mount，下一次构建继续复用
   错误的挂载状态。

`umount -l` 是 lazy detach：先从当前挂载树分离，待不再被引用后完成清理；`-f` 请求
强制卸载。项目同时在 rootfs 开始前清理可能残留的挂载，并在 Python 实现的
`try/finally` 中执行结束清理，所以即使 chroot 中间失败也会尝试卸载。手工执行本节
命令时也应保证错误路径进入清理逻辑，而不能只在所有命令成功后才运行 `umount`。

卸载后可以验证 RootFS 下不再有活动挂载：

```bash
findmnt -R "$ROOTFS"
mountpoint -q "$ROOTFS/proc" && echo "ERROR: proc still mounted"
mountpoint -q "$ROOTFS/sys" && echo "ERROR: sys still mounted"
mountpoint -q "$ROOTFS/dev" && echo "ERROR: dev still mounted"
```

### 12.7 app：把当前两个应用装入 RootFS

所在目录：**容器 `/work`**。`hello` 只有 shell 文件；`otaweb` 还要在 chroot 中用 uv 创建 venv 并从 PyPI 安装 `flask`/`waitress`。

```bash
cd /work
test -d "$ROOTFS"

install -Dm755 app/apps/hello/bin/hello \
  "$ROOTFS/usr/local/bin/hello"
install -Dm644 app/apps/hello/hello.service \
  "$ROOTFS/etc/systemd/system/hello.service"
mkdir -p "$ROOTFS/etc/systemd/system/multi-user.target.wants"
ln -sf /etc/systemd/system/hello.service \
  "$ROOTFS/etc/systemd/system/multi-user.target.wants/hello.service"

cp -a app/apps/otaweb/overlay/. "$ROOTFS/"
install -Dm644 app/apps/otaweb/otaweb.service \
  "$ROOTFS/etc/systemd/system/otaweb.service"
ln -sf /etc/systemd/system/otaweb.service \
  "$ROOTFS/etc/systemd/system/multi-user.target.wants/otaweb.service"
install -Dm644 app/apps/otaweb/requirements.txt \
  "$ROOTFS/opt/otaweb/requirements.txt"

mount -t proc proc "$ROOTFS/proc"
mount --bind /dev "$ROOTFS/dev"
rm -f "$ROOTFS/etc/resolv.conf"
cp /etc/resolv.conf "$ROOTFS/etc/resolv.conf"
chroot "$ROOTFS" /bin/sh -e -c '
  export PATH=/usr/local/bin:/usr/bin:/bin HOME=/root
  uv venv /opt/otaweb/venv --python /usr/bin/python3
  uv pip install --python /opt/otaweb/venv/bin/python -r /opt/otaweb/requirements.txt
  rm -rf /root/.cache/uv
'
rm -f "$ROOTFS/etc/resolv.conf"
ln -s /run/systemd/resolve/stub-resolv.conf "$ROOTFS/etc/resolv.conf"
umount -lf "$ROOTFS/dev"
umount -lf "$ROOTFS/proc"
```

如果新增 app，就按相同约定处理其 `bin/*`、`*.service`、`overlay/` 和 `requirements.txt`。一定要在做 image 和 RAUC bundle 前完成，否则新应用不会进入对应产物。

### 12.8 image：生成 GPT A/B raw 镜像、bmap 和 xz

所在目录：**容器 `/work`**。这一步不挂 loop 设备；`mke2fs -d` 直接把 RootFS 目录写入 ext4 文件。

```bash
cd /work
export IMAGE_WORK=/state/image
export IMAGE_NAME=orangepi5-ab.img
export IMG="$IMAGE_WORK/$IMAGE_NAME"
export ROOTFS_A="$IMAGE_WORK/rootfs_a.ext4"

test -f "$OUT/idbloader.img"
test -f "$OUT/u-boot.itb"
test -f /work/uboot/env/uboot-env.txt
test -d "$ROOTFS"

mkdir -p "$IMAGE_WORK" "$OUT"
rm -f "$IMG" "$ROOTFS_A" "$IMAGE_WORK/env.img" "$IMAGE_WORK/env.txt"

truncate -s 2048M "$ROOTFS_A"
mke2fs -F -q -t ext4 -L rootfs_a -d "$ROOTFS" \
  -E lazy_itable_init=0,lazy_journal_init=0 "$ROOTFS_A"

sed -e '/^[[:space:]]*#/d' \
    -e '/^[[:space:]]*$/d' \
    -e "s|^fdtfile=.*|fdtfile=$DTB_NAME|" \
    /work/uboot/env/uboot-env.txt > "$IMAGE_WORK/env.txt"
"$BUILD/u-boot/tools/mkenvimage" -s 32768 \
  -o "$IMAGE_WORK/env.img" "$IMAGE_WORK/env.txt"

truncate -s 4608M "$IMG"
sgdisk -Z "$IMG"
sgdisk -n 1:16MiB:+2048MiB -c 1:rootfs_a -t 1:8300 "$IMG"
sgdisk -n 2:0:+2048MiB -c 2:rootfs_b -t 2:8300 "$IMG"
sgdisk -n 3:0:0 -c 3:data -t 3:8300 "$IMG"
sgdisk -p "$IMG"

P1_START="$(sgdisk -i 1 "$IMG" | awk '/First sector/ {print $3}')"
test -n "$P1_START"

dd if="$OUT/idbloader.img" of="$IMG" bs=512 seek=64 \
  conv=notrunc,sparse status=none
dd if="$OUT/u-boot.itb" of="$IMG" bs=512 seek=16384 \
  conv=notrunc,sparse status=none
dd if="$IMAGE_WORK/env.img" of="$IMG" bs=512 seek=28672 \
  conv=notrunc,sparse status=none
dd if="$ROOTFS_A" of="$IMG" bs=512 seek="$P1_START" \
  conv=notrunc,sparse status=none

rm -f "$OUT/$IMAGE_NAME.bmap" "$OUT/$IMAGE_NAME.xz"
if command -v bmaptool >/dev/null 2>&1; then
  bmaptool create -o "$OUT/$IMAGE_NAME.bmap" "$IMG"
fi
xz -T0 -2 -c "$IMG" > "$OUT/$IMAGE_NAME.xz"

ls -lh "$OUT/$IMAGE_NAME.xz"
test ! -f "$OUT/$IMAGE_NAME.bmap" || ls -lh "$OUT/$IMAGE_NAME.bmap"
```

这里处理的裸区是 `idbloader.img@s64`、`u-boot.itb@s16384`、env@`0xE00000`（`28672 × 512`）；GPT 分区 1 写入 `rootfs_a.ext4`，分区 2 保持空白供 RAUC 首次升级，分区 3 首启格式化并扩容。

### 12.9 RAUC：打包并签名 OTA bundle

所在目录：**容器 `/work`**。

```bash
cd /work
export BUNDLE_DIR=/state/bundle
export BUNDLE_VERSION="${BUNDLE_VERSION:-$(date +%Y.%m.%d)-1}"
export BUNDLE_OUT=/work/output/orangepi5-update.raucb

test -d "$ROOTFS"
test -f /work/build/certs/ca.cert.pem
test -f /work/build/certs/ca.key.pem

rm -rf "$BUNDLE_DIR"
mkdir -p "$BUNDLE_DIR"
tar --numeric-owner --xattrs --acls -C "$ROOTFS" \
  -cf "$BUNDLE_DIR/rootfs.tar" .

cat > "$BUNDLE_DIR/manifest.raucm" <<EOF
[update]
compatible=$RAUC_COMPAT
version=$BUNDLE_VERSION

[bundle]
format=plain

[image.rootfs]
filename=rootfs.tar
EOF

rm -f "$BUNDLE_OUT"
rauc bundle \
  --cert=/work/build/certs/ca.cert.pem \
  --key=/work/build/certs/ca.key.pem \
  "$BUNDLE_DIR" "$BUNDLE_OUT"
rauc info --keyring=/work/build/certs/ca.cert.pem "$BUNDLE_OUT"
ls -lh "$BUNDLE_OUT"
```

至此与 `all` 对应的七部分都已手工完成。退出容器后，主机仓库的 `output/` 中应有首刷镜像、可选 bmap、RAUC 包、U-Boot 和内核产物；卷 `opi5-state` 中保留可继续修改的 RootFS、raw 镜像和 bundle 暂存目录。

---

*更新于 2026-07-16；流程以当前 `config.toml` 和 `build/parts/*.py` 为准。*

## 13. `make.py` 与 Python 构建脚本逐行精读

> 本章是前面“流程视角”的代码级补充。行号对应 2026-07-21 当前工作树中的
> `make.py`、`build/lib.py`、`build/orchestrator.py` 和 `build/parts/*.py`。
> 为了兼顾“每行解释”和可读性，下表按**逻辑行**解释：一个跨多行的 Python
> 表达式、一个多行字符串或一组纯导入会合并成一项；空行只负责分段，不单列。
> 因此源码中的每个有效行都被下面某个行号或行号范围覆盖。

### 13.1 先建立正确心智模型：哪些是“编译”，哪些是“装配”

```text
主机 make.py
  └─ docker run ... uv run make.py <parts>
       └─ 容器 make.py
            └─ orchestrator.run_part()
                 ├─ bootloader.py ── 编译 TF-A；选取 DDR blob
                 ├─ uboot.py      ── 编译 U-Boot/SPL
                 ├─ kernel.py     ── 编译 Linux Image/DTB/modules
                 ├─ rootfs.py     ── debootstrap 装配 Ubuntu RootFS
                 ├─ app.py        ── 安装应用、创建 Python venv
                 ├─ image.py      ── 生成 ext4、GPT、raw image、bmap、xz
                 └─ rauc.py       ── 归档 RootFS 并签名 OTA bundle
```

严格来说：

| part | 工作性质 | 核心输入 | 核心输出 |
|---|---|---|---|
| `bootloader` | 选 blob + 编译 | rkbin、TF-A 源码 | `.cache/firmware/ddr.bin`、`bl31.elf` |
| `uboot` | 编译 | U-Boot 源码、DDR TPL、BL31 | `output/idbloader.img`、`u-boot.itb` |
| `kernel` | 编译 | Linux 源码、defconfig、DTB 选择 | `Image`、DTB、模块包 |
| `rootfs` | 系统装配 | Ubuntu 仓库、内核产物 | `/state/rootfs/` |
| `app` | 应用安装 | `app/apps/*`、PyPI 包 | 写入 `/state/rootfs/` |
| `image` | 磁盘镜像装配 | U-Boot、RootFS、env 文本 | `.img.xz`、`.bmap` |
| `rauc` | OTA 打包和签名 | RootFS、证书和私钥 | `.raucb` |

另一个重要区别是存储位置：`.cache/` 和 `output/` 位于主机绑定挂载的 `/work`，退出容器后仍存在；`/state/rootfs`、`/state/image`、`/state/bundle` 位于 Docker named volume `opi5-state`，容器被 `--rm` 删除后仍存在；`/opt/opi5-venv` 位于一次性容器层，退出后消失。

---

## 14. `make.py` 逐行解释

### 14.1 文件头、导入和项目根目录（1–30）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 1 | `#!/usr/bin/env python3` | Unix shebang。直接执行 `./make.py` 时从当前 `PATH` 找 `python3`；项目推荐 `uv run make.py`，由 uv 准备 Python 执行环境。|
| 2–15 | 模块 docstring | 声明脚本定位、完整流水线、板型参数、辅助命令，以及“主机负责套 Docker、容器内直接分发 part”的双层执行模型。它只用于文档，不参与控制流。|
| 16 | `from __future__ import annotations` | 延迟求值类型注解，使 `list[str]` 等注解不必在函数定义时立即解析，也降低类型注解带来的运行时耦合。|
| 18 | `import os` | 使用环境变量、`geteuid` 类 OS 能力及 `execvp`。本文件主要用环境变量和 `os.execvp()`。|
| 19 | `import platform` | 通过 `platform.system()` 区分 macOS (`Darwin`) 与 Linux 的刷盘流程。|
| 20 | `import shlex` | 对即将嵌入 shell 字符串的设备名和路径做 shell quoting，降低空格或特殊字符导致的命令解析错误。|
| 21 | `import shutil` | 删除目录树；另有 `which` 单独导入。|
| 22 | `import subprocess` | 查询 Docker 对象、调用刷盘工具、执行清理命令。|
| 23 | `import sys` | 读取/重写 `sys.argv`、修改模块搜索路径、退出程序。|
| 24 | `import tomllib` | 用 Python 3.11+ 标准库读取 `config.toml`；这也是 `pyproject.toml` 要求 Python `>=3.11` 的原因之一。|
| 25 | `from pathlib import Path` | 用面向对象方式拼接和检查路径。|
| 26 | `from shutil import which` | 检查 `docker`、`xz`、`bmaptool` 等命令是否位于 `PATH`。|
| 28 | `HERE = Path(__file__).resolve().parent` | 将入口脚本所在目录解析为绝对路径，即仓库根目录。它不依赖用户从哪个当前目录启动脚本。|
| 29 | `sys.path.insert(0, str(HERE))` | 把仓库根放在模块搜索路径最前面，确保 `from build import ...` 导入当前仓库代码，而不是同名的第三方包。|

### 14.2 提前解析 `--board`（32–51）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 32 | `def _pop_board_arg()` | 定义“抽走板型参数”的预处理函数。|
| 33–35 | 函数 docstring | 强调必须在导入 `build.lib` 之前设置 `OPI5_BOARD`，因为 `build.lib` 在导入阶段就创建全局 `CFG`。|
| 36 | `argv, out, i = ...` | `argv` 是除程序名外的原始参数；`out` 收集非板型参数；`i` 是手工游标。|
| 37 | `while i < len(argv)` | 遍历所有参数，因此 `--board` 可以放在 part 前或后，而不只允许放在固定位置。|
| 38 | `a = argv[i]` | 取当前 token。|
| 39–40 | 处理 `--board NAME` | 如果后面还有一个值，就写入环境变量，游标前进两格并继续。分号把三个简单语句写在同一物理行，语义等同于三行。|
| 41–42 | 处理 `--board=NAME` | 支持等号写法；`split("=", 1)` 只切第一次。|
| 43 | 保留普通参数 | 非板型参数追加到 `out`，游标前进一格。|
| 44 | `sys.argv[1:] = out` | 原地改写参数表，防止后续 `main()` 把 `--board` 误认为 part。|
| 47 | `_pop_board_arg()` | 立即执行预处理。调用位置比 `build.lib` 导入更早，是板型覆盖能生效的关键。|
| 49 | 导入 `build.lib` | 导入时读取 `config.toml`，并结合刚设置的 `OPI5_BOARD` 生成 `lib.CFG`。`# noqa: E402` 告诉代码检查器这里刻意不是“所有导入都放文件顶部”。|
| 50 | 导入编排器 | 获得 part 列表和 `run_part()`。|
| 51 | 导入模拟模块 | 为 `make.py sim ...` 提供 app/userspace Docker 模拟。|

边界行为：单独传 `--board` 而没有值时不会进入 39 行分支，会留下一个普通参数，最后报 `unknown part '--board'`；空的 `--board=` 会设置空字符串，等价于没有覆盖。若要更严格，可显式对缺值和空值报参数错误。

### 14.3 全局常量和帮助文本（53–72）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 53 | `IMAGE = "opi5-build"` | 构建容器镜像名；没有显式 tag，Docker 等价使用 `opi5-build:latest`。|
| 54 | `VOLUME = "opi5-state"` | named volume 名；保存需要真实 Linux 文件系统语义的 RootFS 和镜像中间态。|
| 55 | `IMG_XZ = ...` | 刷盘命令固定查找 `output/orangepi5-ab.img.xz`。注意它没有读取 `CFG.image.name`；如果以后只修改 `config.toml` 的镜像名，`flash` 也要同步修改，否则找不到产物。|
| 56 | `PARTS = orchestrator.PARTS` | 复用编排器定义的有序 part 列表，避免入口另写一份顺序。|
| 58–72 | `USAGE` 多行字符串 | `help/-h/--help` 打印的命令说明。反斜杠紧跟开引号用于避免字符串开头多一个换行。|

### 14.4 环境检测、配置显示和确认（75–99）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 75–76 | `in_container()` | `/.dockerenv` 是 Docker 常见标记；`OPI5_IN_CONTAINER` 是本项目显式标记。任一个存在就认为当前已在构建容器里。这样容器内不会递归再启动 Docker 容器。|
| 79 | `do_env()` | 定义配置显示命令。|
| 80 | 日志标题 | 通过 `lib.log()` 输出绿色标题。|
| 81–82 | 读取 TOML | 再读一次原始 `config.toml` 为字典，用于按段打印；这里没有直接打印 `lib.CFG`。|
| 83–85 | 反映板型覆盖 | 若设置了 `OPI5_BOARD`，把板名、U-Boot defconfig、内核 DTB、RAUC compatible 四个派生字段替换成 `lib.CFG.board` 中的最终值。其他环境覆盖，例如 `CROSS_COMPILE`，目前不会反映在这份打印结果中。|
| 86–89 | 输出各 section/key | 逐段打印 `[section]`，再以 `repr` 形式打印键值，因此字符串会带引号。|
| 92–95 | `confirm()` | 对破坏性清理要求用户准确输入小写 `yes`；否则打印 `aborted.` 并以状态 1 退出。|
| 98–99 | `_rmtree()` | 递归删除目录且忽略错误，供 clean 使用。因为忽略错误，输出的“removed”更像操作意图，不保证所有文件都成功删除。|

### 14.5 `flash`：把压缩镜像写入真实磁盘（102–162）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 102–103 | `do_flash(argv)`、设备参数 | 只取 `flash` 后的第一个参数作为目标块设备，多余参数被忽略。|
| 104–106 | 缺少设备 | 打印 macOS/Linux 示例并退出。|
| 107–109 | 检查镜像 | 必须已有固定路径 `IMG_XZ`；提示中的 `make.py image` 会自动进入容器运行 image part。|
| 110–112 | 检查设备路径 | 通过 `Path(dev).exists()` 做最基础的存在性检查，但不验证它一定是可移动磁盘或块设备，因此后面的人工确认非常重要。|
| 113–115 | 检查 `xz` | 即使后续可能使用 bmaptool，也统一要求主机安装 xz。macOS 提示 `brew install xz`。|
| 117 | 判断 OS | `Darwin` 走 `diskutil` 和 `/dev/rdiskN`；其他系统统一按 Linux 处理。|
| 118–121 | 推导 `.bmap` 并检查 | 从 `.img.xz` 去掉最后三字符 `.xz` 再加 `.bmap`，得到 `.img.bmap`；只有主机有 `bmaptool` 且文件存在才走快速路径。|
| 123 | 破坏性警告 | 明确目标设备会被清空。|
| 124–127 | 展示刷写模式 | bmap 模式仅写映射中的已用块；否则完整解压并 `dd` 整张逻辑镜像。|
| 128–130 | macOS 设备摘要 | shell pipeline 调 `diskutil info` 并筛出节点、介质名、容量，帮助用户再次确认。`|| true` 避免摘要查询失败中断。|
| 131–133 | 二次确认 | 必须输入精确的 `yes`，这是写盘前最后一道应用层保护。|
| 135 | quote 镜像路径 | 为随后拼接的 shell pipeline 准备安全路径文本。|
| 137 | 内部函数 `_bmap_copy()` | 封装快速写盘。|
| 138–140 | 执行 bmaptool | `sudo bmaptool copy --bmap map image.xz device`；以返回码是否为 0 表示成功，不抛异常，从而允许回退到 `dd`。|
| 142–143 | macOS raw device | `/dev/diskN` 替换为 `/dev/rdiskN`。字符设备 raw 路径绕过部分缓存，通常明显快于 buffered disk 节点。|
| 144 | 卸载整盘 | `diskutil unmountDisk` 只卸载文件系统，不是 eject；失败会因 `check=True` 中止。|
| 145–149 | macOS 快速路径或回退 | 先尝试 bmap；失败时用 `xz -dc` 流式解压，再经管道交给 `sudo dd of=/dev/rdiskN bs=4m`。macOS 可按 `Ctrl-T` 查看进度。|
| 150 | `sync` | 要求系统刷出缓存；未设置 `check=True`。|
| 151 | 弹出设备 | 尝试 eject，失败不影响脚本成功结束。|
| 152–154 | Linux 卸载所有分区 | shell `for` 遍历设备名后带额外字符的路径，例如 `/dev/sda1` 或 `/dev/nvme0n1p1`，逐一 `umount`，错误被忽略。|
| 155–160 | Linux 快速路径或回退 | bmap 失败后执行 `xz -dc | sudo dd bs=4M conv=fsync status=progress`；`pipe` 在一个 shell 中运行，`check=True` 检查 shell 最终返回码。|
| 161 | Linux `sync` | 再次请求落盘。|
| 162 | 完成提示 | 表示命令流程结束；它不做烧录后逐块校验。|

常用命令：

```bash
# macOS：先用 diskutil list 找准整盘，不要传分区 /dev/diskNs1
uv run make.py flash /dev/disk4

# Linux：先用 lsblk -o NAME,SIZE,MODEL,TRAN,MOUNTPOINTS 核对
uv run make.py flash /dev/sdX
```

`flash` 是不可逆高风险操作。传错 `/dev/diskN` 或 `/dev/sdX` 会覆盖其他磁盘；脚本的 `exists()` 检查无法替用户判断设备身份。

### 14.6 `shell`：进入构建容器（165–177）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 165 | `do_shell()` | 定义交互式容器入口。|
| 166–168 | 检查 Docker | 找不到 CLI 就退出。|
| 169–170 | 按需构建镜像 | `docker image inspect` 失败时执行 `docker build -t opi5-build <repo>/build/docker`。只判断镜像是否存在，不判断 Dockerfile 是否比镜像更新；Dockerfile 改动后需手工重建或先 clean images。|
| 171–172 | 按需创建 volume | `docker volume create opi5-state`；`capture=True` 隐藏正常输出。|
| 173 | 挂载提示 | 告知 `/work` 是项目、`/state` 是 RootFS volume，`Ctrl-D` 退出。|
| 174–177 | `os.execvp("docker", ...)` | 当前 Python 进程被 Docker CLI 替换，不再返回；运行参数含 `--rm -it --privileged`、两个环境变量、named volume 和项目 bind mount，最后启动 Bash。`--rm` 删除容器，不删除 volume；`--privileged` 对 shell 无条件启用，便于手工 mount/chroot，但权限很高。|

等价展开：

```bash
docker run --rm -it --privileged \
  -e STATE_DIR=/state \
  -e OPI5_IN_CONTAINER=1 \
  -v opi5-state:/state \
  -v /Users/kaijjian/work/orangepi:/work \
  -w /work \
  opi5-build bash
```

### 14.7 `clean`：清理范围和风险（180–216）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 180 | `do_clean(argv)` | 清理命令入口。|
| 181–183 | 项目根保护 | 只有 `HERE/build` 存在才继续，防止入口路径异常时删错目录；它不是强校验，因为任何含 `build/` 的目录都能通过。|
| 184 | 默认目标 | 未给目标时只清 `.cache/` 和 `output/`，即 `artifacts`。|
| 185–187 | `cache` | 删除源码 checkout、编译对象和 firmware 中间产物。不会删除 `/state/rootfs`。|
| 188–190 | `output` | 删除可交付文件，如 U-Boot、kernel、`.img.xz`、`.bmap`、`.raucb`。|
| 191–194 | `artifacts` | 同时删除 `.cache/` 与 `output/`；这是默认行为。|
| 195–199 | `volume` | 确认后强制删除 `opi5-state`，会丢失 RootFS staging、raw image 和 bundle staging。Docker 删除失败被静默忽略，但代码仍打印 removed。|
| 200–204 | `images` | 确认后强制删 builder 和两个模拟镜像；同样忽略 Docker 返回码。|
| 205–213 | `all` | 确认后删除主机 artifacts、volume 和镜像，近似完全重置构建环境；源码、配置、应用和证书目录 `build/certs` 不在 `_rmtree` 清单内，证书通常仍保留。|
| 214–216 | 非法 target | 打印允许值并退出 1。|

清理矩阵：

| 命令 | `.cache` | `output` | `opi5-state` | Docker images | `build/certs` |
|---|---:|---:|---:|---:|---:|
| `clean cache` | 删除 | 保留 | 保留 | 保留 | 保留 |
| `clean output` | 保留 | 删除 | 保留 | 保留 | 保留 |
| `clean artifacts` | 删除 | 删除 | 保留 | 保留 | 保留 |
| `clean volume` | 保留 | 保留 | 删除 | 保留 | 保留 |
| `clean images` | 保留 | 保留 | 保留 | 删除 | 保留 |
| `clean all` | 删除 | 删除 | 删除 | 删除 | **保留** |

### 14.8 Docker 对象探测（219–226）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 219–221 | `_image_exists()` | 静默执行 `docker image inspect opi5-build`，返回码 0 表示本地镜像存在。Docker daemon 不可用时也会被视为“不存在”，随后 build 才显示实际错误。|
| 224–226 | `_volume_exists()` | 同理用 `docker volume inspect opi5-state` 判断 volume。|

### 14.9 主机包装构建（229–249）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 229–230 | `host_run_parts(parts)` | 主机侧把 part 交给容器。docstring 明确容器内再次执行 `uv run make.py <parts>`。|
| 231–232 | Docker 前置检查 | 找不到 Docker 时用 `lib.die()` 退出；错误消息指向项目文档。|
| 233–234 | 确保 builder image | 不存在才 build。它不会自动比较 Dockerfile 哈希或基础镜像更新。|
| 235–236 | 确保 state volume | 不存在才创建；已有 volume 会复用上一次 RootFS。|
| 237–239 | 最小化 privileged | 只有请求 part 中包含 `rootfs` 或 `app` 才添加 `--privileged`。kernel/U-Boot/TF-A/image/rauc 不需要 loop/mount 权限；image 特意使用 `mke2fs -d` 与普通文件操作，避免 loop device。|
| 240–241 | 透传板型 | 主机若有 `OPI5_BOARD`，生成 `-e OPI5_BOARD=name`，保证容器内二次加载配置时仍选择同一板型。|
| 242–248 | 组装 Docker argv | 使用列表而非 shell 字符串，无需额外 quote。传入 `/state`、容器标记、uv venv 路径、volume、仓库 bind mount、工作目录和所有 part。构建模式不分配 TTY，适合日志和自动化。|
| 249 | `os.execvp()` | 用 Docker 替换主机 Python 进程；Docker/容器的退出码成为本次 `uv run make.py ...` 的退出码。|

生成的命令大致如下：

```bash
docker run --rm [--privileged] \
  -e STATE_DIR=/state \
  -e OPI5_IN_CONTAINER=1 \
  [-e OPI5_BOARD=orangepi-5-pro] \
  -e UV_PROJECT_ENVIRONMENT=/opt/opi5-venv \
  -v opi5-state:/state \
  -v /Users/kaijjian/work/orangepi:/work \
  -w /work \
  opi5-build uv run make.py <parts...>
```

### 14.10 主分发逻辑（252–295）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 252 | `main(argv)` | 接受不含程序名的参数，返回进程状态码。|
| 253–254 | 默认 `all` | 无参数时等价于 `uv run make.py all`。|
| 255 | `cmd = argv[0]` | 第一个参数决定顶层子命令；剩余参数交给对应处理器。|
| 257–259 | help | 三种帮助别名，打印 USAGE 后成功返回。|
| 260–262 | env | 显示配置，不启动 Docker。|
| 263–265 | flash | 在当前系统直接执行刷盘流程，不进构建容器。|
| 266–268 | sim | 委托 `build.sim.sim()`，属于 host-side Docker userspace 模拟。|
| 269–271 | shell | 进入 privileged 交互容器；`do_shell()` 使用 exec，正常情况下不会回到这里。|
| 272–274 | clean | 执行清理并返回。|
| 276 | 注释 | 从这里开始才是七个 build part 的处理。|
| 277–278 | 展开 `all` | 复制 `PARTS`，顺序固定为 bootloader → uboot → kernel → rootfs → app → image → rauc。使用 `list()` 防止意外修改全局列表。|
| 279–280 | 显式 part 列表 | 用户给什么顺序就按什么顺序，不会自动拓扑排序。例如 `kernel uboot` 会先 kernel 后 U-Boot。|
| 281–283 | 校验 part 名 | 逐个检查，任一个未知就退出，避免动态导入任意模块。|
| 285–288 | 容器内执行 | 对 parts 逐个调用 `orchestrator.run_part()`；某一步失败会抛 `SystemExit`，后续 part 不再运行，等价于 shell 的 fail-fast。|
| 290 | 主机执行 | 主机上调用 `host_run_parts()`，进程被 Docker 替换。|
| 291 | 理论返回 | 注释说明正常不会走到；保留 `return 0` 使函数类型和静态阅读完整。|
| 294–295 | Python 入口惯例 | 只有作为脚本运行才调用 `main`；将返回值交给 `SystemExit`，从而正确设置 shell `$?`。被其他模块 import 时不会自动构建。|

---

## 15. `build/lib.py` 逐行解释：配置、路径、命令和 Git

### 15.1 模块头与路径（1–27）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 1–5 | 模块 docstring | 说明它是所有 part 共用的基础设施，替代原 `build/lib.sh`。|
| 6 | future annotations | 与 `make.py` 相同，延迟类型注解解析。|
| 8–14 | 导入 | `os` 管环境和 CPU；`shlex/subprocess` 执行命令；`sys` 输出错误；`tomllib` 读配置；`Path` 管路径；`SimpleNamespace` 允许点号访问配置。|
| 16 | 分区注释 | 只是源码可读性的分隔线。|
| 17 | `ROOT_DIR` | `lib.py` 位于 `<root>/build/lib.py`，因此 `parent.parent` 是仓库根。|
| 18 | `BUILD_DIR` | `<root>/.cache`：Git checkout、编译对象和中间固件。|
| 19 | `OUT_DIR` | `<root>/output`：供用户烧录、发布、检查的最终产物。|
| 20–22 | `STATE_DIR` 背景说明 | RootFS 需要设备节点、owner、xattr 等 Linux 文件系统语义；macOS bind mount/virtiofs 不完全支持，因此推荐 named volume。|
| 23 | `STATE_DIR = ...` | 优先使用环境变量 `STATE_DIR`；未设置时回退 `.cache`，便于原生 Linux 直接运行，但在 macOS `/work` 上做 rootfs 通常不合适。|
| 24–25 | 自动建目录 | 模块导入时立即创建 `.cache`、`output` 和 state 目录。这意味着即使只运行 `make.py env`，也可能创建这些目录。路径重复时 `exist_ok=True` 安全通过。|
| 27 | `NPROC` | 使用可见逻辑 CPU 数作为 make 并行度；取不到则回退 4。容器没设 CPU 限额时可能看到主机全部 CPU。|

### 15.2 日志和退出（30–41）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 30 | logging 分隔注释 | 对应旧 shell 的 `log/warn/die`。|
| 31–32 | `log()` | 绿色粗体 `[+]` 输出普通进度。ANSI 转义在非彩色日志中会保留控制码。|
| 35–36 | `warn()` | 黄色 `[!]` 输出非致命告警。|
| 39–41 | `die()` | 红色 `[x]` 写 stderr，然后抛 `SystemExit(code)`；默认退出码 1。没有使用 `NoReturn` 注解，但语义上不会正常返回。|

### 15.3 TOML 转 namespace 和板型覆盖（44–81）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 44 | 配置分隔注释 | 目标是把 TOML 变成 `CFG.section.key`。|
| 45 | `_ns(obj)` | 递归转换函数。|
| 46–48 | dict → namespace | 字典每个 value 继续递归；本项目 TOML 没有复杂数组对象，非 dict 原样返回。键必须是合法属性名才能顺畅点号访问。|
| 51–52 | `BOARDS` 说明 | `--board` 支持表；每个条目给出 U-Boot defconfig、kernel DTB 和 RAUC compatible。架构/SoC/存储布局仍共用 config。|
| 53–58 | 两个板型映射 | Orange Pi 5 与 5 Pro 都是 RK3588S，但板级设备树和 U-Boot 配置不同；RAUC compatible 也必须区分，防止把错误 bundle 安装到另一板型。|
| 61 | `_load_config()` | 定义一次性配置解析函数。|
| 62–64 | 读取并转换 TOML | 二进制模式交给 `tomllib.load()`；顶层各 section 变成嵌套 `SimpleNamespace`。|
| 65–68 | `CROSS_COMPILE` 覆盖 | 只要环境中存在该变量，即使值为空字符串，也覆盖 TOML。原生 ARM64 用空前缀；x86_64 交叉编译常用 `aarch64-linux-gnu-`。|
| 69–71 | 获取板型覆盖 | `make.py` 先把 `--board` 写成 `OPI5_BOARD`，这里再消费。|
| 72–75 | 校验板名 | 不在映射表就退出，并提示添加映射或编辑 TOML。第二种建议只适用于“不使用未知 `--board`、直接改默认段”的情形。|
| 76–77 | 写入派生配置 | 同时覆盖板名、U-Boot defconfig、kernel DTB、RAUC compatible，避免只切一半导致混板产物。|
| 78 | 返回配置 | 得到最终 namespace。|
| 81 | `CFG = _load_config()` | import-time 单例；此后再修改 `OPI5_BOARD` 不会自动刷新，正因如此入口要先 `_pop_board_arg()`。|

### 15.4 子进程环境清洗（84–97）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 84 | subprocess 分隔注释 | 目标是接近 shell `set -euo pipefail` 的失败即停。严格说字符串 pipeline 没有显式 `set -o pipefail`，所以只检查 shell 最后一个命令的状态。|
| 85–90 | `_clean_env()` docstring | 解释 uv venv 会把最小 Python 放到 `PATH` 前面，但 U-Boot binman/内核脚本需要系统 Python 中的 setuptools/pyelftools，因此外部构建命令应避开 uv venv。|
| 91 | 复制环境 | 不修改调用者字典和全局 `os.environ`。若调用者传 `env`，以它为基础。|
| 92 | 移除 `VIRTUAL_ENV` | 同时取得 venv 根路径。|
| 93–96 | 从 PATH 移除 venv 条目 | 过滤以 venv 路径开头的 PATH 项。这里用 `startswith`，理论上也会移除名字共享该前缀的相邻路径。|
| 97 | 返回清洁环境 | uv 本身已启动 Python，但 make/binman 子进程会使用系统工具链。|

### 15.5 `run()` 和 `out()`（100–133）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 100 | `run()` 签名 | 支持 cwd、env、是否检查、是否捕获、文本模式和 stdin；`cmd` 可为 list 或字符串。|
| 101–106 | docstring | list 不经过 shell；字符串自动 `shell=True`。非零默认由 `die()` 中止，返回 `CompletedProcess`。|
| 107 | 判断命令类型 | 只要是 `str` 就认为需要 shell。`Path` 单独传入不行，通常作为 list 元素。|
| 108–110 | 字符串命令 | 原样执行和显示，适用于确实需要管道、重定向、glob 的少数步骤。|
| 111–113 | list 命令 | 每项转字符串；展示日志用 `shlex.quote` 组成可复制命令，但当前函数没有实际打印 `shown`，只在失败消息中使用。|
| 114–123 | `subprocess.run` | cwd 转字符串；环境先清洗；设置 shell/text/input；只有 capture 时把 stdout/stderr 接到 PIPE，否则实时继承终端。未传 `check=True` 给标准库，而是在下面统一处理。|
| 124–127 | 失败处理 | 默认任何非零都退出；若捕获了 stderr，先原样写出，再打印包含退出码和命令的错误。|
| 128 | 返回结果 | `check=False` 时调用者可以自己检查返回码。|
| 131–133 | `out()` | 固定捕获 stdout 并 `strip()`；适合取单行命令结果。当前 part 代码主要直接用 `run(..., capture=True)`。|

优先使用 list 形式，例如 `run(["make", "-C", kdir, "Image"])`，只有需要 `|`、`>` 或 shell glob 时才传字符串。这样路径不经 shell 展开，注入面更小。

### 15.6 浅克隆/更新源码（136–151）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 136 | git 分隔注释 | 实现幂等的 shallow checkout。|
| 137–138 | `fetch_git()` | 把目标转成 `Path`。参数是 repo URL、branch/tag/commit ref 和本地目录。|
| 139 | 已有 `.git` | 目录是 Git checkout 就走更新路径；不会验证 remote URL 是否仍等于配置 repo。|
| 140–142 | 更新路径 | depth=1 fetch 指定 ref，再 detached checkout `FETCH_HEAD`；本地源码改动可能导致 checkout 失败，防止静默覆盖。|
| 143–146 | 首次 clone branch/tag | 优先 `git clone --depth 1 --branch ref`，且暂不自动退出，以便处理 raw commit。|
| 147–151 | raw commit 回退 | 如果 `--branch` 不认识 ref，就先浅 clone 默认分支，再 shallow fetch raw ref，最后 checkout `FETCH_HEAD`。如果第一次失败留下非空目标目录，第二次 clone 可能也失败；常见 branch/tag 情形不受影响。|

`rkbin.ref = "master"` 不是不可变版本；即使 shallow，也会随上游移动。要做可复现/可审计发布，应把所有 repo ref 固定到 tag 或 commit，并固定下载的 uv 和 Python 依赖版本。

### 15.7 make 环境（154–159）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 154 | make env 分隔注释 | 对应旧 shell 的 `export ARCH CROSS_COMPILE`。|
| 155–159 | `make_env()` | 复制环境，写入 `ARCH` 和 `CROSS_COMPILE` 后返回。原生 arm64 时 cross prefix 为空；交叉编译时编译系统把它拼到 `gcc/ld/objcopy` 等工具名前。|

---

## 16. `build/orchestrator.py` 逐行解释

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 1–5 | 模块 docstring | 定义有序流水线和插件约定：每个 `build.parts.<name>` 暴露 `main()`。|
| 6 | future annotations | 延迟类型注解解析。|
| 8 | `import importlib` | 按 part 名动态导入模块。|
| 10 | `from . import lib` | 使用公共日志和失败函数；相对导入要求作为 `build` 包的一部分运行。|
| 12 | 注释 | 标记下面列表的顺序具有语义。|
| 13 | `PARTS = [...]` | 全量构建的唯一顺序定义。依赖链体现在顺序中，不是自动依赖图。|
| 16 | `run_part(name)` | 执行单个 part 的入口。|
| 17–18 | 白名单校验 | 阻止未知名称和任意动态模块导入。|
| 19 | 阶段日志 | 输出 `>>> kernel` 之类清晰边界。|
| 20 | 动态导入 | 如 `kernel` → `build.parts.kernel`。模块首次导入时会执行其顶层语句，但主要工作都放在 `main()`。|
| 21–22 | 检查接口 | 缺 `main` 就报错，给新增 part 一个简单契约。|
| 23 | `mod.main()` | 真正执行该阶段；异常/`SystemExit` 不被吞掉，因此流水线立即停止。|

新增一个 part 至少需要：创建 `build/parts/<name>.py`、定义无参 `main()`、把名字插入 `PARTS` 合适位置；还要同步入口帮助和文档。编排器不会自动推断前置产物。

---

## 17. 七个构建 part 逐行解释

### 17.1 `build/parts/bootloader.py`：DDR TPL 与 TF-A BL31

#### 文件头和版本选择函数（1–23）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 1–6 | docstring | 说明 DDR init 来自闭源 rkbin、BL31 默认从主线 TF-A 编译，以及给 U-Boot 的两个输出路径。|
| 7 | future annotations | 延迟类型注解。|
| 9–11 | 导入 | `re` 做自然版本拆分；`shutil` 复制；`Path` 用于类型和 glob。|
| 13–14 | 导入 lib/CFG | `lib` 提供路径与命令，`CFG` 提供 rkbin/TF-A/board 配置。|
| 17–18 | `_newest()` | 在指定目录按 glob 找“版本最高”文件，模拟 `sort -V | tail -1`。|
| 19–20 | `vkey()` | 用正则把文件名拆成数字段和文本段；数字转 int，所以 `v1.21` 能正确排在 `v1.9` 后，而不是字典序相反。|
| 22 | glob | `Path.glob` 返回相对 base 的匹配文件；配置中的模式可含子目录。|
| 23 | 选最大值 | 有结果取最大版本键，无结果返回 `None`。同版本文本的大小写/后缀仍按 Python 比较规则。|

#### 主流程（26–63）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 26 | `main()` | bootloader part 入口。|
| 27–29 | 三个目录 | TF-A 和 rkbin checkout 放 `.cache`；标准化固件输出放 `.cache/firmware`。|
| 30 | 创建输出目录 | 支持重复运行。|
| 32 | 阶段注释 | 第一部分只选取 DDR blob，不编译它。|
| 33 | 获取 rkbin | clone/update `CFG.rkbin.repo@ref`。当前 `master` 会漂移。|
| 34 | 选择 DDR 文件 | 根据 `ddr_glob` 选自然版本最高者；文件名同时覆盖 LPDDR4 2112 MHz/LPDDR5 2400 MHz 通用 blob。|
| 35–36 | 防御检查 | 没匹配或路径不是普通文件就退出。|
| 37 | 复制为稳定名 | 下游不需要知道上游版本化文件名，只消费 `firmware/ddr.bin`。|
| 38 | 日志 | 保留实际选中版本，方便审计构建日志。|
| 40 | BL31 分支注释 | 可选预编译 rkbin BL31 或源码 TF-A。|
| 41 | `use_rkbin_bl31` | TOML 布尔开关。默认 false。|
| 42–45 | 预编译分支 | 从 rkbin 的 `bl31_glob` 选最新版并检查，记录来源；不运行编译器。|
| 46–47 | 源码分支开始 | shallow checkout TF-A 的固定 ref。|
| 48 | 构建提示 | `PLAT=rk3588` 选择 Rockchip 平台端口。|
| 49–53 | 运行 make | `-C` 切源码目录，`-jN` 并行；传 `CROSS_COMPILE`；只构建 `bl31` target。`check=False` 为下一行生成定制回退提示。|
| 54–55 | 编译失败 | 指示用户可把 `use_rkbin_bl31=true` 作为兼容性回退，而不是自动静默换 blob。|
| 56 | 推导产物路径 | TF-A 的 release BL31 ELF 固定在 `build/rk3588/release/bl31/bl31.elf`。|
| 57–58 | 验证产物 | make 返回 0 但文件缺失也视为失败。|
| 59 | 记录版本 | 日志明确采用主线 TF-A ref。|
| 60 | 统一复制 BL31 | 无论分支来源，下游都读取 `.cache/firmware/bl31.elf`。|
| 62 | 完成日志 | 列出两个契约产物。|
| 63 | `ls -l` | 让日志显示大小、权限和时间；文件缺失会再次使阶段失败。|

这里编译的是 EL3 固件 **BL31**：它负责 ARMv8-A Secure Monitor、异常级切换和 PSCI 等；DDR TPL 则在 DRAM 可用前初始化内存。RK3588 启动大致为 BootROM → DDR TPL/SPL → BL31 + U-Boot proper → Linux。

### 17.2 `build/parts/uboot.py`：SPL、U-Boot proper 和 FIT

#### 文件头与输入检查（1–24）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 1–5 | docstring | 输入、输出和 A/B env 的职责边界。env 文本不编进这里的默认环境，而由 image part 制成独立 env 区。|
| 7 | future annotations | 延迟注解。|
| 9 | `shutil` | 复制最终 U-Boot 文件到 output。|
| 11–12 | 导入 | 公共设施和最终配置。|
| 15 | `main()` | U-Boot part 入口。|
| 16–19 | 路径 | checkout、firmware 目录和两个前置输入。|
| 20–21 | 前置检查 | 两个文件缺一即退出；不会自动先运行 bootloader。|
| 23 | `cc` | 交叉工具链前缀的短变量。|
| 24 | `env` | 把 ARCH/CROSS_COMPILE 放进子进程环境。命令行也重复传 CROSS_COMPILE，属于显式强化。|

#### 配置和编译（26–62）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 26 | 获取 U-Boot | checkout `CFG.uboot.repo@ref`，当前 v2025.01。|
| 27 | 配置提示 | 显示板级 defconfig；`--board` 会切换该值。|
| 28 | `make <defconfig>` | 生成 `.config` 基线。`-C` 不改变 Python 当前目录。|
| 30–31 | env-in-MMC 背景 | RAUC 通过 BOOT_ORDER/BOOT_x_LEFT 管 A/B 状态；必须持久保存，不能使用易失或 nowhere backend。|
| 32–33 | 偏移/大小转十六进制 | 大写十六进制，分别来自 14 MiB 与 32 KiB 配置。|
| 34 | 日志 | `dev 0` 表示 U-Boot 的 MMC 设备 0，当前板上假定是 SD。5 Pro 带 eMMC，必须实机确认枚举。|
| 35–36 | config 工具和 `.config` | U-Boot 自带 `scripts/config` 非交互修改 Kconfig。|
| 38–39 | `ubcfg` helper | 自动补 `--file <.config>`，减少重复。|
| 41 | env backend | `-d ENV_IS_NOWHERE` 关闭无持久后端；`-e ENV_IS_IN_MMC` 启用 MMC。|
| 42 | ENV_OFFSET | 告诉 U-Boot raw env 在设备的字节偏移，必须与 image part 写入位置和 `/etc/fw_env.config` 一致。|
| 43 | ENV_SIZE | 三处同样必须一致，否则 CRC/读取越界会导致环境无效。|
| 44 | SYS_MMC_ENV_DEV | env 所在 U-Boot MMC 号。|
| 45 | 命令/文件系统能力 | A/B 脚本需要 ext4load、整数运算和 saveenv，因此启用对应命令。|
| 46 | `olddefconfig` | 根据依赖补全新 Kconfig 值，清理不一致配置。|
| 48 | 构建提示 | 标出要注入的 BL31 与 ROCKCHIP_TPL。|
| 49–50 | 完整 make | 并行编译。U-Boot build system 将 DDR TPL/SPL 组合成 idbloader，并将 BL31、U-Boot proper、DTB 等组合进 FIT。|
| 52 | 迭代两个产物 | 只发布刷盘所需文件。|
| 53–55 | 文件验证 | 缺失即失败，不留下“成功但不可用”的 output。|
| 56 | 复制 output | 使用稳定发布目录供 image part 消费。|
| 57–61 | 完成日志 | 同时显示 raw image 中预期写入扇区，帮助对照 storage config。|
| 62 | `ls -l` | 记录最终文件元数据。|

### 17.3 `build/parts/kernel.py`：Linux 内核、设备树和模块

#### 文件头和 make 包装（1–29）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 1–5 | docstring | 定义四类 kernel 输出以及 rootfs/image 的消费者。|
| 6 | future annotations | 延迟注解。|
| 8–9 | 导入 | `shutil` 清 staging/复制；`Path` 从配置路径取 DTB basename。|
| 11–12 | lib/CFG | 共用路径、命令和配置。|
| 15 | `main()` | kernel part 入口。|
| 16 | `kdir` | Linux 源码和对象都在 `.cache/linux`，属于 in-tree build。|
| 17 | `kout` | 发布到 `output/kernel`。|
| 18 | `modstage` | `modules_install` 的临时根目录。|
| 19 | 创建 kout | 支持首次和增量构建。|
| 21 | 获取 Linux | checkout 稳定树 ref，当前 v6.15。|
| 23–25 | 环境短变量 | ARCH=arm64，CROSS_COMPILE 视主机架构而定。|
| 27–29 | `kmake()` | 统一执行 `make -C linux ARCH=... CROSS_COMPILE=...`，并把额外参数/关键字透传给 `lib.run`。|

#### Kconfig、编译和收集产物（31–74）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 31–32 | 基线 defconfig | arm64 通用默认配置写入 `.config`。重新运行会覆盖上次手工改的 `.config`。|
| 34–35 | config 工具 | Linux 自带非交互 Kconfig 编辑器和目标 `.config`。|
| 37–41 | RootFS/RAUC 功能片段 | 强制开启 ext4、SquashFS 及 XZ/Zstd、overlayfs、loop、configfs；`-e` 设 built-in。传给 scripts/config 的符号不带 `CONFIG_` 前缀。|
| 43–46 | HDMI 背景注释 | RK3588 显示路径是 VOP2 → HDMI-QP controller → HDPTX PHY；只开 PHY 不够。注释还说明最低内核版本和 framebuffer console 目的。|
| 47–50 | HDMI 配置片段 | DRM_ROCKCHIP 与 PHY 编译成模块 (`-m`)，VOP2/HDMI-QP/FBDEV 内建 (`-e`)；Kconfig 依赖可能在 olddefconfig 中调整最终状态，应以 `.config` 为准。|
| 51 | `olddefconfig` | 解析依赖、为未回答的新选项使用默认值。|
| 53–54 | 核心编译 | `Image` 是未压缩 ARM64 内核镜像；`dtbs` 会编译 arm64 下大量设备树；`modules` 编译所有 `=m` 功能。|
| 56 | 获取 kernelrelease | `make -s kernelrelease` 静默打印如 `6.15.0`；capture 后去换行。若源码 dirty，release 可能带后缀，模块目录必须完全一致。|
| 57 | 版本日志 | 为后面 depmod 和故障排查保留精确版本。|
| 59–62 | 重建模块 staging | 删除旧目录防止不同内核版本模块混入，再创建干净根。|
| 63 | `modules_install` | 以 `INSTALL_MOD_PATH` 为假根安装到 `modules-staging/lib/modules/<krel>`，不会污染构建容器自身 `/lib/modules`。|
| 65 | 收集产物注释 | 注释中的历史 P3/P4 对应 rootfs/image。|
| 66 | `dtb_name` | 丢弃 `rockchip/` 前缀，最终 `/boot` 使用 basename。|
| 67 | 复制 `Image` | 从标准 ARM64 boot 输出发布。|
| 68 | 复制目标 DTB | 虽然 `make dtbs` 编译很多 DTB，只挑配置指定板型。|
| 69 | 写 release 文本 | 保留尾换行，rootfs 用 `.strip()` 读取。|
| 70 | 打包 modules | 从 staging 根打包相对路径 `lib/modules`，rootfs 可直接在 `/` 解压。|
| 72–73 | 列出产物 | `ls -lh` 显示人类可读大小。|
| 74 | 历史完成标记 | P2 是旧阶段编号；当前真实命令名是 `kernel`。|

### 17.4 `build/parts/rootfs.py`：Ubuntu RootFS

这是最长、权限要求最高的阶段。它没有“编译 Ubuntu”，而是用发行版仓库装出一个 ARM64 用户空间，再离线注入内核、服务、用户和 A/B 配置。

#### 文件头、导入和首启扩容脚本（1–37）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 1–7 | docstring | 声明 noble/arm64、输出位置、root + privileged 要求，以及 Shell heredoc/cleanup 到 Python 的迁移方式。|
| 8 | future annotations | 延迟注解。|
| 10–13 | 导入 | 环境/UID/chmod、复制删除、Path、命令探测。|
| 15–16 | lib/CFG | 共用运行器和配置。|
| 18 | `_GROW_DATA` 注释 | raw string 模拟 shell quoted heredoc，保证 `$DATA` 等变量现在不被 Python展开，而是在目标板首启执行。|
| 19 | shebang | 生成的 `/usr/local/sbin/grow-data` 用 `/bin/sh`。|
| 20 | 功能注释 | 数据分区和 ext4 文件系统扩到整盘，重复执行安全。|
| 21 | 固定 PATH | systemd 早期服务环境较精简，显式包含 sbin。|
| 22 | 等待 udev | 最多等待设备事件 10 秒，失败不阻塞启动。|
| 23 | 稳定设备路径 | 按 GPT PARTLABEL `data` 查设备，不依赖它是 `mmcblk0p3` 还是其他名字。|
| 24 | 不存在即退出 | 镜像/模拟环境没有 data 时不报错。|
| 25 | 解析真实节点 | 如 `/dev/mmcblk0p3`。|
| 26–29 | 拆磁盘和分区号 | 第一分支处理名字中含数字且用 `p` 分隔的设备（mmc/nvme）；第二分支处理 `/dev/sda3` 类。|
| 30 | 安全校验 | 磁盘必须是 block device 且分区号非空。|
| 31–34 | 可选 growpart | 工具存在才扩 GPT 分区，失败允许继续；再次等 udev 刷新分区表。|
| 35 | 扩 ext4 | `blkid` 能识别后调用 `resize2fs`；失败不影响系统启动。|
| 36 | 成功退出 | 服务保持幂等和非阻断。|
| 37 | 结束字符串 | 实际写文件时包含前述全部文本。|

#### 三个 systemd/networkd 配置字符串（39–89）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 39–53 | `_GROW_SERVICE` | oneshot 服务在本地文件系统准备前运行扩容脚本；`DefaultDependencies=no` 精确控制早期顺序；`RemainAfterExit=yes` 让成功状态保持 active；安装到 `local-fs-pre.target`。|
| 55–67 | `_MARK_GOOD_SERVICE` | 启动后依赖并拉起 RAUC 服务，再执行 `rauc status mark-good`，重置当前槽尝试次数，避免健康系统在三次重启后被回滚；安装到 multi-user target。真实产品通常应在应用健康检查通过后再 mark-good，而不是只要系统启动到 multi-user 就标记。|
| 69–74 | `_WIRED_NETWORK` | 匹配 `en*` 或 `eth*` 有线接口并启用 DHCP。不会配置 Wi-Fi、静态 IP 或特殊命名接口。|
| 76 | `_INCLUDE` 开始 | 拼成一个不含空格的逗号分隔 debootstrap 包列表。|
| 77–82 | 包策略注释 | 解释只保留目标设备需要的软件，调试工具留给设备后续 apt 安装。|
| 83–84 | 基础包 | systemd、DNS、DBus/udev、网络、SSH/sudo、证书、扩容、进程工具、nano、Python。|
| 85–88 | RAUC 包说明和追加 | Ubuntu 将 CLI 与 D-Bus daemon 拆包；同时装 libubootenv 让 RAUC 能读写 U-Boot env。|
| 89 | 字符串结束 | 相邻字符串字面量由 Python 编译期自动拼接。|

#### 清理残留挂载（92–98）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 92–93 | `_cleanup(rootfs)` | 可重复调用的卸载函数。|
| 94 | 卸载顺序 | 先子挂载 `dev/pts`，再 `dev`，最后 sys/proc，避免父挂载 busy。|
| 95 | 拼路径 | 得到 staging 下 mountpoint。|
| 96–97 | 检查后 lazy/force 卸载 | `mountpoint -q` 返回 0 才 `umount -lf`；两步都用 `check=False` 和捕获输出，清理不会覆盖原始构建异常。|

#### 输入、权限和 debootstrap（100–138）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 100 | `main()` | rootfs part 入口。|
| 101 | RootFS 路径 | 通常 `/state/rootfs`，named volume 提供 Linux inode/owner/xattr。|
| 102 | kernel output | 读取主机 bind mount 中的发布产物。|
| 103 | 证书目录 | RAUC 开发 CA 保存在仓库 `build/certs`，不在 state volume。|
| 105–108 | kernel 前置检查 | 模块包和 Image 必须存在；DTB 在稍后复制时若缺失会由 `copyfile` 抛错。|
| 109 | 读取 kernel release | 决定 depmod 的模块版本。|
| 110 | DTB basename | 从配置的 `rockchip/...dtb` 取文件名。|
| 111–112 | 登录密码 | 可由环境变量覆盖；默认明文 `123456` 和 `3597` 仅适合开发，生产镜像必须更换或禁用密码登录。|
| 114–115 | 检查 debootstrap | 防止误在未准备的主机环境运行。|
| 116–117 | 检查 root | chroot、mount、设备节点和文件 owner 需要 UID 0。privileged 与 UID 0 是相关但不同的条件。|
| 119 | 预清理 | 上次异常遗留 bind mount 时，先卸载再删除目录。|
| 120 | `try` | 确保无论后面何处失败都执行 finally 卸载。|
| 121 | 删除旧 RootFS | 每次 rootfs part 都从零重建，不做增量 apt 更新。路径固定追加 `/rootfs`。|
| 122 | 创建空目录 | 作为 debootstrap target。|
| 124 | base system 阶段注释 | 开始发行版安装。|
| 125 | 日志 | 标记 suite 和“native”；真正是否原生取决于容器架构。|
| 126–130 | debootstrap 命令 | 强制 ARM64、minbase、Ubuntu archive keyring、组件和 include 包，最后依次给 suite、目标目录、mirror。ARM64 容器可直接运行第二阶段；x86_64 容器需正确配置 qemu/binfmt，否则可能 Exec format error。|
| 132 | apt sources 注释 | debootstrap 完成后写设备长期使用的软件源。|
| 133 | `m, s` | 镜像地址和 suite 的短名。|
| 134–138 | 写 sources.list | 配置 release、updates、security 三个 pocket，且开放 main/restricted/universe/multiverse。这里比 debootstrap 的 `components=main,universe` 更宽。镜像站必须实际同步这些 pocket。|

#### 注入 kernel、uv 和 RAUC（140–194）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 140 | 阶段注释 | kernel modules 和 `/boot`。|
| 141 | 日志 | 写明精确 release。|
| 142 | 解压 modules | tar 内含 `lib/modules/...`，以 RootFS 为 `-C` 后直接落到正确位置。保留 tar 中的 owner/mode。|
| 143 | 建 `/boot` | minbase 不保证目录存在。|
| 144–145 | 复制 Image/DTB | 目标机 U-Boot env 的 `ext4load` 会从所选 rootfs 分区读取这两个文件。|
| 147 | uv 阶段注释 | 目标 RootFS 内的 uv 与 builder image 中的 uv 是两份独立二进制。|
| 148 | 日志 | 明确下载 ARM64 standalone。|
| 149–153 | 下载并解压 uv | 字符串命令需要 shell pipe：curl 下载 GitHub `latest` tar.gz，tar 解到 `/usr/local/bin` 并去掉顶层目录。没有固定版本或 checksum，影响可复现和供应链审计。若 curl 成功但 tar 失败，未启用 pipefail 时 shell 最终仍通常由 tar 返回非零。|
| 154–155 | 可执行检查 | 最终 `uv` 必须存在且 executable；失败提示可能是网络问题。|
| 157 | RAUC 阶段注释 | 生成开发证书和设备配置。|
| 158 | 创建证书目录 | 在主机项目 bind mount 上创建，后续构建复用。|
| 159 | 幂等判断 | 只看 cert 是否存在；若 cert 存在但 key 丢失，不会重建，rauc part 才报缺 key。|
| 160–164 | 生成自签 CA | RSA-4096、无私钥口令、有效期 3650 天、固定 subject；capture 隐藏 OpenSSL 噪音。它是开发密钥，不应作为公开仓库中的生产签名策略。|
| 165 | 私钥权限 | 仅 owner 可读写。bind mount/宿主 FS 的语义仍需检查。|
| 166 | 建目标 RAUC 配置目录 | 为 keyring/system.conf 做准备。|
| 167 | 安装公钥 | 目标机只需要证书验证 bundle，不应携带签名私钥。|
| 168–186 | 写 `system.conf` | compatible 限制硬件型号；bootloader=uboot 选择后端；RAUC 状态放 `/data/rauc`；定义两个 ext4 rootfs slot，按 PARTLABEL 找设备并映射 bootname A/B。|
| 188 | libubootenv 注释 | RAUC 的 U-Boot backend 最终通过 `fw_printenv/fw_setenv` 操作 SD raw env。|
| 189–190 | 格式化偏移/大小 | 与 U-Boot Kconfig 和 image 写入保持同源。|
| 191–194 | 写 `/etc/fw_env.config` | 目标设备硬编码 `/dev/mmcblk0`。在 Orange Pi 5 Pro 等带 eMMC 的板上要验证 SD 节点，否则 RAUC 可能修改错误设备。|

#### 离线系统配置（196–224）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 196 | 阶段注释 | 无需 chroot 的纯文件配置。|
| 197 | hostname | 写设备主机名。|
| 198–202 | hosts | 配置 IPv4 localhost、主机名和 IPv6 localhost。|
| 203 | 清空 machine-id | 首次启动由 systemd 生成唯一 ID，防止所有镜像克隆设备共享同一 ID。|
| 205–210 | fstab | 只声明共享 data 分区；根分区由 kernel `root=` 参数指定。`nofail` 防止 data 异常阻塞启动，`x-systemd.makefs` 可在空分区上创建文件系统。|
| 211 | 创建 mountpoint | `/data` 同时承载应用数据和 RAUC data-directory。|
| 213 | 扩容注释 | data 在镜像中只有剩余约 0.5 GiB，首启扩到 SD 尾部。|
| 214–217 | 安装 grow-data | 创建 sbin、写脚本、设 0755。|
| 218 | 写 grow service | 还未 enable，enable 在 chroot 阶段完成。|
| 219 | 写 mark-good service | 同上。|
| 221–222 | networkd 配置 | 创建目录并写 DHCP 匹配规则。|
| 223–224 | resolv.conf symlink | 指向 systemd-resolved stub。`ln -sf` 的目标位于 RootFS 内；绝对 symlink 在目标机根下解析。app part 为联网装包会暂时用真实 resolv.conf 覆盖它。|

#### chroot 配置、瘦身和 finally（226–258）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 226 | 阶段注释 | 用户和 systemd enable 需要在目标 RootFS 环境执行命令。|
| 227–230 | 挂载 proc/sys/dev/devpts | 给 chroot 提供进程、sysfs 和设备视图。需要 privileged；任一步失败都会跳 finally。|
| 231 | 组装 `chroot_script` | 生成多行 shell，交给目标 `/bin/bash -e` 从 stdin 执行。|
| 232 | 创建普通用户 | home、bash、sudo 和 dialout 组；用户名来自 TOML。重复运行不会遇到已有用户，因为 RootFS 每次先删净。|
| 233 | 设置用户密码 | `chpasswd` 从管道读明文。若密码包含引号、换行或 shell 特殊字符，当前 f-string 拼接可能出问题；适合简单开发密码。|
| 234 | 设置 root 密码 | 同样风险。|
| 235 | enable SSH | 创建 systemd wants symlink，使目标板开机启动 sshd。|
| 236 | enable networkd/resolved | 启动有线 DHCP 和 DNS。|
| 237 | enable serial getty | 在 RK3588 常用调试串口 ttyS2 提供登录。|
| 238 | enable RAUC daemon | 兼容不同包布局，失败被 `|| true` 忽略。|
| 239 | enable grow-data | 首启扩容服务。|
| 240 | enable mark-good | 当前槽自动标记健康。|
| 241 | `depmod -a` | 为精确 kernel release 生成 modules.dep 等索引。|
| 242 | 字符串结束 | Python 相邻字面量拼接为完整脚本。|
| 243 | chroot 执行 | `bash -e` 让脚本中未被显式忽略的失败立即中止；stdin 来自 `input`。|
| 245 | 瘦身注释 | 删除不影响运行的包缓存。|
| 246 | `apt-get clean` | 在 chroot 内清 deb cache；失败不阻塞。|
| 247–251 | shell glob 清理 | 删除 apt lists、deb 包和 tmp 内容；使用 shell 是为了展开 `*`，错误忽略。重新在目标机 apt install 前要 `apt update`。|
| 252–253 | `finally` cleanup | 无论成功或异常都尝试卸载，避免 `/state/rootfs` 下残留宿主挂载。|
| 255 | `du -sh` | 捕获 RootFS 表观大小；失败不致命。|
| 256 | 安全取 size | 输出为空时用 `?`。|
| 257 | staging 日志 | 告知 RootFS 实际路径和大小。|
| 258 | 登录提示 | 会把普通用户默认密码显示到构建日志；生产 CI 日志不应使用默认密码。|

### 17.5 `build/parts/app.py`：应用安装约定

#### 约定和准备（1–41）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 1–9 | docstring | 定义四种约定式输入：`bin/*`、`*.service`、`overlay/`、`requirements.txt`；声明执行位置和权限需求。|
| 10 | future annotations | 延迟注解。|
| 12–14 | 导入 | UID/权限与目录复制。|
| 16 | lib | 只需公共库；app 不直接读 CFG。|
| 19 | `main()` | app part 入口。|
| 20 | apps 根目录 | 扫描 `app/apps` 下所有直接子目录。|
| 21 | RootFS 目录 | 通常 `/state/rootfs`。|
| 22–23 | 前置检查 | 没有 RootFS 就提示先跑 rootfs，并提醒挂载同一个 volume。|
| 25 | 排序应用 | 保证安装顺序稳定，当前为 hello、otaweb。一个 app overlay 可能覆盖前一个的文件，名字排序会影响结果。|
| 27–28 | 检测 Python 依赖 | 只要任一 app 有 requirements，就为整次安装准备 chroot。|
| 29 | `mounted=False` | 跟踪本函数是否做了挂载，供 finally。|
| 30–32 | root 权限 | 无 Python requirements 的纯复制 app 理论上可非 root；存在 requirements 时必须 chroot/mount。|
| 33–34 | 检查目标 uv | rootfs part 应已安装 ARM64 uv。|
| 35–36 | mount proc/dev | `check=False` 允许它们已经挂载，但这也可能掩盖真实 mount 失败，后续 chroot 才暴露。|
| 37–40 | 临时 DNS | 设计意图是把构建容器 `/etc/resolv.conf` 内容复制入 RootFS，让 uv 能访问 PyPI；异常被忽略。但 rootfs part 已把目标做成指向 `/run/systemd/resolve/stub-resolv.conf` 的**绝对 symlink**，`copyfile` 会跟随它并在构建容器根下解析，而不是写进 RootFS。常见结果是复制失败且被静默吞掉，随后 chroot 中 uv 无 DNS。当前 Python 实现应像本文 12.7 的手工命令那样先 unlink 目标、复制普通文件，安装结束后再恢复 symlink。|
| 41 | 标记 mounted | finally 会尝试卸载。|

#### 安装循环（43–83）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 43 | `try` | 确保应用安装失败也卸载 proc/dev。|
| 44 | 计数器 | 最终只统计 app 目录数量，不统计文件。|
| 45–47 | 遍历和日志 | 按目录名字典序安装。|
| 49–50 | `bin` 目录 | 可选。|
| 51–54 | 安装每个普通文件 | `install -D` 自动建父目录，`-m755` 设可执行，目标 `/usr/local/bin/<name>`；不会递归子目录。|
| 56–59 | 安装 service | app 根下所有 `*.service` 以 0644 放入 `/etc/systemd/system`。|
| 60–62 | 离线 enable | 创建 `multi-user.target.wants` 并用绝对 symlink 指向 unit，相当于针对简单 `[Install] WantedBy=multi-user.target` 的 `systemctl enable`。|
| 64–66 | overlay | `cp -a overlay/. rootfs/` 保留 mode/timestamp/symlink 并合并到根；它可以覆盖系统文件，新增 app 时需审查路径。|
| 68–69 | requirements | 约定 requirements 在 app 根。|
| 70 | 日志 | 表示为该 app 创建独立 venv。|
| 71 | 安装 requirements | 0644 放 `/opt/<name>/requirements.txt`，`-D` 创建目录。|
| 72–77 | chroot 内 uv | 固定 PATH/HOME；用目标 `/usr/bin/python3` 创建 `/opt/<name>/venv`；按 requirements 从 PyPI 安装；最后删 uv cache 缩小镜像。依赖安装发生在 ARM64 RootFS 内，原生 ARM64 builder 最稳；含 native extension 的 wheel/源码编译必须与目标架构兼容。|
| 78 | 计数加一 | 无论 app 是否有任何内容，只要目录被遍历就计数。|
| 79 | 完成日志 | 显示数量和 staging 路径。|
| 80–83 | finally 卸载 | 只有 `mounted=True` 才 lazy/force 卸载 dev、proc；顺序合理，失败不覆盖原异常。|

当前应用实际进入 RootFS 的内容：

| app | 安装内容 | 是否“编译” |
|---|---|---|
| `hello` | `/usr/local/bin/hello` + `hello.service` | 不编译，只复制 shell 脚本并设可执行 |
| `otaweb` | `/opt/otaweb/app.py`、service、requirements、独立 venv | Python 源码不预编译；uv 安装 Flask/Waitress 及依赖，可能下载 wheel 或构建含扩展的包 |

`requirements.txt` 当前只写 `flask`、`waitress`，没有版本锁。不同日期构建可能解析到不同版本；正式发布建议锁版本和哈希，或用受控 package index/wheelhouse。

### 17.6 `build/parts/image.py`：无 loop 的 GPT A/B 镜像

#### 文件头、`dd` helper 和输入（1–42）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 1–7 | docstring | 描述 GPT 前 raw boot 区、三个分区、输出位置，以及“不需要 loop devices”的设计。|
| 8 | future annotations | 延迟注解。|
| 10–12 | 导入 | `os.access`、Path、命令探测。|
| 14–15 | lib/CFG | 公共设施和存储几何配置。|
| 18 | `_dd(src,dst,seek)` | 统一把一个文件写入 raw image 的指定 512-byte sector。|
| 19–20 | `dd` 参数 | `conv=notrunc` 不截短目标镜像；`sparse` 尝试保留零块为空洞；`status=none` 减少日志。`seek` 必须是扇区数而非字节数。|
| 23 | `main()` | image part 入口。|
| 24 | RootFS 输入 | named volume staging tree。|
| 25–27 | 工作路径 | raw image、rootfs_a ext4 都保留在 `/state/image`，避免把多 GiB 中间文件放 macOS bind mount。|
| 28 | env 文本 | 仓库中可审查的 A/B U-Boot 环境源。|
| 30–32 | U-Boot/env 输入检查 | `idbloader.img`、`u-boot.itb`、env 文本缺一即退出。错误提示合并了两种前置来源。|
| 33–34 | RootFS 检查 | app 不是硬前置；如果没跑 app，仍可用纯 rootfs 制镜像。|
| 36 | 创建 work | volume 内目录。|
| 37–38 | 删除旧文件 | raw、ext4、env binary/text 都重建；`missing_ok=True` 支持首次运行。|
| 40–41 | 分区/镜像尺寸 | 每槽和总 image MiB 从 TOML 获取。|

#### ext4、env、GPT 和 raw 写入（43–97）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 43 | rootfs_a 阶段注释 | 先做可独立写入 GPT 分区的 ext4 文件。|
| 44 | 日志 | 显示槽大小与源目录。|
| 45 | `truncate` ext4 文件 | 创建指定逻辑大小的 sparse 文件。|
| 46–47 | `mke2fs -d` | 直接从目录填充 ext4，不需 mount/loop；label=rootfs_a；禁用 lazy inode table/journal 初始化，确保刷到设备后元数据已初始化，也让 bmap 更准确，但构建更耗时。|
| 49 | env 阶段注释 | 将文本变成带 CRC/固定大小的 U-Boot env binary。|
| 50 | 日志 | 显示配置 size。|
| 51 | 首选 mkenvimage | 使用刚编译 U-Boot 自带工具，版本匹配。|
| 52–56 | PATH 回退 | checkout 工具不可执行时找系统命令；都没有就要求先跑 uboot。|
| 57–58 | env 预处理说明 | 去注释/空行，并动态替换板型 DTB。|
| 59 | DTB basename | 与 RootFS `/boot/<dtb>` 一致。|
| 60 | 收集列表 | 准备规范化 env。|
| 61–63 | 逐行过滤 | 空白行和首个非空字符为 `#` 的注释不进入 env。|
| 64–65 | 覆盖 fdtfile | 无论源文件默认值，最终与 `--board` 选择匹配。|
| 66 | 保留环境行 | 其他行原样保留，包括 `${var}`，由 U-Boot 运行时展开。|
| 67 | 写 env.txt | 每行 `key=value`，末尾补换行。|
| 68–69 | `mkenvimage` | `-s` 固定 32 KiB，`-o` 输出 env.img；工具会加 CRC 和 padding。|
| 71 | GPT 阶段注释 | 创建总镜像和分区表。|
| 72–73 | sparse raw image | 逻辑大小 4608 MiB，但初始实际占用很小。|
| 74 | `sgdisk -Z` | 清除已有 GPT/MBR 数据；对新文件也执行以保证干净。输出捕获。|
| 75 | 第一分区起点 | 16 MiB，为 GPT、idbloader、U-Boot、env 留出 raw 区。|
| 76–77 | rootfs_a 分区 | 从 16 MiB 开始，大小 2048 MiB，label rootfs_a，类型 8300 Linux filesystem。|
| 78–79 | rootfs_b 分区 | `0` 让 sgdisk 选择下一个对齐起点，大小相同；初始不写文件系统，等待 RAUC。|
| 80 | data 分区 | 从下一个空闲对齐位置到镜像末尾；label data。|
| 81 | 打印 GPT | 日志中可检查扇区范围和重叠。|
| 83 | 回读注释 | 不硬编码 p1 sector，适应 sgdisk 对齐。|
| 84–85 | 解析 First sector | 从 `sgdisk -i 1` 英文输出中找第三字段。若工具输出本地化或格式改变可能得到空字符串；代码没有显式检查，随后 dd 会失败。|
| 86 | 日志 | 显示解析结果。|
| 88 | raw boot 区注释 | 三个对象都写在 partition 1 起点之前。|
| 89 | 日志 | 标记写入开始。|
| 90 | 写 idbloader | 默认 sector 64，即 32 KiB。|
| 91 | 写 u-boot.itb | 默认 sector 16384，即 8 MiB。|
| 92 | 写 env | 字节偏移除以 512 转 sector；默认 0xE00000 / 512 = 28672。配置应校验可整除且不与其他对象重叠。|
| 94–96 | 写 rootfs_a | ext4 文件从 GPT 查到的 partition 1 first sector 写入；逻辑大小必须等于分区大小。|

#### bmap 和压缩（98–123）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 98–102 | 设计注释 | raw image 大部分是 sparse holes/未使用块；bmap 记录应写块，避免刷完整 4.5 GiB。必须在 xz 前针对 raw 布局生成。|
| 103 | bmap 输出名 | `output/orangepi5-ab.img.bmap`。|
| 104 | 删除旧 bmap | 防止本次没有 bmaptool 时误保留旧 map 与新 image 配对。|
| 105–107 | 可选生成 | builder 有 bmaptool 就 `bmaptool create`。生成 map 含校验信息，刷写时可验证映射数据。|
| 108–109 | 无工具告警 | 不阻止 image 生成，flash 会回退 dd。|
| 111 | xz 输出名 | `output/<image.name>.xz` 位于主机项目。|
| 112–113 | 日志和删旧文件 | 防止压缩失败后旧产物被误认为新构建。|
| 114 | xz pipeline | `-T0` 用所有 CPU，`-2` 偏速度，`-c` 写 stdout，再重定向到 output。路径来自受控配置并用单引号包裹；若路径包含单引号会破坏 shell，但当前固定路径没有。|
| 116–117 | 完成和 xz 大小 | 历史 P4 标记；列出压缩镜像。|
| 118–119 | 可选 bmap 大小 | 只有成功生成才列。|
| 120 | raw 位置 | raw 文件仍在 volume，可用于 `sgdisk`/调试，不复制到 output。|
| 121–123 | 刷盘提示 | 推荐项目 flash 封装；同时给 macOS dd 回退示例。示例设备名必须替换且先卸载。|

默认布局换算：

```text
sector 64       = 64 × 512       = 32 KiB   → idbloader.img
sector 16384    = 16384 × 512    = 8 MiB    → u-boot.itb
sector 28672    = 0xE00000/512   = 14 MiB   → U-Boot env（32 KiB）
partition 1     = 16 MiB 起，2 GiB          → rootfs_a ext4
partition 2     = 紧随其后，2 GiB           → rootfs_b，初始空
partition 3     = 剩余空间                   → data，首启创建/扩容
```

### 17.7 `build/parts/rauc.py`：签名 OTA bundle

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 1–5 | docstring | bundle 写入 inactive A/B rootfs slot；此处只制作更新包，不执行升级。|
| 6 | future annotations | 延迟注解。|
| 8–10 | 导入 | 环境变量、日期默认版本、命令探测。|
| 12 | lib | 使用路径、CFG、run/log。|
| 15 | `main()` | RAUC part 入口。|
| 16 | RootFS 输入 | bundle 内容来自当前 `/state/rootfs`；如果 image 之后又改 RootFS，bundle 和首刷镜像可能不一致。|
| 17 | bundle staging | `/state/bundle`。|
| 18–19 | cert/key | 开发 CA 公钥和私钥都在仓库 `build/certs`；私钥只用于构建机。|
| 20 | bundle output | 固定名 `output/orangepi5-update.raucb`，当前未跟 board/image name 自动变化。|
| 21 | 版本 | 环境 `BUNDLE_VERSION` 优先；默认当天 `YYYY.MM.DD-1`。同一天重复构建默认版本相同。|
| 23–24 | RootFS 检查 | 缺 staging 就退出。|
| 25–26 | 密钥检查 | cert/key 必须成对存在；由 rootfs part 首次生成。|
| 27–28 | RAUC CLI 检查 | 需 builder image 已安装 rauc。|
| 30 | 删除旧 staging | 使用 `rm -rf`，目标固定为 state/bundle。|
| 31 | 创建空 staging | 准备 manifest 和 tar。|
| 33 | 打包注释 | bundle 内装 RootFS tar。RAUC 会结合 `rootfs.tar` 扩展名与目标 slot 的 `type=ext4` 选择 tar→ext4 安装处理；[RAUC 1.12 Reference](https://rauc.readthedocs.io/en/v1.12/reference.html#image-sections) 将 `*.tar*` 列为支持的 archive image 类型。|
| 34 | 日志 | 强调 owner/xattr。|
| 35–36 | tar | `--numeric-owner` 避免用户名映射；保留 xattr/ACL；从 RootFS 根归档 `.`。没有压缩，RAUC bundle 外层负责封装。|
| 38–48 | 写 manifest | update compatible/version；plain bundle；一个 `image.rootfs` 指向 rootfs.tar。compatible 必须与目标 `/etc/rauc/system.conf` 一致。|
| 50 | 日志 | 显示输出和版本。|
| 51 | 删除旧 bundle | 防止签名失败后留下旧文件。|
| 52 | `rauc bundle` | 使用证书和私钥对 staging 目录打包签名。私钥无口令，适合无人值守开发构建但需严格保护。|
| 54 | info 标题 | 开始自检 bundle 元数据/签名。|
| 55 | `rauc info` | 指定 cert 为 keyring 检查；`check=False` 意味 info 失败不会使 part 失败，这一点在发布流水线中可改为强校验。|
| 56 | `ls -lh` | 确保 bundle 路径存在并记录大小；若不存在会失败。|
| 57 | 历史 P5 标记 | 当前命令名是 rauc。|
| 58–66 | 目标板操作说明 | 拷包后 `rauc install` 写 inactive slot，并通过 U-Boot env 调整优先级/剩余尝试；成功要 mark-good，连续失败则回滚；给出状态检查命令。|
| 67 | 结束 print | 多行提示字符串闭合。|

---

## 18. 两个直接影响构建结果的“非脚本”输入

### 18.1 `config.toml`

`build/lib.py` 在导入时读取它。各段消费者如下：

| 配置段 | 主要消费者 | 决定什么 |
|---|---|---|
| `[board]` | bootloader、uboot、kernel、rootfs、image | 架构、工具链、板级 defconfig、DTB、RAUC compatible |
| `[uboot]` | uboot | 上游仓库与版本 |
| `[tfa]` | bootloader | BL31 源码版本或 rkbin 回退 |
| `[rkbin]` | bootloader | DDR/BL31 blob 仓库、ref、glob |
| `[kernel]` | kernel | Linux stable ref 和 defconfig |
| `[rootfs]` | rootfs | Ubuntu suite、mirror、components、hostname、user |
| `[storage]` | uboot、rootfs、image | bootloader/env raw offset、env 大小、首分区起点 |
| `[partition]` | image | A/B 每槽容量 |
| `[image]` | image | raw/xz 名称和总容量 |

最危险的是“跨模块一致性参数”：

```text
ENV_OFFSET / ENV_SIZE
  ├─ U-Boot .config：固件从哪里读写 env
  ├─ image.py：env.img 被 dd 到哪里
  └─ /etc/fw_env.config：Linux/RAUC 从哪里读写 env

board/kernel_dtb/compatible
  ├─ U-Boot defconfig：板级初始化
  ├─ RootFS /boot DTB + env fdtfile：Linux 硬件描述
  └─ RAUC compatible：阻止跨板安装 bundle
```

三方任何一处不一致，都可能出现“U-Boot 能启动但 RAUC 读不到状态”“升级后仍启动旧槽”或“加载了错误 DTB”的隐蔽故障。

### 18.2 `uboot/env/uboot-env.txt`

image part 会去掉注释/空行、替换 `fdtfile`，再交给 `mkenvimage`：

| 行 | 变量/命令 | 作用 |
|---:|---|---|
| 1–7 | 注释 | 说明 env 落盘位置、RAUC 管理变量和 A/B 分区映射；不会进入二进制 env。|
| 9 | `baudrate=1500000` | U-Boot 串口波特率。|
| 10–11 | `fdtfile` | 源文件默认 Orange Pi 5 DTB，但 image part 按最终板型覆盖。|
| 12 | `mmcdev=0` | U-Boot 的 SD/MMC 设备号。|
| 13 | `console=ttyS2,...` | Linux kernel 串口 console 参数。|
| 14–16 | load addresses | kernel、DTB、ramdisk 在 DRAM 中的加载地址，彼此必须不重叠且适合板级内存布局。|
| 18–20 | BOOT_ORDER/LEFT | 初始优先 A，然后 B；每槽最多三次尝试。|
| 22 | `slot_boot` | 从当前 `slot_part` 的 ext4 `/boot` 加载 Image/DTB，设置串口、显示 console 和 root 分区，再用 `booti` 启动 ARM64 Image；`-` 表示无 initrd。|
| 24 | `ab_select` | 按 BOOT_ORDER 遍历；槽剩余次数大于 0 时先减一并 `saveenv`，再尝试启动；启动命令若返回表示失败，继续下一槽；都不可用则 reset。|
| 26 | `bootcmd` | U-Boot 自动启动时执行 A/B 选择器。|
| 27 | `bootdelay=1` | 给串口 1 秒打断自动启动。|

由于次数是在 `booti` 前保存，突然断电也会消耗一次尝试。`rauc-mark-good.service` 的职责是在系统确认健康后把当前槽恢复为可持续启动。

---

## 19. 命令用法、前置依赖和实际执行内容

### 19.1 推荐从项目根运行

```bash
cd /Users/kaijjian/work/orangepi

# 查看帮助和最终配置；不启动 Docker
uv run make.py --help
uv run make.py env
uv run make.py --board orangepi-5-pro env

# 全量构建；无参数也等价于 all
uv run make.py all
uv run make.py

# 单阶段或多个阶段；显式列表严格按给定顺序，不会自动补依赖
uv run make.py bootloader
uv run make.py bootloader uboot
uv run make.py kernel rootfs app image rauc

# 切 Orange Pi 5 Pro；参数可放前面或后面
uv run make.py --board orangepi-5-pro all
uv run make.py all --board=orangepi-5-pro

# 进入与自动构建相同的环境手工排查
uv run make.py shell

# 构建/运行 userspace 模拟，不模拟 RK3588 kernel 和硬件
uv run make.py sim build
uv run make.py sim shell
uv run make.py sim systemd
uv run make.py sim popup
```

### 19.2 part 的前置条件

脚本只检查直接需要的文件/目录，不会自动执行依赖：

| part | 需要先有 | 可单独重跑时的典型用途 |
|---|---|---|
| `bootloader` | 网络、git、编译器 | 升级 rkbin/TF-A 或切 BL31 来源 |
| `uboot` | `.cache/firmware/ddr.bin`、`bl31.elf` | 改 U-Boot config/env backend |
| `kernel` | 网络、git、内核工具链 | 改 Kconfig、DTB 或内核版本 |
| `rootfs` | kernel Image/modules/DTB、privileged、网络 | 改 Ubuntu 包、用户和系统配置 |
| `app` | `/state/rootfs`；有 requirements 时 privileged+网络 | 只更新应用而不重做 debootstrap |
| `image` | U-Boot outputs、RootFS、env 文本 | RootFS/app 改完后重新出首刷镜像 |
| `rauc` | RootFS、RAUC cert/key | RootFS/app 改完后重新出 OTA bundle |

常见增量工作流：

```bash
# 只改 app：复用 volume 内 RootFS，再重做首刷镜像和 OTA
uv run make.py app image rauc

# 只改 kernel：必须把新 modules/Image 注入 RootFS，再重新安装 app/出包
uv run make.py kernel rootfs app image rauc

# 只改 U-Boot 源码或配置：首刷镜像需重做；RAUC rootfs bundle通常不含 U-Boot
uv run make.py uboot image

# 只改 uboot-env.txt：无需重编 U-Boot，但要重做 image
uv run make.py image

# 只改 OTA 应用：若只发布 RAUC，不需要重新做首刷 image
uv run make.py app rauc
```

注意最后一例会让 `output/*.img.xz` 仍是旧应用，而 `.raucb` 是新应用；这可能是刻意的 OTA 工作流，也可能造成产物版本混淆。发布时应为产物记录构建版本和输入哈希。

### 19.3 输出检查命令

```bash
# Docker 架构；Apple Silicon 正常应为 linux/arm64
docker image inspect opi5-build --format '{{.Os}}/{{.Architecture}}'

# 编译产物
ls -lh .cache/firmware/
ls -lh output/idbloader.img output/u-boot.itb
ls -lh output/kernel/

# volume 中的 RootFS / raw image
docker run --rm -v opi5-state:/state opi5-build \
  du -sh /state/rootfs /state/image

# GPT
docker run --rm -v opi5-state:/state opi5-build \
  sgdisk -p /state/image/orangepi5-ab.img

# bundle 元数据和签名；项目根挂到 /work，证书和 bundle 都可见
docker run --rm \
  -v "$PWD:/work" \
  -w /work \
  opi5-build \
  rauc info --keyring=build/certs/ca.cert.pem output/orangepi5-update.raucb
```

---

## 20. 相关知识扩展与工程风险

### 20.1 原生编译、交叉编译和 QEMU 是三件事

- **原生 ARM64 编译**：ARM64 容器里的 `gcc` 生成 ARM64 并可直接运行构建期 ARM64 工具；Apple Silicon + Linux/arm64 Docker image 属于这一类。
- **交叉编译**：x86_64 进程运行 `aarch64-linux-gnu-gcc` 生成 ARM64 目标代码；适合 kernel/U-Boot/TF-A，但构建过程中若要运行刚生成的 ARM64 程序仍需额外处理。
- **QEMU user emulation**：在 x86_64 kernel 上解释执行 ARM64 用户态 ELF；debootstrap 第二阶段/chroot 常依赖 `qemu-aarch64-static + binfmt_misc`。

Dockerfile 虽安装交叉编译器和 QEMU，但 `config.toml` 默认 `cross_compile=""`，rootfs 代码也按 native 路径写。要在 x86_64 主机完整构建，至少应确认：builder platform、`CROSS_COMPILE=aarch64-linux-gnu-`、binfmt 注册状态，以及 chroot 内 ARM64 命令能否执行。

### 20.2 BootROM、TPL、SPL、BL31、U-Boot、Linux 的边界

```text
RK3588S BootROM（芯片内）
  → TPL / DDR blob：初始化 DRAM
  → SPL：初始化更多硬件并装载下一阶段
  → BL31 / TF-A：EL3 secure monitor、PSCI
  → U-Boot proper：选择 A/B 槽、读 ext4、加载 Image+DTB
  → Linux Image：启动内核
  → PID 1 systemd：挂载文件系统、网络、应用、RAUC mark-good
```

`idbloader.img` 通常包含 TPL+SPL；`u-boot.itb` 是 FIT 容器，组合 U-Boot proper、BL31 和相关 DTB/元数据。目标 SoC BootROM 对 raw offset 有约定，所以这些对象位于 GPT 分区之前，而不是普通文件系统文件。

### 20.3 DTB 不是驱动

DTB 描述板上有哪些设备、地址、中断、时钟、GPIO、供电和连接关系；驱动代码在 kernel 中。只有 DTB 没驱动，设备不能工作；只有驱动但 DTB 没有/状态 disabled，驱动也通常不会 probe。本项目同时选择板级 DTB并开启 RK3588 HDMI 相关 Kconfig，就是同时满足“描述”和“实现”。

### 20.4 A/B 更新为何需要三处协作

1. GPT 提供 `rootfs_a`、`rootfs_b` 两个槽。
2. U-Boot env 决定启动顺序和每槽尝试次数。
3. RAUC 在 Linux 中写 inactive slot、修改 env，并验证签名/compatible。

这不是仅靠 RAUC 包就能成立的功能。若 U-Boot 没有持久 env、Linux 的 `fw_env.config` 偏移错误，或 system.conf slot label 不一致，升级可能写成功但无法切槽/回滚。

### 20.5 可复现性和供应链

当前会随时间变化的输入至少包括：

- `ubuntu:24.04` 镜像 tag 下的 digest 和 apt 仓库快照；
- Dockerfile 中 `ghcr.io/astral-sh/uv:latest`；
- rootfs 中从 GitHub `releases/latest` 下载的 uv；
- `rkbin.ref = master`；
- 未锁版本的 `flask`、`waitress`；
- 默认按当天生成但不唯一递增的 RAUC bundle version。

面向生产建议：固定 container digest、Git commit、uv 版本和 checksum；锁 Python 依赖；保存 source/config lock 清单；用离线 HSM/密钥服务签名；把开发 CA 与生产 CA 完全隔离。

### 20.6 权限与秘密

- `--privileged` 让容器拥有非常高的 Linux VM/宿主能力，同时 `/work` 是可写源码目录；只执行可信构建代码。
- 默认用户/root 密码硬编码且会显示在日志；生产应改为锁定密码、注入 SSH key 或首次启动安全配网。
- `build/certs/ca.key.pem` 是 OTA 信任根私钥。泄露后攻击者可签名恶意 RootFS。开发密钥也不应提交到公共仓库；生产私钥不应常驻开发机或最终镜像。
- otaweb 服务如果以 root 启动且暴露网络，上传接口等价于远程触发系统升级。RAUC 签名是重要防线，但仍需认证、TLS、限流、审计和安全的临时文件策略。

### 20.7 当前代码值得留意的实现细节

1. `make.py flash` 的镜像名、`rauc.py` 的 bundle 名是硬编码，未完全跟随 `config.toml`/board。
2. builder image 只在“不存在”时自动构建；Dockerfile 更新不会自动触发重建。
3. `clean volume/images/all` 忽略 Docker 删除失败，却仍打印成功消息。
4. `lib.run(str)` 没显式启用 `pipefail`；pipeline 左侧失败有可能被右侧成功掩盖。
5. RootFS 下载 `latest` uv 且不验 checksum；Python requirements 未锁版本。
6. `rauc info` 用 `check=False`，验签/解析失败不阻止 part 完成。
7. 自动 `mark-good` 只证明系统走到 multi-user/RAUC service，不证明业务应用、网络或关键硬件健康。
8. 5 Pro 的 SD/eMMC 枚举需要实机确认：U-Boot `mmcdev`、`SYS_MMC_ENV_DEV`、Linux `/dev/mmcblk0` 三者不能凭板名推断。
9. `all` 是稳定顺序；显式多个 part 则完全尊重用户顺序，不会排序或补前置。
10. `/opt/opi5-venv` 随 `--rm` 容器消失，但它只承载构建脚本自身的空依赖环境；目标应用 venv 位于 `/state/rootfs/opt/<app>/venv`，会进入镜像。
11. `app.py` 给 chroot 准备 DNS 时会对 RootFS 中的绝对 `resolv.conf` symlink 直接 `copyfile` 并吞掉异常，可能导致 `uv pip install` 无法解析 PyPI；手工流程已有正确的“删 symlink → 复制 → 安装后恢复”顺序，Python 实现尚未同步。

---

## 21. 入口直接关联的其他文件

### 21.0 `build/__init__.py`（1–8）

这 8 行全是 package docstring：第 1 行声明 `build` 是 Orange Pi 5 Python 构建系统；第 3–7 行列出 `lib.py`、`orchestrator.py`、`parts/*.py` 与主机入口 `../make.py` 的职责及其旧 Shell 对应物；第 8 行结束字符串。文件没有运行语句，但它把目录明确标记为 Python package，并为 `from build import lib`、`importlib.import_module("build.parts.kernel")` 提供包语义和模块说明。

### 21.1 `build/parts/__init__.py`（1–5）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 1–5 | package docstring | 让 `build.parts` 成为传统 Python package，并说明每个阶段模块提供 `main()`。其中第 3–4 行声称未迁移 part 会由 orchestrator 回退 legacy shell，但当前 `orchestrator.py` 已没有这种回退实现，且七个 part 都已 Python 化；这两行属于迁移期遗留说明，应以当前 orchestrator 代码为准。|

文件没有导入或执行语句；导入 `build.parts.kernel` 时，它只提供包边界。

### 21.2 `build/docker/Dockerfile` 逐行解释（1–42）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 1–3 | 文件头注释 | 目标是 Orange Pi 5/RK3588S 的 ARM64 构建环境；Apple Silicon 默认 linux/arm64 时可原生构建。Dockerfile 自身没有强制 `--platform=linux/arm64`，所以实际平台仍由 builder/`DOCKER_DEFAULT_PLATFORM` 决定。|
| 4 | `FROM ubuntu:24.04` | 选择 Ubuntu 24.04 构建工具根文件系统。tag 会随官方更新；严格可复现可固定 digest。|
| 6 | `DEBIAN_FRONTEND=noninteractive` | apt 不弹配置问答。它是 `ENV`，运行容器时也保留。|
| 8 | 第一条 `RUN apt-get...` | 更新索引并安装下列工具；`--no-install-recommends` 减少非必要包。|
| 9–10 | build basics 注释/首批包 | `build-essential/gcc/g++/make` 编译 C/C++；`bc/bison/flex/libssl-dev` 是 kernel/U-Boot 常见生成器与加密依赖。部分包与 build-essential 重复，但显式可读。|
| 11 | 通用工具 | Git/HTTP 下载、证书、xz/cpio、rsync、内核模块工具。|
| 12–15 | DT/U-Boot/TF-A 依赖 | `dtc` 编译设备树；swig/Python/pyelftools 支撑 U-Boot binman 等；uuid、GnuTLS、pkg-config 提供开发库检测。|
| 16–17 | 交叉工具链 | 安装 `aarch64-linux-gnu-*`，供 x86_64 builder 交叉编译。原生 ARM64 默认 prefix 为空，不使用它。|
| 18–19 | debootstrap/QEMU | 生成目标 RootFS；qemu-user-static/binfmt 是 foreign-arch 回退基础，但仍需 host/container 正确注册 binfmt。|
| 20–21 | 镜像装配工具 | GPT/MBR、FAT/ext4、mtools、device mapper、udev、fakeroot、sudo 等。当前 image.py 不使用 loop/kpartx，但工具保留给排查/扩展。|
| 22–23 | OTA/刷写工具 | RAUC、SquashFS、bmap；当前 RAUC bundle 格式 plain rootfs tar，没有直接调用 mksquashfs。|
| 24 | 清 apt lists | 同一层删除索引以减小镜像；以后容器内 apt install 前需重新 update。|
| 26–27 | keyring 注释 | keyring 让 debootstrap 验证 Ubuntu Release 签名；单独层便于独立缓存。|
| 28–30 | 安装 keyring/gnupg | 再次 apt update，装 Ubuntu archive keyring 与 GPG，再清索引。|
| 32–35 | uv 注释 | 解释 `uv run make.py`、容器本地 venv、只用系统 Python。|
| 36 | external-image `COPY` | 从 `ghcr.io/astral-sh/uv:latest` 复制 `/uv`、`/uvx` 到 PATH；不是本地 build context 文件。`latest` 未固定版本。多架构镜像会按本次 build platform 选二进制。|
| 37 | `UV_PROJECT_ENVIRONMENT` | 把构建入口 venv 放 `/opt/opi5-venv`，避免 `/work/.venv` 落在 macOS virtiofs。|
| 38 | `UV_PYTHON_PREFERENCE` | 优先/限制使用系统 Python，而不是 uv 管理下载的 Python。|
| 39 | `UV_PYTHON_DOWNLOADS=never` | 禁止自动下载 Python；系统必须已有满足 `>=3.11` 的 python3。|
| 41 | `WORKDIR /work` | 默认工作目录；运行命令又显式 `-w /work`，二者一致。|
| 42 | `CMD ["/bin/bash"]` | 未给容器 command 时启动 Bash。自动构建和 shell 都显式传 command，因此会覆盖它。JSON exec form 不经过 shell。|

构建命令：

```bash
docker build -t opi5-build ./build/docker
```

`./build/docker` 是 build context 且当前只有 Dockerfile；项目源码没有 bake 进镜像，而是在运行时 bind mount。修改 Python/应用源码无需重建 builder image，修改 Dockerfile 或工具版本则需要重新 `docker build`。

### 21.3 `build/sim.py` 逐行解释：为什么它不属于固件编译

#### 文件头和常量（1–20）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 1–5 | docstring | 从已构建 RootFS 制作 `rk3588-sim` 镜像，并提供 shell/systemd/popup；明确它只模拟应用/userspace，不模拟目标 kernel/硬件。|
| 6 | future annotations | 延迟注解。|
| 8–11 | 导入 | 环境、shell quoting、Docker/osascript 子进程、命令探测。|
| 13 | lib | 获取仓库路径和 output。|
| 15 | `BUILDER` | 导出 RootFS/解 bundle 时使用 opi5-build 工具镜像。|
| 16 | `VOLUME` | RootFS 默认来源 `opi5-state`。|
| 17 | `IMAGE` | 最终模拟镜像 tag。|
| 18 | `NAME` | 模拟容器固定名字，便于 exec/log/replace。|
| 19 | `SIMDIR` | 模拟专用 Dockerfile 目录。|
| 20 | `_NULL` | 丢弃无关子进程输出的短名。|

#### 通用检查与导入 RootFS（23–48）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 23–25 | `_die()` | 普通 print 后退出 1；没有复用彩色 `lib.die`。|
| 28–30 | `_has_image()` | 静默 `docker image inspect` 判断镜像。|
| 33–35 | `_has_volume()` | 静默判断 named volume。|
| 38–39 | `_import_base()` | 把“能向 stdout 输出 RootFS tar”的任意命令接到 `docker import`。|
| 40 | producer Popen | stdout 设 PIPE；可能是 `docker run ... tar`。|
| 41–42 | consumer Popen | `docker import -` 从 stdin 创建 `rk3588-sim:base`，并用 `-c` 写默认 CMD `/bin/bash`。`docker import` 只导入文件系统快照，不保留原镜像 history/config。|
| 43 | 关闭父进程 pipe fd | 让下游/上游退出时 EOF 和 SIGPIPE 传播正确，避免句柄泄漏。|
| 44–45 | 等待双方 | 先 communicate import，再 wait producer。这里不捕获输出。|
| 46–47 | 任一失败即退出 | 检查两个 returncode；不会留下“成功”提示。可能已留下不完整/旧 tag，需用 image inspect 验证。|

#### 构建模拟镜像（50–79）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 50–51 | `build_sim(src="volume")` | 两层构建：先 import 精确 RootFS 为 base，再用 Dockerfile 施加容器适配。|
| 52–53 | builder 检查 | 不自动构建 builder，和 `make.py` 的 part/shell 行为不同。|
| 55–60 | volume 来源 | 检查 volume 后启动一次性 builder，把 `/state/rootfs` 用 numeric owner/xattrs 打成 tar 流。没有 `--privileged`，只读文件树不需要。|
| 61–70 | bundle 来源 | 固定读取 output bundle；临时目录中用 `unsquashfs` 展开 `.raucb`，再 stdout 输出内含 `rootfs.tar`，通过同一个 import pipeline。脚本假定当前 RAUC bundle 外层可被 unsquashfs 处理。|
| 71–72 | 非法来源 | 只接受 volume 或 bundle。|
| 74 | tweaks 日志 | 下一层解决 systemd/硬件服务在 Docker 里不适用的问题。|
| 75 | `docker build` | 以 `rk3588_docker_simulation/Dockerfile` 从 base 构建 latest。|
| 76–79 | 完成与提示 | 列出模拟镜像并给 shell/systemd 命令。|

#### macOS 日志弹窗（82–108）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 82–83 | `open_log_popup()` | 尝试打开 macOS Terminal 追踪指定容器日志。|
| 84–87 | osascript 检查 | 非 macOS 跳过，并给手工 journalctl 命令。|
| 88–93 | `follow` shell | 等容器出现；若检测到 systemd，执行 `journalctl -b -f -n 1000`，否则 `docker logs -f`。容器名来自内部常量，shell 拼接风险有限。|
| 94–103 | AppleScript | 激活 Terminal、执行 follow 命令、调整窗口位置和尺寸；失败不会影响模拟容器。|
| 104–108 | 执行和结果 | 把 AppleScript 通过 stdin 交给 osascript，静默输出，根据返回码提示。|

#### 运行模拟容器（111–145）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 111–113 | `run_sim()` 与镜像检查 | 没有 latest 就要求先 build。|
| 114 | popup 开关 | 环境 `POPUP` 默认 `1`；设 `0` 可禁用。|
| 115 | 额外挂载参数 | 初始为空。|
| 116–118 | `APP_DIR` | 可把主机开发目录挂到 `/opt/app` 做快速迭代；路径未规范化，交给 Docker 处理。|
| 120 | systemd 模式分支 | 同时接受内部/兼容形式。|
| 121 | 删除同名旧容器 | `docker rm -f`，输出和错误丢弃。这是有意的破坏性替换。|
| 122 | 启动提示 | 固定容器名。|
| 123–127 | detached systemd container | privileged、host cgroup namespace、tmpfs `/run`、挂宿主 cgroup，命令 `/sbin/init`；这些是让 systemd 在 Docker 中工作的典型设置，但权限很高，且 Docker Desktop 与 Linux 行为可能不同。|
| 128–129 | 可选弹窗 | 启动后打开 journal/log follow。|
| 130–132 | 运维提示 | exec、logs、stop 三条命令。systemd 日志主要在 journal，`docker logs` 未必包含全部 unit 输出。|
| 133–138 | popup 子命令 | 读取运行容器名，目标不在列表就报错，否则只开新弹窗。|
| 139 | 默认 shell 分支 | 未识别为 systemd/popup 的 mode 在内部函数层都会进 shell；外层 dispatcher 已限制用户输入。|
| 140 | 删除同名容器 | 避免 name conflict。|
| 141–142 | 提前开 popup | 弹窗会轮询等待随后创建的容器。|
| 143 | shell 提示 | 交互容器退出即删除。|
| 144–145 | `os.execvp docker run` | Python 被交互 Docker CLI 替换；不 privileged、不挂 cgroup，适合检查用户空间文件和手工运行 app。|

#### 子命令分发（148–165）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 148–149 | `sim(argv)` | 接受 `make.py sim` 后的参数。|
| 150–151 | Dockerfile 检查 | 模拟目录缺失就退出。|
| 152 | 默认子命令 | 无参数为 `shell`。|
| 153–155 | build | 第二参数选 volume/bundle，缺省 volume；构建完成立即 return，不自动运行。|
| 156–157 | 自动建 latest | shell/systemd/popup 请求时，若模拟镜像不存在则从 volume 构建。若 volume 也不存在会报错。|
| 158–159 | shell | 调交互 shell。|
| 160–161 | systemd | 调完整 init 模式。|
| 162–163 | popup | 只附加日志窗口。|
| 164–165 | 非法子命令 | 打印允许值并退出。|

模拟验证能覆盖：目标 RootFS 的库/路径、Python venv、systemd unit、应用启动和一部分网络行为。它不能覆盖：RK3588 驱动、DTB、HDMI、真实 MMC/GPT、U-Boot A/B 启动、RAUC 对真实 slot 的写入和断电回滚。

### 21.4 `rk3588_docker_simulation/Dockerfile` 逐行解释（1–27）

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 1–7 | 注释 | base 是主流水线 RootFS 的文件级快照；Docker 共享 host kernel，所以只模拟 userspace。Apple Silicon 可原生运行 ARM64 userspace。|
| 8 | `FROM rk3588-sim:base` | 使用 `docker import` 产生的 base。它不是 registry image。|
| 10 | `RUN set -eux` | `-e` 失败停、`-u` 未定义变量报错、`-x` 打印命令；后续反斜杠是一条 shell layer。|
| 11–13 | 移除 getty symlink | 容器没有真实串口/VT，删除 ttyS2/tty1 的 enable 链接；`rm -f` 幂等。|
| 14 | 删除 data fstab | 容器没有 by-partlabel/data，避免 systemd 尝试 mount。sed 使用 `#` 作正则 delimiter，匹配含 `by-partlabel/data` 的行。|
| 15–19 | mask units | 对硬件/host 管理的网络、DNS、RAUC、console unit 创建 `/dev/null` symlink；systemd mask 比 disable 更强，防止依赖拉起。|
| 20–23 | DNS/凭据注释 | Docker run 会把自己的 resolv.conf 挂进去；用户密码沿用 RootFS，保持 userspace 一致。|
| 24 | `true` | 让前面的注释/循环后命令链有明确成功结尾。|
| 25 | `ENV container=docker` | 告诉 systemd/程序当前在容器中。|
| 26 | `STOPSIGNAL SIGRTMIN+3` | systemd 约定的干净关机信号。|
| 27 | 默认 Bash | shell 模式默认；systemd 模式运行命令显式覆盖为 `/sbin/init`。|

### 21.5 `pyproject.toml`（1–12）与 `uv run`

| 行 | 内容/作用 | 详细解释 |
|---:|---|---|
| 1–4 | `[project]` 元数据 | 项目名、版本、说明；不参与固件版本号和 RAUC bundle version。|
| 5 | `requires-python >=3.11` | 因源码使用 `tomllib` 和现代类型注解，builder 的 Ubuntu 24.04 Python 满足。|
| 6–8 | 空依赖 | 编排层只调用外部命令，Python 自身不依赖 PyPI 包；目标 otaweb 的 Flask/Waitress 是另一套 RootFS app 依赖。|
| 10–12 | `[tool.uv] package=false` | 告诉 uv 这是脚本型应用，不要尝试把仓库 build/install 成 Python package。|

因此 `uv run make.py` 的主要价值是固定 Python 启动方式和项目环境，而不是安装大量构建依赖；真正的编译工具都来自 Dockerfile 的 apt 包。

---

*逐行附录更新于 2026-07-21；解释以当日工作树中的 Python 构建实现为准。修改脚本后应重新核对行号、硬编码产物名和跨模块存储参数。*
