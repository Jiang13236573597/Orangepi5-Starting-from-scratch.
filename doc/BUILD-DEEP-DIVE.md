# Orange Pi 5 (RK3588S) 构建 —— 代码级详解

> 这是 [IMAGE-BUILD-STUDY.md](IMAGE-BUILD-STUDY.md) 的**深入版**，逐个部分讲清楚：**源码在哪、用什么命令编译、产出哪些中间文件/对象、每块干什么用**。内容以当前 [config.toml](../config.toml) 和 [build/parts/](../build/parts/) 为准；`.cache/` 只是本地检出/编译缓存，可能落后于配置，不能反过来作为当前版本真源。
>
> 先分清两类：
> - **真编译（compile）**：`bootloader`(TF-A) / `uboot` / `kernel` —— 跑 `gcc/ld/objcopy`，有源码到二进制的过程。
> - **组装/打包（assemble）**：`rootfs`(debootstrap) / `app` / `image` / `rauc` —— 主要是装包、造文件系统、拼镜像、签名，几乎不“编译”。

---

## 1. bootloader —— 怎么编译、编译了什么

代码：[../build/parts/bootloader.py](../build/parts/bootloader.py)。它产出两块 U-Boot 之前的固件：**DDR TPL（闭源 blob，不编译）** + **BL31（TF-A，源码编译）**。

### 1.1 DDR 初始化 TPL（`ddr.bin`）—— 不编译，只挑选

```bash
DDR_BIN="$(ls $RKBIN/bin/rk35/rk3588_ddr_lp4_2112MHz_lp5_2400MHz_v*.bin | sort -V | tail -1)"
cp "$DDR_BIN" .cache/firmware/ddr.bin
```
- 来自 `rockchip-linux/rkbin` 仓库的**预编译闭源 blob**（Rockchip 不开放 DDR 初始化源码）。
- 作用：BootROM 之后第一个跑，**初始化 LPDDR4X 控制器/PHY**，把 DRAM 拉起来。是**唯一必须的闭源件**。
- 当前 glob 会在 `rkbin.ref` 对应源码中选版本号最高的 `v*.bin`，并排除文件名不同的 `eyescan` 调试变体；具体版本随 rkbin 的 `master` 更新。

### 1.2 BL31（`bl31.elf`）—— 主线 TF-A 源码编译

```bash
make -C .cache/arm-trusted-firmware -j PLAT=rk3588 bl31
# 产物: build/rk3588/release/bl31/bl31.elf
```

**源码在哪**：`.cache/arm-trusted-firmware/plat/rockchip/`
- `rk3588/`：SoC 专属 —— `platform.mk`、`rk3588_def.h`、`drivers/`、`plat_sip_calls.c`
- `common/`：Rockchip 通用 —— `bl31_plat_setup.c`、`plat_pm.c`(电源)、`plat_topology.c`(CPU 拓扑)、`params_setup.c`、`pmusram/`、`aarch64/`

**编译了哪些源（`BL31_SOURCES`，见 `plat/rockchip/rk3588/platform.mk`）**：

| 源 | 作用 |
|---|---|
| `drivers/arm/gic/v3/*` (GIC-600) | GICv3 中断控制器初始化 |
| `drivers/scmi-msg/{base,clock,reset_domain,smt,entry}.c` | **SCMI 服务端**：内核通过 SCMI 请求时钟/复位/电源 |
| `lib/cpus/aarch64/cortex_a55.S` + `cortex_a76.S` | RK3588 是 **4×A55 + 4×A76** big.LITTLE，各自的 errata/电源序列 |
| `drivers/ti/uart/aarch64/16550_console.S` | crash console（串口） |
| `plat/common/plat_psci_common.c` + `common/plat_pm.c` | **PSCI**：CPU 上下电/idle、系统 reset/poweroff |
| `xlat_tables_v2` + `libfdt` | MMU 页表 + 解析设备树参数 |

**产出对象**（`build/rk3588/release/bl31/`）：`bl31_entrypoint.o`、`bl31_main.o`、`bl31_context_mgmt.o`、`bl31_traps.o`、`bl31_plat_setup.o` → 链接成 **`bl31.elf`**（+ `bl31.map`/`bl31.dump`）。`DISABLE_BIN_GENERATION=1` 所以只出 `.elf`（U-Boot 会从 ELF 段自己打包）。

**BL31 是什么/干什么**：运行在 **EL3（最高特权）的常驻固件（secure monitor）**。开机由 U-Boot SPL 加载启动，之后一直驻留内存，给内核提供 **PSCI（SMC 调用做 CPU 热插拔/休眠/复位）** 和 **SCMI（时钟/复位/电源域）**。没有它内核起不来。

> 重复执行时若 make 显示 `Nothing to be done for 'bl31'`，表示 `.cache` 中对象仍有效；全新构建会看到大量 `CC/AS/LD`。

---

## 2. u-boot —— 怎么编译、编译了哪些模块、干什么

代码：[../build/parts/uboot.py](../build/parts/uboot.py)。RK3588 是**三段式**引导，U-Boot 负责其中 SPL + proper，并把三段打包落盘。

### 2.1 三段模型

```mermaid
flowchart LR
    BROM["BootROM BL1"] --> TPL["TPL = ddr.bin (rkbin)"]
    TPL --> SPL["SPL (U-Boot 编译, BL2)"]
    SPL -->|"SPL_ATF 加载 FIT"| ITB["u-boot.itb (FIT)"]
    ITB --> BL31["BL31 (TF-A, EL3)"]
    BL31 --> UB["U-Boot proper (BL33, EL2)"]
    UB --> K["读 env → booti 内核"]
```

- **TPL** 不由 U-Boot 编译，用 rkbin 的 `ddr.bin` 顶替（`ROCKCHIP_TPL=ddr.bin`）。
- **SPL** 由 U-Boot 编译（下面），负责从 SD 读 `u-boot.itb` 这个 FIT，并**跳进 BL31**。
- **u-boot.itb** = FIT 镜像，内含 **BL31 + U-Boot proper(BL33) + DTB**。

### 2.2 编译流程（三步）

```bash
# ① 板配置
make orangepi-5-rk3588s_defconfig
# ② 用 scripts/config 改成 env 存 MMC（RAUC 要 saveenv 持久化 A/B 状态）
ubcfg -d ENV_IS_NOWHERE -e ENV_IS_IN_MMC
ubcfg --set-val ENV_OFFSET 0xE00000 ; ubcfg --set-val ENV_SIZE 0x8000
ubcfg --set-val SYS_MMC_ENV_DEV 0
ubcfg -e CMD_EXT4 -e FS_EXT4 -e CMD_SETEXPR -e CMD_SAVEENV
make olddefconfig
# ③ 编译，喂入 BL31 与 TPL
make -j BL31=.cache/firmware/bl31.elf ROCKCHIP_TPL=.cache/firmware/ddr.bin
```

**关键 `.config` 项**（实测，[../build/parts/uboot.py](../build/parts/uboot.py) + defconfig）：

| 符号 | 值 | 作用 |
|---|---|---|
| `CONFIG_ROCKCHIP_RK3588` / `SYS_SOC="rk3588"` | y | SoC 选型 |
| `CONFIG_TARGET_EVB_RK3588` | y | Orange Pi 5 复用通用 EVB target |
| `CONFIG_DEFAULT_DEVICE_TREE` | `rockchip/rk3588s-orangepi-5` | U-Boot 自己用的板级 DTB |
| `CONFIG_SPL` / `SPL_FIT` / `SPL_LOAD_FIT` | y | 启用 SPL 并让它加载 FIT(u-boot.itb) |
| `CONFIG_SPL_ATF` | y | **SPL 启动 ATF/BL31**（三段式核心开关） |
| `CONFIG_SPL_OF_CONTROL`/`OF_LIVE` | y | SPL 用设备树驱动模型 |
| `CONFIG_ENV_IS_IN_MMC` + `ENV_OFFSET=0xE00000` + `ENV_SIZE=0x8000` + `SYS_MMC_ENV_DEV=0` | | env 存 SD 的 14 MiB 处 |
| `CONFIG_ROCKCHIP_SPI_IMAGE` | y | 顺带出 SPI 版（`idbloader-spi.img`） |

### 2.3 编译了哪些“模块”（SPL 的典型对象）

SPL 是精简版 U-Boot，只编进启动必需驱动：

| 对象 | 用途 |
|---|---|
| `spl/common/spl/spl_atf.o` | **加载并跳转 BL31**（SPL_ATF） |
| `spl/common/spl/spl_fit.o` + `boot/image-fit*.o` | 解析 `u-boot.itb`(FIT) |
| `spl/common/spl/spl_mmc.o` + `drivers/mmc/rockchip_dw_mmc.o`+`dw_mmc.o` | 从 SD 读镜像 |
| `spl/lib/rsa/rsa-verify.o` + `boot/image-sig.o` | FIT 签名校验（`SPL_FIT_SIGNATURE`） |
| `drivers/serial/ns16550.o` | 串口 |
| `LD spl/u-boot-spl` → `OBJCOPY u-boot-spl-nodtb.bin` → `spl/u-boot-spl.bin`(120 KB) | 链接成 SPL |

主 U-Boot 侧：`MKIMAGE u-boot.img/u-boot-dtb.img`（proper），最后 **`BINMAN .binman_stamp`** 把各段拼成最终镜像。

### 2.4 产物（怎么落盘）

`BINMAN`（binman，用板 DTS 里的 `binman` 节点描述而非老式 `.its`）组装出：

| 产物 | 内容 | 落盘 |
|---|---|---|
| `output/idbloader.img` | **TPL(ddr.bin) + SPL**（rockchip rksd 格式，含 `RKNS` 魔数） | sector 64 |
| `output/u-boot.itb` | **FIT：BL31 + u-boot-nodtb(BL33) + dtb** | sector 16384 |

> 日志有一条提示：`simple-bin ... missing optional external blobs ... tee-os` —— 即没提供 **OP-TEE(BL32)**，属可选，缺了仍可正常启动。

---

## 3. kernel —— 怎么编译、编译了哪些配置项

代码：[../build/parts/kernel.py](../build/parts/kernel.py)。当前 [config.toml](../config.toml) 固定 **v6.15**；实际 release 写入 `output/kernel/kernel-release.txt`。

### 3.1 编译流程

```bash
fetch_git $KERNEL_REPO v6.15 .cache/linux        # 浅克隆
make ARCH=arm64 defconfig                        # ① 通用 arm64 基线配置
# ② 两段 scripts/config 叠加（见下），再 olddefconfig 收敛依赖
make -j Image dtbs modules                       # ③ 内核镜像 + 全部 DTB + 模块
make INSTALL_MOD_PATH=staging modules_install    # ④ 装模块树 + depmod
```

### 3.2 叠加了哪些配置项（两段 fragment）

**a) rootfs/RAUC 需要**（[../build/parts/kernel.py](../build/parts/kernel.py)）：

| 符号 | 请求值 | 为什么 |
|---|---|---|
| `EXT4_FS` | y | 根分区 ext4 |
| `SQUASHFS`(+`_XZ`+`_ZSTD`) | y | RAUC bundle / 只读镜像 |
| `OVERLAY_FS` | y | 叠加文件系统 |
| `BLK_DEV_LOOP` | y | loop 挂载 |
| `CONFIGFS_FS` | y | 运行时配置 |

**b) RK3588 HDMI 显示**（本仓库为点亮屏幕新增）：

| 符号 | 请求值 | 角色 |
|---|---|---|
| `DRM_ROCKCHIP` | **m** → `rockchipdrm.ko` | Rockchip DRM/KMS 主驱动（含 VOP2） |
| `ROCKCHIP_VOP2` | y（编入上面的 .ko） | 显示控制器 VOP2 |
| `ROCKCHIP_DW_HDMI_QP` | y（编入 .ko） | RK3588 HDMI-QP 胶合层 |
| `DRM_DW_HDMI_QP` | **m** → `dw-hdmi-qp.ko` | Synopsys HDMI 2.1 QP 桥 |
| `PHY_ROCKCHIP_SAMSUNG_HDPTX` | **m** → `phy-rockchip-samsung-hdptx.ko` | HDMI/DP 组合 PHY |
| `DRM_FBDEV_EMULATION` | y | 造 `/dev/fb0` → 屏幕出 console/登录 |

> `scripts/config` 的请求值仍会经过 `olddefconfig` 的依赖收敛；构建后应以 `.cache/linux/.config` 和 `output/kernel/modules.tar.gz` 为准。典型模块路径是 `drivers/gpu/drm/rockchip/rockchipdrm.ko`、`drivers/gpu/drm/bridge/synopsys/dw-hdmi-qp.ko`、`drivers/phy/rockchip/phy-rockchip-samsung-hdptx.ko`。

### 3.3 怎么编译出 Image（对象层面）

- `make Image`：先链接带符号的 `vmlinux`，再 `OBJCOPY` 得到 `arch/arm64/boot/Image`；arm64 `Image` 是非压缩裸镜像，U-Boot 用 `booti` 启动。
- `make dtbs`：编译**全部** arm64 DTB，随后只复制 `board.kernel_dtb` 指定的板级 DTB。
- `make modules`：`CC [M]` 生成 `.ko`；`modules_install` 安装模块和依赖表到 staging，再打成 `modules.tar.gz`。数量和体积应以本次构建为准。

### 3.4 产物

`output/kernel/{Image, rk3588s-orangepi-5.dtb, modules.tar.gz, kernel-release.txt}` —— 交给 rootfs 部分放进 `/boot` 与 `/lib/modules`。

---

## 4. 设备树（DTS）—— 在哪定义、怎么编译

### 4.1 源码位置与包含层次

全部在 `.cache/linux/arch/arm64/boot/dts/rockchip/`。默认 Orange Pi 5 在 v6.15 的包含链如下；选择 Pro 时入口文件改为 `rk3588s-orangepi-5-pro.dts`：

```mermaid
flowchart TD
    A["rk3588s-orangepi-5.dts<br/>model/compatible + vcc3v3_pcie20"] --> B["rk3588s-orangepi-5.dtsi<br/>板级使能: &hdmi0 &vop &vp0 hdmi0-con<br/>pmic(rk806) usb-c 音频 gmac sdmmc ..."]
    B --> C["rk3588s.dtsi<br/>RK3588S 变体"]
    C --> D["rk3588-base.dtsi<br/>SoC 核心: CPU/GIC/CRU<br/>vop/hdmi0/hdptxphy 等 IP 节点"]
    C --> E["rk3588-opp.dtsi<br/>CPU/GPU DVFS 频率电压表"]
    D --> F["rk3588-base-pinctrl.dtsi<br/>(base.dtsi 第2956行 include)"]
    A -.->|"dt-bindings 宏"| G["gpio/leds/pinctrl/vop2/usb-pd<br/>clock/power/reset/phy"]
```

**职责分层**（关键理解点）：
- `rk3588-base.dtsi`：**定义** SoC 内所有 IP 节点（含 `vop`、`vop_mmu`、`hdmi0`、`hdptxphy_hdmi0`），但很多 `status = "disabled"`。
- `rk3588s-orangepi-5.dtsi`：**板级使能** —— `&hdmi0{status="okay"}`、`&vop`、`&vp0` 连 `hdmi0`、加 `hdmi0-con` 连接器，以及 PMIC/USB-C/音频/网口/SD 卡等具体外设。这正是 v6.12→v6.13 让屏幕能亮的关键（v6.12 根本没有这些节点）。
- `rk3588s-orangepi-5.dts`：只放 `model`/`compatible` 和极少量板级差异。

### 4.2 怎么编译

`make dtbs` 的每个 `.dtb`：
1. **C 预处理器**展开 `#include`（把上面整条链 + `dt-bindings/*.h` 宏合并成一个大 `.dts`）。
2. **`DTC`**（device-tree compiler，容器里的 `device-tree-compiler` 包）把文本编译成 **扁平二进制 `.dtb`**（DTB/FDT，魔数 `d00dfeed`）。

只有 `config.toml` 的 `board.kernel_dtb` 指定项会被 [../build/parts/kernel.py](../build/parts/kernel.py) 拷进 `output/kernel/`：默认是 `rockchip/rk3588s-orangepi-5.dtb`，Pro 模式则是 `rockchip/rk3588s-orangepi-5-pro.dtb`。运行时 U-Boot 把选中的 DTB 加载到 `fdt_addr_r` 并传给内核（`booti ${kernel_addr_r} - ${fdt_addr_r}`）。

---

## 5. rootfs —— 在哪“编译”、做了什么

代码：[../build/parts/rootfs.py](../build/parts/rootfs.py)。**不编译代码**，而是用 `debootstrap` **装配一个 Ubuntu 24.04(noble) arm64 根文件系统**（需 root + `--privileged`）。

### 5.1 debootstrap 两阶段

```bash
debootstrap --arch=arm64 --variant=minbase \
  --keyring=/usr/share/keyrings/ubuntu-archive-keyring.gpg \
  --components=main,universe \
  --include=systemd-sysv,systemd-resolved,dbus,udev,kmod,iproute2,\
openssh-server,sudo,ca-certificates,curl,e2fsprogs,cloud-guest-utils,procps,\
nano,python3,libubootenv-tool,rauc,rauc-service \
  noble /state/rootfs http://mirrors.ustc.edu.cn/ubuntu-ports
```

- **阶段一**：从 USTC 的 Ubuntu ports 镜像**下载并解开** `.deb`（`minbase` = 最小基础集 + `--include` 追加）。镜像地址由 `rootfs.mirror` 控制。
- **阶段二**：在目标树里 `dpkg --configure` 配置这些包。因为构建容器本身是 **arm64**，第二阶段**原生执行、无需 qemu**。
- 之所以走 `ubuntu-ports` + `--components=main,universe`：目标是 arm64，且 `rauc`/`rauc-service`/`libubootenv-tool` 需要 universe。当前精简包清单不再预装 busybox、vim、htop、u-boot-tools、python3-venv 等工具。

### 5.2 装配完还做了什么（chroot 内 + 离线写文件）

1. 解开内核 `modules.tar.gz`、拷 `Image`+`dtb` 到 `/boot`。
2. 装 `uv`（二进制，给 app 建 venv 用）。
3. `openssl` **生成 RAUC 开发签名密钥** → `build/certs/{ca.cert.pem,ca.key.pem}`；写 `/etc/rauc/{system.conf,keyring.pem}`、`/etc/fw_env.config`。
4. 写 `fstab`/`hostname`、`grow-data.service`（首启扩容 data）、`rauc-mark-good.service`、networkd。
5. chroot：建用户、设密码、`systemctl enable ssh/networkd/串口 getty/...`、`depmod`。

**产物**：`/state/rootfs` 暂存树，交给 app / image / rauc；体积用 `du -sh /state/rootfs` 检查。

---

## 6. app / image / rauc —— 怎么“编译”、产出什么

### 6.1 app —— 装应用（基本不编译）

代码：[../build/parts/app.py](../build/parts/app.py)。遍历 `app/apps/<name>/`，按约定安装：

| 输入 | 动作 | 是否编译 |
|---|---|---|
| `bin/*` | `install -m755` → `/usr/local/bin/` | 否（放预编译二进制） |
| `*.service` | 拷到 `/etc/systemd/system/` + 软链 `multi-user.target.wants/` | 否 |
| `overlay/` | `cp -a` 叠加到 `/` | 否 |
| `requirements.txt` | chroot 内 `uv venv` + `uv pip install -r` | **可能编译**（pip 装轮子时可能编 C 扩展） |

实例：`otaweb` = Flask + waitress 的 OTA 网页升级器（[app.py](../app/apps/otaweb/overlay/opt/otaweb/app.py)），监听 `:10005`，上传**已签名** `.raucb` → 跑 `rauc install`（RAUC 用 `/etc/rauc/keyring.pem` 验签）。依赖 `flask`/`waitress`（[requirements.txt](../app/apps/otaweb/requirements.txt)）。

### 6.2 image —— 拼镜像（造文件系统 + dd，无编译）

代码：[../build/parts/image.py](../build/parts/image.py)。

| 步骤 | 命令 | 说明 |
|---|---|---|
| 造根分区 | `mke2fs -F -t ext4 -d /state/rootfs rootfs_a.ext4` | **离线**从暂存树造 ext4（`-d`），不挂载、不需要 loop |
| 编 env | `mkenvimage -s 0x8000` | 把 [uboot-env.txt](../uboot/env/uboot-env.txt)（去注释）**编成带 CRC 的二进制** env |
| 建 GPT | `sgdisk -n ...` | 三分区 `rootfs_a`/`rootfs_b`(空)/`data` |
| 写裸区 | `dd` idbloader@s64 / u-boot.itb@s16384 / env@14MiB | GPT 与分区 1 之间的保留区 |
| 写根分区 | `dd rootfs_a.ext4 → 分区1` | |
| 块映射/压缩 | `bmaptool create`（若可用）+ `xz -T0 -2` | → `output/orangepi5-ab.img.bmap` + `output/orangepi5-ab.img.xz` |

### 6.3 rauc —— 签名升级包（打包 + 签名，无编译）

代码：[../build/parts/rauc.py](../build/parts/rauc.py)。

```bash
tar --numeric-owner --xattrs --acls -C /state/rootfs -cf rootfs.tar .
cat > manifest.raucm   # [update] compatible=orangepi-5-rk3588s / [bundle] format=plain / [image.rootfs] filename=rootfs.tar
rauc bundle --cert=build/certs/ca.cert.pem --key=build/certs/ca.key.pem $BDIR orangepi5-update.raucb
```
- 把整个 rootfs 打成 `rootfs.tar` → 加 `manifest.raucm` → `rauc bundle` 生成 **CMS 签名的 `plain` 格式包**。
- 目标机 `rauc install` 时会**验签**（`/etc/rauc/keyring.pem`），只装本项目 CA 签的包，写进非活动 A/B 槽。
- **产物**：`output/orangepi5-update.raucb`；用 `rauc info --keyring=build/certs/ca.cert.pem ...` 验证签名、compatible 和版本。

---

## 7. 一页速查：源码 → 命令 → 产物

| 部分 | 源码/输入 | 核心命令 | 产物 | 编译? |
|---|---|---|---|---|
| bootloader | rkbin blob；`.cache/arm-trusted-firmware` | `make PLAT=rk3588 bl31` | `.cache/firmware/{ddr.bin,bl31.elf}` | BL31 是 |
| uboot | `.cache/u-boot` + 上一步固件 | `make defconfig`→`scripts/config`→`make BL31= ROCKCHIP_TPL=` | `output/{idbloader.img,u-boot.itb}` | 是 |
| kernel | `.cache/linux` (v6.15) | `make defconfig`+fragment→`make Image dtbs modules` | `output/kernel/{Image,dtb,modules.tar.gz}` | 是 |
| 设备树 | `dts/rockchip/*.dts(i)` | `make dtbs`（cpp + DTC） | `rk3588s-orangepi-5.dtb` | 是(DTC) |
| rootfs | USTC `ubuntu-ports` 的 `.deb` | `debootstrap ... noble` + chroot 配置 | `/state/rootfs` | 否(装包) |
| app | `app/apps/<name>/` | `install`/`cp` + `uv venv` | 写进 rootfs | 基本否 |
| image | rootfs + 固件 + env.txt | `mke2fs -d`/`mkenvimage`/`sgdisk`/`dd`/`bmaptool`/`xz` | `output/*.img.xz` (+ `.bmap`) | 否(组装) |
| rauc | rootfs + `build/certs` | `tar` + `rauc bundle --cert --key` | `output/*.raucb` | 否(签名) |

---

*更新于 2026-07-16；本文以当前 `config.toml` 和 `build/parts/*.py` 为准。*
