# Orange Pi 5 (RK3588S) 文档索引

本目录是 Orange Pi 5 / RK3588S **mainline 构建工程**的学习 / 参考文档。

> 构建系统为 **Python**：主机入口 [../make.py](../make.py) + 包 [../build/](../build/)，通过 `uv run make.py …` 运行（早期为 shell 脚本，现已全部移植；配置从 `config.env` 换成 [../config.toml](../config.toml)）。

| 文档 | 内容 | 何时读 |
|---|---|---|
| [IMAGE-BUILD-STUDY.md](IMAGE-BUILD-STUDY.md) | 镜像构建**全流程总览**：7 个 part、模块数据流、落盘布局；文末附不调用 Python 构建脚本的纯命令行步骤 | 先读，建立整体认知或手工复现 |
| [BUILD-DEEP-DIVE.md](BUILD-DEEP-DIVE.md) | **代码级详解**：每个 part 的源码位置 / 编译命令 / 产出对象 / 配置项 | 深入某个 part 时读 |
| [rknn3588build.md](rknn3588build.md) | 构建与上板手册：启动链 / 分区偏移 / wrapper 用法 / 关键踩坑 | 查构建、烧录和上板细节 |
| [rknn3588docker.md](rknn3588docker.md) | app 层 **Docker 模拟**说明（不烧硬件调试用户态） | 调应用/服务时读 |

## 建议阅读顺序

1. **IMAGE-BUILD-STUDY.md** —— 搞懂「有哪些 part、怎么串成一张镜像」。
2. **BUILD-DEEP-DIVE.md** —— 想知道「某块具体怎么编译、产出了什么」。
3. **rknn3588build.md / rknn3588docker.md** —— 查启动链/分区/踩坑细节、或跑 app 层模拟。

## 覆盖的构建流水线

```
bootloader → uboot → kernel → rootfs → app → image → rauc
   固件        引导    内核    根文件系统  应用   拼镜像   升级包
```

> 文档里引用仓库文件用**相对路径**（如 [../make.py](../make.py)、[../config.toml](../config.toml)），从 `doc/` 打开可直接跳转到源码。
