# app 部分

存放随系统镜像 / OTA 一起部署的应用。

## 目录约定

在 `apps/` 下每个 app 一个目录，例如：

```
apps/myapp/
├── bin/<exe>          # -> /usr/local/bin/（自动 +x）
├── myapp.service      # -> /etc/systemd/system/ 并开机自启
├── requirements.txt   # 可选：uv 在 /opt/myapp/venv 预装 Python 依赖
└── overlay/           # 可选：原样叠加到 rootfs 根（如 opt/myapp/app.py、etc/myapp/...）
```

> 带 `requirements.txt` 的 app：`app` 部分（[build/parts/app.py](../build/parts/app.py)）会在 chroot 里用 **uv** 建 `/opt/<name>/venv`
> 并预装依赖（需 rootfs 内已有 uv + python3，`uv run make.py app` 自动带 `--privileged`）。

## 安装进系统

`app` 阶段把 `apps/*` 装进 rootfs，再由 `image` / `rauc` 打包（容器内、挂载 `opi5-state` 卷）：

```bash
uv run make.py rootfs    # 先有 rootfs
uv run make.py app       # 安装 apps/* 进 rootfs
uv run make.py image     # 重新打包系统镜像
uv run make.py rauc      # 生成含新 app 的 OTA 包
```

## 示例

`apps/hello/` 每 10 秒向 journal 打印心跳，可在 docker 模拟里观察：
```bash
uv run make.py app
uv run make.py sim build       # 重建模拟镜像（含 hello）
uv run make.py sim systemd     # 弹窗中可见 [hello-app] alive ...
```

### otaweb（OTA Web 升级）

`apps/otaweb/` 是一个 **Python(Flask+waitress)** 服务，开机自启，听 `:10005`：
- `http://<板子IP>:10005/update`：上传 `.raucb` 升级包网页（触发 A/B 升级）
- REST：`GET /api/status`、`POST /api/update`、`GET /health`

依赖由 `requirements.txt` 声明，构建时 uv 预装到 `/opt/otaweb/venv`；
服务 `ExecStart=/opt/otaweb/venv/bin/python /opt/otaweb/app.py`。
