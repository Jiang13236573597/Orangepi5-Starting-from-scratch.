# RK3588 App 层 Docker 模拟（调试用）

把主构建流水线产出的 **rootfs（应用/用户态层）** 打包成 Docker 镜像并运行，用于**无硬件**快速调试
app 与服务。Apple Silicon 上 arm64 用户态**原生运行**（无 qemu）。

> 目录：`rk3588_docker_simulation/`
> 镜像：`rk3588-sim:base`（导入的原始 rootfs） / `rk3588-sim:latest`（叠加模拟调整）

---

## 1. 它模拟什么 / 不模拟什么

| | 范围 |
|---|---|
| ✅ 模拟 | 应用/用户态层：Ubuntu 系统、systemd 服务、`rauc`/`fw_printenv`/`busybox` 等工具、用户、内核模块树、配置文件 |
| ❌ 不模拟 | BootROM / U-Boot / 内核（Docker 共享**宿主内核**）、SD/eMMC 分区、串口、GPU/VPU 等硬件外设、A/B 真实切换 |

适用：调试 app 逻辑、systemd 服务、依赖、脚本、`rauc`/`fw_env` 命令行为。
不适用：bootloader/内核/驱动/真实 A/B 升级——这些仍需真机或主流程 Phase 6。

---

## 2. 前置条件

- 已构建好构建镜像 `opi5-build`（见 `rknn3588build.md` Phase 0）。
- 已产出 rootfs，二选一：
  - **命名卷** `opi5-state`（含 `/state/rootfs`，来自 Phase 3）— 默认源。
  - **RAUC 包** `output/orangepi5-update.raucb`（来自 Phase 5）— 备选源。

---

## 3. 工作原理

```mermaid
flowchart LR
    A["rootfs<br/>(opi5-state 卷 或 .raucb)"] -->|tar 流 + docker import| B["rk3588-sim:base"]
    B -->|docker build<br/>模拟调整层| C["rk3588-sim:latest"]
    C -->|run.sh| D1["shell 模式<br/>app 层调试"]
    C -->|run.sh --systemd| D2["systemd init<br/>服务全起"]
```

rootfs 通过 `docker import` **流式**导入（不进构建上下文，避免 600M+ 拷贝）。

---

## 4. 构建

```bash
# 默认：从命名卷 opi5-state 取 rootfs
./rk3588_docker_simulation/build.sh

# 备选：从 RAUC 包解出 rootfs.tar（unsquashfs）
./rk3588_docker_simulation/build.sh bundle
```

产物：
```
rk3588-sim:base     # 原始 rootfs（≈189MB content）
rk3588-sim:latest   # 叠加模拟调整后，供运行
```

---

## 5. 运行

```bash
# 1) 交互 shell —— 直接进入 app 层调试（默认）
./rk3588_docker_simulation/run.sh

# 2) 完整 systemd init —— 服务像真机一样启动（后台）
./rk3588_docker_simulation/run.sh --systemd

# 3) 挂载你的 app 源码进容器（/opt/app）
APP_DIR=/path/to/app ./rk3588_docker_simulation/run.sh
```

systemd 模式常用操作：
```bash
docker exec -it rk3588-sim bash      # 进入
docker logs -f rk3588-sim            # 看日志
docker rm -f rk3588-sim              # 停止并删除
```

> systemd 模式以 `--privileged --cgroupns=host` + 挂载 `/sys/fs/cgroup` 运行（在 cgroup v2 / colima 下启动 init 所需）。

### 启动时弹窗显示输出（macOS）

**shell 和 `--systemd` 两种模式启动时都会自动弹出一个小 Terminal 窗口**，实时显示容器在屏幕上的输出：

```bash
./rk3588_docker_simulation/run.sh                    # shell 模式：弹窗镜像 bash 会话输出
./rk3588_docker_simulation/run.sh --systemd          # systemd 模式：弹窗跟随 journal
POPUP=0 ./rk3588_docker_simulation/run.sh            # 启动但不弹窗
./rk3588_docker_simulation/run.sh --popup            # 给已运行的容器单独再开一个弹窗
```

- 弹窗会**先等待容器就绪**，再按 PID1 是否为 systemd 自动选择跟随方式：
  - systemd 模式 → `docker exec -it … journalctl -b -f`
  - shell 模式（PID1=bash）→ `docker logs -f`（镜像交互会话输出）
- 通过 macOS `osascript` 打开 Terminal.app 窗口，窗口约 680×400 置于屏幕左上。
- 首次可能需在 **系统设置 → 隐私与安全性 → 自动化** 允许控制 Terminal。
- 非 macOS 环境自动跳过弹窗，提示改用 `docker logs -f rk3588-sim`。

---

## 6. 镜像里做的模拟调整（Dockerfile）

| 调整 | 原因 |
|---|---|
| 删除 `serial-getty@ttyS2` | 容器内无串口设备 |
| 删除 `/etc/fstab` 中 data 分区项 | 容器内无该块设备（原 `nofail` 也不会阻塞） |
| `mask` `systemd-networkd`/`systemd-resolved`/`rauc`（→ `/dev/null`） | 网络/DNS 交给 Docker；RAUC 无真实 A/B 槽 |
| 凭据沿用 rootfs（用户 `kaijjian`、root 密码），不再覆盖 | 与设备一致 |
| `/etc/resolv.conf` 不动 | Docker 运行时会 bind-mount 自己的 DNS 覆盖该路径 |

> 默认登录：容器内 `docker exec`/shell 即 **root**；SSH/用户登录 `kaijjian/123456`（sudo），root 密码 `3597`（仅开发用，与设备一致）。

---

## 7. 验证结果（已通过）

```
PRETTY_NAME   Debian GNU/Linux 12 (bookworm)
arch          kernel aarch64 / rootfs arm64   （原生 arm64）
tooling       rauc 1.8 + /usr/bin/fw_printenv
rauc conf     compatible=orangepi-5-rk3588s, bootname A/B
user          orangepi (sudo, dialout)
busybox       /bin/busybox 可用（用法：busybox <applet>，如 busybox sh / busybox vi）
modules       /lib/modules/6.12.0-dirty
systemd 模式   ssh active（is-system-running=degraded，容器内正常）
```

---

## 8. 调试示例

```bash
# 直接验证 app 工具
docker run --rm rk3588-sim:latest rauc --version
docker run --rm rk3588-sim:latest bash -lc 'cat /etc/rauc/system.conf'

# 进 systemd 容器排查某个服务
./rk3588_docker_simulation/run.sh --systemd
docker exec -it rk3588-sim systemctl status ssh
docker exec -it rk3588-sim journalctl -b --no-pager | tail

# 把本机 app 目录挂进去跑/调
APP_DIR="$PWD/myapp" ./rk3588_docker_simulation/run.sh
#   -> 容器内 /opt/app
```

---

## 9. 踩坑记录

| 问题 | 修复 |
|---|---|
| `docker build` 中 `rm /etc/resolv.conf: Device or resource busy` | 该文件被 Docker bind-mount，无法删；**不处理**，运行时 Docker 自动覆盖符号链接 |
| macOS 自带 bash 3.2 + `set -u` 下空数组报 `unbound variable` | 用 `${EXTRA[@]+"${EXTRA[@]}"}` 守卫展开 |
| 构建上下文过大 | rootfs 走 `docker import` 流式导入，`.dockerignore` 排除一切，上下文仅 Dockerfile |

---

## 10. 重新生成

源 rootfs 更新后（重跑 Phase 3）即可刷新模拟镜像：
```bash
./rk3588_docker_simulation/build.sh        # 重新 import + build
docker rm -f rk3588-sim 2>/dev/null || true
./rk3588_docker_simulation/run.sh          # 再次运行
```
