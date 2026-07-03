# Orange Pi 5 (RK3588S) 文档索引

本目录是 Orange Pi 5 / RK3588S **mainline 构建工程**的学习 / 参考文档。

| 文档 | 内容 | 何时读 |
|---|---|---|
| [IMAGE-BUILD-STUDY.md](IMAGE-BUILD-STUDY.md) | 镜像构建**全流程总览**：7 个 part、模块数据流、落盘布局、目录分析、日志汇总 | 先读，建立整体认知 |
| [BUILD-DEEP-DIVE.md](BUILD-DEEP-DIVE.md) | **代码级详解**：每个 part 的源码位置 / 编译命令 / 产出对象 / 配置项 | 深入某个 part 时读 |
| [rknn3588build.md](rknn3588build.md) | 原始构建笔记：启动链 / 分区偏移 / 逐步命令 / 关键踩坑 | 查细节与历史踩坑 |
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

> 文档里引用仓库文件用**相对路径**（如 [../build.sh](../build.sh)、[../config.env](../config.env)），从 `doc/` 打开可直接跳转到源码。
