# app 部分

存放随系统镜像 / OTA 一起部署的应用。

## 目录约定

在 `apps/` 下每个 app 一个目录，例如：

```
apps/myapp/
├── bin/<exe>         # -> /usr/local/bin/（自动 +x）
├── myapp.service     # -> /etc/systemd/system/ 并开机自启
└── overlay/          # 可选：原样叠加到 rootfs 根（如 etc/myapp/...）
```

## 安装进系统

`app` 阶段把 `apps/*` 装进 rootfs，再由 `image` / `rauc` 打包（容器内、挂载 `opi5-state` 卷）：

```bash
./build/build.sh rootfs    # 先有 rootfs
./build/build.sh app       # 安装 apps/* 进 rootfs
./build/build.sh image     # 重新打包系统镜像
./build/build.sh rauc      # 生成含新 app 的 OTA 包
```

## 示例

`apps/hello/` 每 10 秒向 journal 打印心跳，可在 docker 模拟里观察：

```bash
./build/build.sh app
./rk3588_docker_simulation/build.sh        # 重建模拟镜像（含 hello）
./rk3588_docker_simulation/run.sh --systemd # 弹窗中可见 [hello-app] alive ...
```
