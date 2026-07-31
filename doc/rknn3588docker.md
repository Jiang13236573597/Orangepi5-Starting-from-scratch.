# RK3588 App 层 Docker 模拟（调试用）

把主构建流水线产出的 **rootfs（应用/用户态层）** 打包成 Docker 镜像并运行，用于**无硬件**快速调试
app 与服务。Apple Silicon 上 arm64 用户态**原生运行**（无 qemu）。

> 目录：`rk3588_docker_simulation/`（Dockerfile + .dockerignore）；构建/运行逻辑在 [build/sim.py](../build/sim.py)，经 `uv run make.py sim` 调用（早期为 `build.sh`+`run.sh`，已移植）。
> 镜像：`rk3588-sim:base`（导入的原始 rootfs） / `rk3588-sim:latest`（叠加模拟调整）

---

## 1. 它模拟什么 / 不模拟什么

| | 范围 |
|---|---|
| ✅ 模拟 | 应用/用户态层：Ubuntu 系统、systemd 服务、`rauc`/`fw_printenv` 等已安装工具、用户、内核模块树、配置文件 |
| ❌ 不模拟 | BootROM / U-Boot / 内核（Docker 共享**宿主内核**）、SD/eMMC 分区、串口、GPU/VPU 等硬件外设、A/B 真实切换 |

适用：调试 app 逻辑、systemd 服务、依赖、脚本，以及查看 RAUC/fw_env 的配置和命令是否存在。
不适用：bootloader/内核/驱动、真实块设备读写或 A/B 升级——这些仍需真机验证。模拟镜像会主动 mask `rauc.service`，也没有 `/dev/mmcblk0`。

---

## 2. 前置条件

- 已构建好构建镜像 `opi5-build`（见 [rknn3588build.md](rknn3588build.md)“构建环境准备”）。
- 已产出 rootfs，二选一：
  - **命名卷** `opi5-state`（含 `/state/rootfs`，来自 `rootfs`/`app` part）— 默认源。
  - **RAUC 包** `output/orangepi5-update.raucb`（来自 `rauc` part）— 备选源。

---

## 3. 工作原理

```mermaid
flowchart LR
    A["rootfs<br/>(opi5-state 卷 或 .raucb)"] -->|tar 流 + docker import| B["rk3588-sim:base"]
    B -->|docker build<br/>模拟调整层| C["rk3588-sim:latest"]
    C -->|make.py sim| D1["shell 模式<br/>app 层调试"]
    C -->|make.py sim systemd| D2["systemd init<br/>服务全起"]
```

rootfs 通过 `docker import` **流式**导入，不进入 Docker build context，避免复制一整棵 RootFS。

---

## 4. 构建

```bash
# 默认：从命名卷 opi5-state 取 rootfs
uv run make.py sim build

# 备选：从 RAUC 包解出 rootfs.tar（unsquashfs）
uv run make.py sim build bundle
```

产物（体积取决于当前 RootFS）：
```
rk3588-sim:base     # 原始 rootfs
rk3588-sim:latest   # 叠加模拟调整后，供运行
```

---

## 5. 运行

```bash
# 1) 交互 shell —— 直接进入 app 层调试（默认）
uv run make.py sim

# 2) 完整 systemd init —— 服务像真机一样启动（后台）
uv run make.py sim systemd

# 3) 挂载你的 app 源码进容器（/opt/app）
APP_DIR=/path/to/app uv run make.py sim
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
uv run make.py sim                    # shell 模式：弹窗镜像 bash 会话输出
uv run make.py sim systemd            # systemd 模式：弹窗跟随 journal
POPUP=0 uv run make.py sim            # 启动但不弹窗
uv run make.py sim popup             # 给已运行的容器单独再开一个弹窗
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
| 凭据沿用 rootfs，不再覆盖 | 与本次 RootFS 构建一致 |
| `/etc/resolv.conf` 不动 | Docker 运行时会 bind-mount 自己的 DNS 覆盖该路径 |

> 容器内 `docker exec`/shell 直接是 **root**。若 RootFS 使用默认开发凭据，则 SSH/用户登录是 `kaijjian/123456`（sudo）、root 密码 `3597`；若构建时覆盖了密码，模拟镜像会原样继承。

---

## 7. 构建后验证

```bash
docker run --rm rk3588-sim:latest cat /etc/os-release
docker run --rm rk3588-sim:latest uname -m
docker run --rm rk3588-sim:latest rauc --version
docker run --rm rk3588-sim:latest fw_printenv -V
docker run --rm rk3588-sim:latest sh -c 'cat /etc/rauc/system.conf; ls /lib/modules'

uv run make.py sim systemd
docker exec rk3588-sim systemctl is-active ssh hello.service otaweb.service
docker exec rk3588-sim systemctl is-system-running
```

应看到 Ubuntu 24.04/noble 的 RootFS、`aarch64` 用户态、与 `output/kernel/kernel-release.txt` 对应的模块目录，以及当前板型的 RAUC compatible。容器缺少硬件 unit 时 `is-system-running` 可能是 `degraded`，应结合具体失败 unit 判断。

---

## 8. 调试示例

```bash
# 直接验证 app 工具
docker run --rm rk3588-sim:latest rauc --version
docker run --rm rk3588-sim:latest bash -lc 'cat /etc/rauc/system.conf'

# 进 systemd 容器排查某个服务
uv run make.py sim systemd
docker exec -it rk3588-sim systemctl status ssh
docker exec -it rk3588-sim journalctl -b --no-pager | tail

# 把本机 app 目录挂进去跑/调
APP_DIR="$PWD/myapp" uv run make.py sim
#   -> 容器内 /opt/app
```

---

## 9. 踩坑记录

| 问题 | 修复 |
|---|---|
| `docker build` 中 `rm /etc/resolv.conf: Device or resource busy` | 该文件被 Docker bind-mount，无法删；**不处理**，运行时 Docker 自动覆盖符号链接 |
| 构建上下文过大 | rootfs 走 `docker import` 流式导入，`.dockerignore` 排除一切，上下文仅 Dockerfile |

---

## 10. 重新生成

源 rootfs 更新后（重跑 `rootfs`，需要应用时再跑 `app`）即可刷新模拟镜像：
```bash
uv run make.py sim build        # 重新 import + build
docker rm -f rk3588-sim 2>/dev/null || true
uv run make.py sim          # 再次运行
```

---

*更新于 2026-07-16；模拟内容取决于最近一次导入的 RootFS。*
