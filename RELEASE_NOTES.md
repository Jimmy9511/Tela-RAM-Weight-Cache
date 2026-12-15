# Tela RAM Weight Cache v0.1.0 — 2026-12-15

[中文](#中文) · [English](#english)

**完整文档、安装步骤与证据见仓库中的 `README.md` / `README_EN.md` 与 `COMPLIANCE.md`。**

## 中文

### 简介

一款面向 **Tela-H3-Studio** 与官方 **`tela render`** CLI 的 Windows 插件：在
64 GB 内存、RTX 4080 16 GB 这一级别的机器上，把选定的 DiT / 文本编码器文件放入
OSFMount 内存盘，**减少同一底模连续生成时重复读取权重文件带来的磁盘 I/O**。

### 开发理由

Studio 几乎每个任务都会新建 `tela render` 进程，新进程每次都要从磁盘重新加载模型。
本插件保留官方 CLI 和 HUD，只把两个显式模型参数改为内存盘路径。tela 原生提供
warm serve 等常驻能力；本插件不替代这些原生能力，而是面向新 `tela render` 进程
减少重复读取权重 I/O。

### 本版包含

- 只提供 RAM 路径的 Studio 插件与安装器（`install.ps1` / `installer/install.py`）；
- OSFMount 助手和管理脚本（助手由用户自行安装，本发布不分发驱动）；
- 保留官方 CLI 的 HUD，不修改 tela 二进制；
- 不依赖 GPU 的自测与安装器测试；
- 真实的 Studio 面板截图与脱敏证据。

### 兼容性与要求

测试环境：Windows 10 22H2、Tela-H3-Studio v0.4.15、tela v0.5.21（官方
cu134）、OSFMount 3.3.1000、RTX 4080 16 GB、64 GB 主机内存。

需要用户自行安装 OSFMount；安装助手需要管理员权限。仅支持 Windows x64；当前
针对 Studio v0.4.15 的安装插入点。它是 Studio 插件，不是独立的 `tela` 包装 CLI。

### 安装摘要

下文命令中的 `<your path>` 指的是你的 Tela-H3-Studio 安装目录，如：`F:\Tela`。

```powershell
# 1. 自行从 PassMark 官方页面安装 OSFMount。
powershell -ExecutionPolicy Bypass -File .\install.ps1 -StudioRoot "<your path>"
# 2. 以管理员身份打开 PowerShell：
powershell -ExecutionPolicy Bypass -File "<your path>\scripts\install-ram-weights-helper.ps1"
# 3. 重启 Studio，打开顶部工具栏的 RAM 胶囊按钮。
```

Studio 补丁会在 `_backup\tela-ram-weights-<timestamp>` 下创建备份。它不会安装
OSFMount 或助手计划任务。

### 快速使用

打开 RAM 面板，选择 `auto` / `both` / `te` / `dit`；**内存盘目录**留空时使用管理
助手，**保留内存**填 `0` 表示自动（12.5%，至少 4 GiB），也可以填入数值；保存
并启用。新配置的首次运行会走磁盘校准；之后的相同配置任务才可能挂载内存盘工作集。
随后面板会显示工作集（例如 `both`、25.2 GiB、`V:\`），官方 tela HUD 继续显示
加载、采样和解码。

管理 CLI 参数：`-Status`、`-Enable`、`-Disable`、`-Plan auto|both|te|dit`、
`-ReserveGB N`、`-MountRoot PATH`、`-Unload`、`-Port N`。

规划器没有 `-force` 开关，也无法绕过内存安全线。`-Plan auto` 表示自动选择，
`-ReserveGB` 设置内存安全线中唯一需要手动调整的保留内存。唯一带强制意味的操作是
助手的安全回退：正常卸载失败后，助手会对自身空闲、卷标固定的内存盘改用 OSFMount
`-D`。

### 底层原理（简版）

`studio/ram_weights.py` 包装 Studio 的 `TaskManager.run_cmd`。对于 `tela render`，
首次运行会记录实测的私有工作集/提交内存峰值，按“可用内存 >= 卷 + 峰值 + 保留内存”
选择内存盘子集，通过 OSFMount 助手挂载并复制文件，只改写显式的 `--checkpoint` /
`--text-encoder`，然后启动**官方** CLI。它不修改 tela 二进制、serve API 或 GPU
计算。工作集会在匹配任务之间复用，并在卸载、关闭、Studio 退出或清理已失效的 PID
时释放。

### 实际现象

新配置的首次运行会走磁盘，通常不会出现新的内存盘。之后匹配的任务可以挂载本地
内存盘；本次实测在“此电脑”中显示为 `V:`，卷标为 `TelaRamWeig`（OSFMount 格式化
时截断了配置的标签）。Studio 面板会显示已挂载的工作集，官方 tela HUD 继续显示
加载、采样和解码；日志中记录的命令行包含 `--checkpoint V:\tela_ram_weights\...`
和 `--text-encoder V:\tela_ram_weights\...`。助手不可用或内存安全线不通过时，
不会出现新的内存盘，任务会回退到磁盘。裁剪后的真实面板截图位于发布 zip 的
`evidence/studio-ram-panel.png`；仓库 README 内嵌了它。

### 使用的工具与测试环境

测试环境：Tela-H3-Studio v0.4.15、tela v0.5.21（官方 cu134）、OSFMount 3.3.1000、
Windows 10 22H2（build 19045）、AMD Ryzen 7 5800X3D、64 GB 主机内存、
NVIDIA RTX 4080 16 GB（驱动 621.47）、Python 3.10.7、Windows PowerShell 5.1。
不包含 tela 二进制、OSFMount 文件、模型权重或生成媒体。

### 验证摘要

**双 INT4 是本次唯一能完整放入 64 GB 内存盘的组合；更大的 INT8 配置未通过内存安全线。**

成功路径：INT4 fl2va DiT + INT4/w4a8 文本编码器 + turbo 8 步 LoRA，时长 2.5 秒、
约 0.5 MP（928×544，56 帧）。磁盘校准 56.2 秒；首次使用内存盘 84.3 秒（含一次
25 GiB 复制）；内存盘复用 28.2 秒。私有工作集峰值约 5.1 GiB，提交内存约
17.9 GiB。README 中的截图显示 25.2 GiB 工作集与 5 组实测基线。

在 64 GB 机器上，更大的 INT8 组合无法完整放入内存盘：双 INT8 约需 65.7 GiB，
INT8 DiT + INT4 文本编码器约需 53.8 GiB，`--preload-codecs on` + 仅 DiT 的实验
约需 52.7–54.3 GiB，都超过了当时约 48–50 GiB 的可用内存。没有强行挂载这些方案。
单次 `tela render` 的 `--preload-codecs on` 只是进程内预载，不是跨任务的主机缓存。

在全新的 Studio v0.4.15 副本上，不依赖 GPU 的测试结果：26/26、2/2、5/5；安装器
测试 3/3。

### 已知缺陷 / 未完成项

- 预览版，只在上述机器和版本上测试；
- 主机内存门槛高于 tela 原本基于文件映射的流式加载路径；
- 本插件不替代 tela 原生 warm serve；它优化的是新 `tela render` 进程的重复磁盘 I/O；
- 尚未做物理磁盘字节计数器 A/B 对照、固定随机种子的逐帧一致性测试、强制页面文件
  压力测试；
- 只改写显式 `--checkpoint` / `--text-encoder`；`--preset` 和间接引用仍在磁盘；
- 没有独立启动器；请通过 Studio 界面或管理 CLI 使用；
- 在 1440 px 宽度下，Studio 顶部工具栏的 RAM 胶囊可能截断文字，但悬停提示和点击
  区域仍在；
- OSFMount 是需要管理员安装的外部依赖，本发布不重分发它。

### 代码来源

由 **DeepSeek Harness**（`deepseek-flash`）AI 编码代理在人类维护者的指导下实现，
并在上述机器上测试。人类维护者对仓库、支持和许可负责。

### 合规说明：不随包分发 OSFMount

本发布**不包含 OSFMount**。OSFMount 是 PassMark 的免费软件，但本机安装的
OSFMount 3.3.1000 附带的 `Readme.txt` 同时包含 PassMark 的“All Rights Reserved”
和面向 ImDisk 衍生部分的 MIT 声明；用户指南中另有 PassMark EULA。未发现允许
重新分发完整 OSFMount 包的明确授权，因此助手只调用用户本机已安装的副本。若要
捆绑 OSFMount，请先取得 PassMark 的书面许可。这是合规讨论，不是法律意见。详见
仓库中的 `COMPLIANCE.md`。

### 与其他仓库的关系

关联：[Tela-H3-Studio](https://github.com/panxxpan/Tela-H3-Studio)、
[sfumato-ai/tela](https://github.com/sfumato-ai/tela)、
[OSFMount](https://www.osforensics.com/tools/mount-disk-images.html)（不随包
分发）。本插件未获得这些项目的认可或背书。

### 许可

Source-Available Community License, Version 1.0，沿用 Tela-H3-Studio。见仓库中的
`LICENSE` 与 `COMPLIANCE.md`。该许可证并非经 OSI 认可的开源许可证；tela 为
BSL 1.1；本发布不包含 tela 二进制、OSFMount 二进制、模型权重或生成媒体。

## English

**Full documentation, installation steps and evidence: see `README.md` /
`README_EN.md` and `COMPLIANCE.md` in the repository.**

### Introduction

A Windows add-on for **Tela-H3-Studio** and the official **`tela render`** CLI
that caches selected DiT / text-encoder files in an OSFMount RAM volume on a
64 GB / RTX 4080 16 GB class workstation, **reducing repeated weight-read I/O
for same-model generations**.

### Why

Studio launches a new `tela render` process for almost every task. The fresh
process loads the model from disk each time. This add-on keeps the official
CLI and HUD and stages the two explicit model arguments on a RAM disk. tela's
native warm serve can keep weights warm across tasks; this add-on does not
replace that path and focuses on fresh `tela render` processes.

### What is in this release

- RAM-only Studio add-on files and installer (`install.ps1` / `installer/install.py`).
- OSFMount helper and management scripts; the helper is a user-installed
  scheduled task, not a bundled driver.
- The official-CLI HUD path is preserved; no tela binary is modified.
- Non-GPU tests and installer tests.
- A real Studio panel screenshot and redacted evidence.

### Compatibility and requirements

Tested on Windows 10 22H2, Tela-H3-Studio v0.4.15, tela v0.5.21 (official
cu134), OSFMount 3.3.1000, RTX 4080 16 GB, 64 GB host RAM.

Requires a user-installed OSFMount and administrator rights for the helper.
The add-on is Windows x64 only and currently targets Studio v0.4.15 anchors.
It is a Studio add-on, not a standalone `tela` wrapper.

### Install in short

In the commands below, `<your path>` means your Tela-H3-Studio installation directory, e.g. `F:\Tela`.

```powershell
# 1. Install OSFMount yourself from the official PassMark page.
powershell -ExecutionPolicy Bypass -File .\install.ps1 -StudioRoot "<your path>"
# 2. In an elevated PowerShell:
powershell -ExecutionPolicy Bypass -File "<your path>\scripts\install-ram-weights-helper.ps1"
# 3. Restart Studio; open the RAM chip in the top bar.
```

The Studio patch makes a backup under `_backup\tela-ram-weights-<timestamp>`.
It does not install OSFMount or the helper task.

### Quick usage

Open the RAM panel, choose `auto` / `both` / `te` / `dit`, leave **RAM disk
folder** empty for the managed helper, leave **Reserve** at `0` (automatic
12.5%, minimum 4 GiB) or set a value, save and enable. The first task for a new
configuration calibrates from disk; later matching tasks can mount the RAM
working set. Then the Studio panel shows the working set (for example
`both`, 25.2 GiB, `V:\`) and the official tela HUD continues to show loading,
sampling and decoding.

Management CLI flags: `-Status`, `-Enable`, `-Disable`, `-Plan auto|both|te|dit`,
`-ReserveGB N`, `-MountRoot PATH`, `-Unload`, `-Port N`.

There is no `-force` planner override. `-Plan auto` is the auto mode and
`-ReserveGB` tunes the configurable part of the healthy line. The only forced
operation is the helper's safe fallback `-D` unmount of its own idle volume
after a normal `-d` failure.

### How it works (short)

`studio/ram_weights.py` wraps Studio's `TaskManager.run_cmd`. For a `tela
render` command it records a measured private-WS/commit peak on the first
run, chooses a RAM subset that fits `available >= volume + peak + reserve`,
mounts/copies through the OSFMount helper, rewrites only explicit
`--checkpoint` / `--text-encoder`, and launches the **official** CLI. No tela
binary, serve API or GPU math is changed. The working set is reused across
matching tasks and released on unload, disable, Studio exit or dead-PID
cleanup.

### What you will see

The first task with a new configuration runs from disk and normally shows no
new drive. A later matching task can mount a local RAM volume; in the test it
appeared in "This PC" as `V:` with the volume label `TelaRamWeig` (the vendor
formatter truncated the configured label). The Studio panel shows the mounted
working set, and the official tela HUD continues to show loading, sampling
and decoding; the debug command contains `--checkpoint V:\tela_ram_weights\...`
and `--text-encoder V:\tela_ram_weights\...`. If the helper or health check is
unavailable, no drive appears and the task falls back to disk. The cropped
real panel screenshot is `evidence/studio-ram-panel.png` inside the release
zip; the repository README files embed it.

### Tools and test rig

Tested with Tela-H3-Studio v0.4.15, tela v0.5.21 (official cu134),
OSFMount 3.3.1000, Windows 10 22H2 (build 19045), AMD Ryzen 7 5800X3D,
64 GB host RAM, NVIDIA RTX 4080 16 GB (driver 621.47), Python 3.10.7 and
Windows PowerShell 5.1. No tela binaries, OSFMount files, model weights or
generated media are included.

### Validation summary

**The dual-INT4 payload is the only combination that fit fully on 64 GB; larger
INT8 combinations did not pass the memory safety line.**

Positive path: INT4 fl2va + INT4/w4a8 TE + turbo 8-step LoRA, 2.5 s / 0.5 MP,
928×544. Disk calibration 56.2 s; first RAM use 84.3 s including a one-time
25 GiB copy; RAM reuse 28.2 s. Private WS peak ~5.1 GiB, commit ~17.9 GiB.
The screenshot in the README shows the panel with the 25.2 GiB working set and
5 measured baselines.

The 64 GB machine could not fit the larger INT8 combinations: dual INT8 needed
~65.7 GiB, INT8 DiT + INT4 TE needed ~53.8 GiB, and the `--preload-codecs on`
+ DiT-only experiments needed ~52.7–54.3 GiB, all above the available ~48–50
GiB. Those plans were not forced. `--preload-codecs on` in a one-shot render
is per-process, not a cross-task host cache.

Non-GPU tests on a clean Studio v0.4.15 install: 26/26, 2/2, 5/5 and installer
3/3.

### Known limitations / unfinished

- This is a preview; tested only on the machine/versions above.
- Higher host-RAM requirement than tela's file-backed streaming path.
- This add-on does not replace tela's native warm serve; it targets repeated
  disk I/O in fresh `tela render` processes.
- No physical-disk byte-counter A/B, no fixed-seed frame-level equality test,
  and no forced pagefile-pressure test yet.
- Only explicit `--checkpoint` / `--text-encoder` arguments are rewritten;
  presets and indirect references remain on disk.
- No standalone launcher; use is through the Studio UI or its management CLI.
- At 1440 px the Studio top-bar chip may be text-truncated; the title tooltip
  and click target remain.
- OSFMount is an external admin-installed dependency; this release does not
  redistribute it.

### Code provenance

Implemented with **DeepSeek Harness** (`deepseek-flash`), an AI coding agent,
under the human maintainer's direction and tested on the machine above. The
human maintainer is responsible for the repository, support and licensing.

### Compliance first: do not bundle OSFMount

OSFMount is **not** included in this release. PassMark's product is freeware;
the installed Readme carries PassMark "All Rights Reserved" plus an MIT notice
for ImDisk-derived portions, and the User Guide contains the PassMark EULA.
No explicit permission to redistribute the complete OSFMount package was
found, so the helper only calls a locally installed copy. If you want to bundle
OSFMount, obtain written permission from PassMark first. This is a compliance
discussion, not legal advice. Details: see `COMPLIANCE.md` in the repository.

### Relationship to other repositories

Related: [Tela-H3-Studio](https://github.com/panxxpan/Tela-H3-Studio),
[sfumato-ai/tela](https://github.com/sfumato-ai/tela), and
[OSFMount](https://www.osforensics.com/tools/mount-disk-images.html) (not
bundled). This add-on is not affiliated with or endorsed by those projects.

### License

Source-Available Community License v1.0, inherited from Tela-H3-Studio. See
`LICENSE` and `COMPLIANCE.md` in the repository. tela is BSL 1.1; no tela
binaries, OSFMount binaries, model weights or generated media are included.
