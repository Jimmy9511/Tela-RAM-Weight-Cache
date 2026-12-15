# Tela RAM Weight Cache v0.1.0 — 2026-12-15

[English](#english) · [中文](#中文)

**Full documentation, installation steps and evidence: see `README.md` and
`COMPLIANCE.md` in the repository.**

## English

### One-line summary

A Windows add-on for **Tela-H3-Studio** and the official **`tela render`** CLI
that caches selected DiT / text-encoder files in an OSFMount RAM volume on a
64 GB / RTX 4080 16 GB class workstation, reducing repeated weight-read I/O for
same-model generations.

### Why

Studio launches a new `tela render` process for almost every task. The fresh
process loads the model from disk each time. This add-on keeps the official
CLI and HUD and stages the two explicit model arguments on a RAM disk. It is
not a replacement for a warm resident server: the tested old warm serve was
still faster in the hot case (24.2 s vs 28.2 s), but the RAM route needs no
locally compiled preview runtime.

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

### OSFMount compliance

OSFMount is **not** included in this release. PassMark's product is freeware;
the installed Readme carries PassMark "All Rights Reserved" plus an MIT notice
for ImDisk-derived portions, and the User Guide contains the PassMark EULA.
No explicit permission to redistribute the complete OSFMount package was
found, so the helper only calls a locally installed copy. If you want to bundle
OSFMount, obtain written permission from PassMark first. This is a compliance
discussion, not legal advice. Details: see `COMPLIANCE.md` in the repository.

### Install in short

```powershell
# 1. Install OSFMount yourself from the official PassMark page.
powershell -ExecutionPolicy Bypass -File .\install.ps1 -StudioRoot "F:\Tela"
# 2. In an elevated PowerShell:
powershell -ExecutionPolicy Bypass -File "F:\Tela\scripts\install-ram-weights-helper.ps1"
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
zip; the repository README embeds it.

### Tools and test rig

Tested with Tela-H3-Studio v0.4.15, tela v0.5.21 (official cu134),
OSFMount 3.3.1000, Windows 10 22H2 (build 19045), AMD Ryzen 7 5800X3D,
64 GB host RAM, NVIDIA RTX 4080 16 GB (driver 621.47), Python 3.10.7 and
Windows PowerShell 5.1. No tela binaries, OSFMount files, model weights or
generated media are included.

### Validation summary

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
- The old warm serve was faster in the tested hot dual-INT4 case; the released
  add-on does not include or retire it.
- No physical-disk byte-counter A/B, no fixed-seed frame-level equality test,
  and no forced pagefile-pressure test yet.
- Only explicit `--checkpoint` / `--text-encoder` arguments are rewritten;
  presets and indirect references remain on disk.
- No standalone launcher; use is through the Studio UI or its management CLI.
- At 1440 px the Studio top-bar chip may be text-truncated; the title tooltip
  and click target remain.
- OSFMount is an external admin-installed dependency; this release does not
  redistribute it.

### Code provenance and repositories

Implemented with **DeepSeek Harness** (`deepseek-flash`), an AI coding agent,
under the human maintainer's direction and tested on the machine above. The
human maintainer is responsible for the repository, support and licensing.

Related: [Tela-H3-Studio](https://github.com/panxxpan/Tela-H3-Studio),
[sfumato-ai/tela](https://github.com/sfumato-ai/tela), and
[OSFMount](https://www.osforensics.com/tools/mount-disk-images.html) (not
bundled). This add-on is not affiliated with or endorsed by those projects.

### License

Source-Available Community License v1.0, inherited from Tela-H3-Studio. See
`LICENSE` and `COMPLIANCE.md` in the repository. tela is BSL 1.1; no tela
binaries, OSFMount binaries, model weights or generated media are included.

## 中文

### 一句话简介

面向 **Tela-H3-Studio** 与官方 **`tela render`** CLI 的 Windows 插件：在
64 GB 内存 + RTX 4080 16 GB 级别的机器上，把选定的 DiT / 文本编码器文件缓存到
OSFMount 内存盘，减少同底座连续生成时重复读取权重文件的磁盘 I/O。

### 开发理由

Studio 几乎每个任务都会新建 `tela render` 进程，新进程每次都要从磁盘加载模型。
本插件保留官方 CLI 和 HUD，只把两个显式模型参数指向 RAM 盘。它不是常驻 serve
的替代品：本次测试中旧常驻 serve 热态仍更快（24.2 s 对 28.2 s），但 RAM 路线
不需要自编译预览运行时。

### 本版包含

- 仅 RAM 的 Studio 插件与安装器（`install.ps1` / `installer/install.py`）；
- OSFMount 助手和管理脚本（助手是用户自行安装的计划任务，不分发驱动）；
- 保留官方 CLI 的 HUD，不修改 tela 二进制；
- 非 GPU 自测与安装器测试；
- 真实 Studio 面板截图与脱敏证据。

### 兼容性与要求

测试环境：Windows 10 22H2、Tela-H3-Studio v0.4.15、tela v0.5.21（官方
cu134）、OSFMount 3.3.1000、RTX 4080 16 GB、64 GB 主机内存。

需要用户自行安装 OSFMount；安装助手需要管理员。仅支持 Windows x64；当前针对
Studio v0.4.15 锚点。它是 Studio 插件，不是独立的 `tela` 包装 CLI。

### OSFMount 合规

本发布**不包含 OSFMount**。PassMark 产品是免费软件，但本机 Readme 同时有
PassMark “All Rights Reserved”、面向 ImDisk 衍生部分的 MIT 声明以及 User Guide
中的 PassMark EULA，没有找到重新分发完整 OSFMount 包的明确授权，因此助手只调用
用户本机已安装的副本。若要捆绑 OSFMount，先取得 PassMark 书面许可。这是合规
讨论，不是法律意见。详见仓库中的 `COMPLIANCE.md`。

### 安装摘要

```powershell
# 1. 自行从 PassMark 官方页面安装 OSFMount。
powershell -ExecutionPolicy Bypass -File .\install.ps1 -StudioRoot "F:\Tela"
# 2. 管理员 PowerShell：
powershell -ExecutionPolicy Bypass -File "F:\Tela\scripts\install-ram-weights-helper.ps1"
# 3. 重启 Studio，打开顶栏 RAM 胶囊。
```

Studio 补丁会在 `_backup\tela-ram-weights-<timestamp>` 备份。它不会安装
OSFMount 或助手任务。

### 快速使用

打开 RAM 面板，选 `auto` / `both` / `te` / `dit`；**内存盘目录**留空使用管理
助手，**保留内存** `0` = 自动（12.5%，至少 4 GiB），也可填数值；保存并启用。
新配置的第一次任务走磁盘校准；之后的同配置任务可能挂载 RAM 工作集。随后面板
显示工作集（例如 `both`、25.2 GiB、`V:\`），官方 tela HUD 继续显示加载、采样、
解码。

管理 CLI 参数：`-Status`、`-Enable`、`-Disable`、`-Plan auto|both|te|dit`、
`-ReserveGB N`、`-MountRoot PATH`、`-Unload`、`-Port N`。

没有 `-force` 规划器强开。`-Plan auto` 是自动模式，`-ReserveGB` 调整安全线中
可手调的部分。唯一带 force 的是助手在正常卸载失败后对自己空闲固定标签卷使用
`-D` 的安全回退。

### 底层原理（简版）

`studio/ram_weights.py` 包装 Studio 的 `TaskManager.run_cmd`。对 `tela render`
命令，首次运行记录实测 private-WS/commit 峰值，按“可用内存 >= 卷 + 峰值 +
保留量”选 RAM 子集，通过 OSFMount 助手挂载/复制，只改写显式 `--checkpoint` /
`--text-encoder`，然后启动**官方** CLI。不改 tela 二进制、serve API 或 GPU
计算。工作集在匹配任务间复用，在卸载、关闭、Studio 退出或 dead-PID 清理时释放。

### 实际现象

新配置的第一次任务走磁盘，通常不会出现新盘。之后匹配的任务可挂载本地 RAM 卷；
本次实测在“此电脑”中显示为 `V:`，卷标为 `TelaRamWeig`（厂商格式化程序截断了
配置标签）。Studio 面板显示已挂载工作集，官方 tela HUD 继续显示加载、采样、解码；
调试命令中出现 `--checkpoint V:\tela_ram_weights\...` 与
`--text-encoder V:\tela_ram_weights\...`。助手或健康检查不可用时不会出现新盘，
任务回退磁盘。裁剪后的真实面板截图是发布 zip 里的
`evidence/studio-ram-panel.png`；仓库 README 内嵌了它。

### 引用工具与测试机器

测试环境：Tela-H3-Studio v0.4.15、tela v0.5.21（官方 cu134）、OSFMount 3.3.1000、
Windows 10 22H2（build 19045）、AMD Ryzen 7 5800X3D、64 GB 主机内存、
NVIDIA RTX 4080 16 GB（驱动 621.47）、Python 3.10.7、Windows PowerShell 5.1。
不包含 tela 二进制、OSFMount 文件、模型权重或生成媒体。

### 验证摘要

成功路径：INT4 fl2va + INT4/w4a8 TE + turbo 8-step LoRA，2.5 s / 0.5 MP，
928×544。磁盘校准 56.2 s；首次 RAM 84.3 s（含一次 25 GiB 复制）；RAM 复用
28.2 s。private WS 峰值约 5.1 GiB，commit 约 17.9 GiB。README 中截图显示
25.2 GiB 工作集与 5 组实测基线。

64 GB 机器装不下更大的 INT8 组合：双 INT8 约需 65.7 GiB，INT8 DiT + INT4 TE
约需 53.8 GiB，`--preload-codecs on` + 仅 DiT 实验约需 52.7–54.3 GiB，都超过
当时约 48–50 GiB 可用量。没有强跑这些方案。单次 render 的
`--preload-codecs on` 只是进程内预载，不是跨任务主机缓存。

干净 Studio v0.4.15 上的非 GPU 测试：26/26、2/2、5/5，安装器测试 3/3。

### 已知缺陷 / 未完成项

- 预览版，只在上述机器/版本测试；
- 主机内存门槛高于 tela 文件映射流式加载路径；
- 双 INT4 热态测试中旧常驻 serve 仍更快；本发布既不包含也不退役它；
- 尚未做物理磁盘字节计数器 A/B、固定 seed 帧级一致性、强制 pagefile 压力测试；
- 只改写显式 `--checkpoint` / `--text-encoder`；preset 和间接引用仍在磁盘；
- 没有独立启动器；通过 Studio UI 或其管理 CLI 使用；
- 1440 px 下 Studio 顶栏胶囊可能截断文字，title 提示与点击区域仍在；
- OSFMount 是外部管理员安装依赖，本发布不重分发它。

### 代码来源与仓库关联

由 **DeepSeek Harness**（`deepseek-flash`）AI 编码代理在人类维护者指导下实现，
并在上述机器测试。人类维护者对仓库、支持与许可负责。

关联：[Tela-H3-Studio](https://github.com/panxxpan/Tela-H3-Studio)、
[sfumato-ai/tela](https://github.com/sfumato-ai/tela)、
[OSFMount](https://www.osforensics.com/tools/mount-disk-images.html)（不随包
分发）。本插件未获这些项目的认可或背书。

### 许可

Source-Available Community License v1.0，沿用 Tela-H3-Studio。见仓库中的
`LICENSE` 与 `COMPLIANCE.md`。tela 为 BSL 1.1；本发布不包含 tela 二进制、
OSFMount 二进制、模型权重或生成媒体。
