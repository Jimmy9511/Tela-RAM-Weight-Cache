# Tela RAM Weight Cache

<!-- GitHub 默认中文入口；英文版：README_EN.md。 -->

**面向 [Tela-H3-Studio](https://github.com/panxxpan/Tela-H3-Studio) 与官方 [`tela render`](https://github.com/sfumato-ai/tela) CLI 的独立 Windows 插件：把选定的 checkpoint 和文本编码器文件放进 OSFMount 内存盘，并把这些路径传给 Studio 为每个任务新启动的官方 `tela render` 进程。**

**中文** · [English](README_EN.md) · [发布说明](RELEASE_NOTES.md) · [合规说明](COMPLIANCE.md)

仓库：[Jimmy9511/Tela-RAM-Weight-Cache](https://github.com/Jimmy9511/Tela-RAM-Weight-Cache)

![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11%20x64-0078D4)
![Status](https://img.shields.io/badge/status-v0.2.1%20preview-orange)
![License](https://img.shields.io/badge/license-Source--Available%20Community%20v1.0-lightgrey)
![OSFMount](https://img.shields.io/badge/OSFMount-not%20bundled-red)

> **简介：** 在 Windows 上，Tela RAM Weight Cache 会把选定的 tela DiT / 文本编码器文件放进 OSFMount 内存盘，让官方 `tela render` **在同模型族、负载包络内的后续任务中直接从内存读取权重**，不必再从模型盘加载；开关二采（`--latent-upscaler`）不换权重族，按同权重族阶段复用。

**版本：** 0.2.1 预览版 · 2026-12-16  
**测试环境：** Tela-H3-Studio v0.5.1、tela v0.5.21（官方 cu134）、OSFMount 3.3.1000、Windows 10 22H2、64 GB 主机内存、RTX 4080 16 GB（v0.1.0 的旧实测环境为 Studio v0.4.15）。  
**不是独立 CLI：** 本发布由 Studio 插件和管理 CLI 两部分组成。它修改 Studio，让 **由 Studio 启动的** `tela render` 子进程改用内存盘路径；用户在终端里手动执行的 `tela render` 不受影响。  
**本项目不分发 OSFMount。** 安装前请阅读下文的“**合规说明：不随包分发 OSFMount**”。  
**许可证：** Source-Available Community License, Version 1.0，沿用 Tela-H3-Studio，详见 [LICENSE](LICENSE)。  
**代码来源：** 由 AI 辅助实现，详见下文“代码来源（AI Agent）”。

---

## 中文

### 简介

Tela RAM Weight Cache 是面向 **Tela-H3-Studio** 和**官方 `tela render` CLI** 的 Windows 内存盘权重缓存插件。Studio 几乎每个任务都会新建一个 tela 进程；本插件按模型族记录实测内存峰值与负载包络（尺寸、帧数、参考素材、音频模式等），把选定的 checkpoint 和/或文本编码器文件放入本地 OSFMount 内存盘，并**只把显式写出的 `--checkpoint`、`--text-encoder` 参数改为内存盘路径**。渲染和 HUD 仍由**官方 CLI** 负责。

### 开发背景

Tela-H3-Studio 每次任务都会启动新的 `tela render` 进程，而新进程必须重新映射并读取模型文件。即使是在配有 64 GB 内存和 NVMe 固态硬盘的机器上，这部分开销仍然明显：INT4 fl2va 测试从磁盘加载 50 个 DiT block 约需 23.7 秒，而同一文件进入内存工作集后只需约 1.8 秒。tela 原生提供 warm serve 等常驻能力，可以在热态下减少模型加载；本插件不替代这些原生能力，而是面向每个新 `tela render` 进程，用内存盘减少重复读取权重 I/O。本插件保留官方 CLI 和官方 HUD，不修改 tela、渲染管线或 GPU 计算。

代价也很明确：tela 原本依靠文件映射进行流式加载，对主机内存的要求低得多；本插件为了**减少重复磁盘 I/O**、让同一底模下的连续任务更顺畅，会**主动占用更多主机内存**来保留工作集。测试机的 64 GB 内存**只能容纳双 INT4 组合**；更大的 INT8 组合未通过内存安全线，没有强行挂载。

### 环境要求

| 组件 | 测试版本 | 说明 |
|---|---|---|
| Windows | 10 22H2 build 19045，x64 | 仅支持 Windows 10/11 x64 |
| Tela-H3-Studio | v0.5.1 | 安装器依赖 v0.5.1 的 `app.py` / `index.html` 插入点（含双 `__main__` 守卫处理） |
| tela | v0.5.21 官方 cu134 | 使用官方 `bin\tela.exe`，不随包分发 |
| OSFMount | 3.3.1000 | 用户自行安装，不随包分发 |
| Python | 3.10.7（Studio 自带） | `install.ps1` / `install.py` 使用 |
| PowerShell | Windows PowerShell 5.1 | 安装和卸载助手时使用 |
| 主机内存 | 测试机 64 GB | 需同时容纳内存盘、实测峰值和保留内存 |
| GPU | 测试机 RTX 4080 16 GB | 本插件不改变显存规划 |
| 权限 | 安装助手需要管理员 | 安装 Studio 补丁本身不需要管理员 |

助手依赖 Windows 计划任务和 OSFMount 命令行，只能运行在 Windows 上。

### 安装

下文命令中的 `<your path>` 指的是你的 Tela-H3-Studio 安装目录，如：`F:\Tela`；`<your OSFMount path>` 指你本机 OSFMount 的安装目录。

安装前请关闭 Studio，并将发布包解压到 Studio 目录之外，或放在与 Studio 目录同级的位置。

**1. 安装 OSFMount（由用户自行操作，不随包分发）。**

从 [PassMark 官方页面](https://www.osforensics.com/tools/mount-disk-images.html) 下载并安装 OSFMount 3.3.1000。助手会在标准 Program Files 目录中查找；如果安装在其他位置，也可以在安装助手时通过 `-OsFmountPath` 指定。请自行接受 PassMark 的 EULA。

**2. 为 Studio 安装内存盘补丁（无需管理员权限）。**

在发布包目录中执行：

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -StudioRoot "<your path>"
```

安装器会：

- 写入前先检查 `studio\app.py` 和 `studio\static\index.html`；
- 复制 `studio\ram_weights.py` 以及助手和管理脚本；
- 在最终 `main()` 入口之前插入 RAM 钩子，并保存原始的 `TaskManager.run_cmd`（v0.5.1 顶部还有一个 bootstrap 用的 `__main__` 守卫，安装器会跳过它）；
- 在 Studio 界面中加入 RAM 胶囊按钮和面板；
- 在 `<your path>\_backup\tela-ram-weights-<timestamp>\` 下创建备份；
- **不会**修改 `studio_config.json`，也**不会**安装助手计划任务或 OSFMount。

`-DryRun` 只显示将要进行的改动；`-WithTests` 还会把四个不依赖 GPU 的自测脚本复制到 `<your path>\scripts\`（三个 Python + 一个 Node 假 DOM 面板测试）。

**3. 安装内存盘助手（需要管理员权限）。**

以管理员身份打开 PowerShell，执行 Studio 目录中的脚本：

```powershell
powershell -ExecutionPolicy Bypass -File "<your path>\scripts\install-ram-weights-helper.ps1"
```

如果 OSFMount 安装在非默认位置：

```powershell
powershell -ExecutionPolicy Bypass -File "<your path>\scripts\install-ram-weights-helper.ps1" -OsFmountPath "<your OSFMount path>\osfmount.com"
```

脚本会为当前用户注册一个以最高权限运行的 Windows 计划任务 `TelaRamDiskHelper`，在 `C:\ProgramData\TelaRamDisk\helper.json` 中写入需要令牌鉴权的本机回环配置，并添加一条只允许本机回环的防火墙规则。助手只接受 `status`、`mount(size)` 和 `unmount` 三种请求，不接受任意命令或路径，也只操作它自己管理的、卷标固定的内存盘。

**4. 启动 Studio，打开 RAM 面板。**

重启 Studio。顶部工具栏会多出一个 RAM 胶囊按钮。窗口较窄时，Studio 的布局可能把按钮文字截短，但悬停仍能看到完整标题，点击也仍可打开面板。面板会显示主机内存、提供方状态、实测基线、工作集、上次决策和操作按钮。

**可选测试。**

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -StudioRoot "<your path>" -WithTests
& "<your path>\python_embeded\Scripts\python.exe" "<your path>\scripts\ram-weights-selftest.py"
& "<your path>\python_embeded\Scripts\python.exe" "<your path>\scripts\ram-weights-helper-selftest.py"
& "<your path>\python_embeded\Scripts\python.exe" "<your path>\scripts\ram-weights-native-hook-selftest.py"
node "<your path>\scripts\ram-weights-panel-selftest.js"
```

安装器自带的纯函数测试可以从发布包目录运行：

```powershell
& "<your path>\python_embeded\Scripts\python.exe" tests\test_installer.py
```

**卸载。**

先以管理员身份运行助手卸载脚本，再卸载 Studio 补丁：

```powershell
powershell -ExecutionPolicy Bypass -File "<your path>\scripts\uninstall-ram-weights-helper.ps1"
powershell -ExecutionPolicy Bypass -File .\install.ps1 -StudioRoot "<your path>" -Uninstall
```

不再需要 OSFMount 时，请自行卸载它。卸载 Studio 补丁会移除钩子、界面和模块，但会保留助手脚本，方便之后卸载助手计划任务；如果某个注入块无法被精确移除，`install.py --uninstall` 会给出警告。

**Studio 升级。** 升级会覆盖 `app.py`、`index.html`，也可能覆盖脚本。升级后需要重新运行 `install.ps1`，并确认目标 Studio 版本仍受支持。v0.2.1 针对 Studio v0.5.1 测试过；v0.4.15 不在本轮验证范围。

### 使用方式与可调参数

#### Studio 界面

**快速测试建议：** 首次验证或调整内存安全线时，推荐先用低分辨率短试片（例如 2.5 秒 / 0.5 MP）跑一轮，以便尽快测出本机内存峰值并确认基线记录、挂载与缓存命中链路；全长任务的负载通常更大，首次仍会按实际负载重新校准一次。

1. 点击顶部工具栏的 RAM 胶囊按钮，打开面板。
2. 选择**装载策略**：`auto`（默认）、`both`、`te` 或 `dit`。
3. **内存盘目录**留空时使用助手管理的内存盘；填入已挂载内存盘的根目录时使用现成内存盘，本插件不会挂载或卸载它。
4. **保留内存**填 `0` 表示自动：取主机总内存的 12.5%，且不少于 4 GiB；填非零值时也会被限制为至少 4 GiB。
5. 点击**保存选项**，再点击**启用**。
6. 开始生成。**首个模型族的第一次运行会走磁盘并记录内存基线与负载包络**；之后同模型族、包络内的任务才会尝试挂载并使用内存盘。更换源视频的尺寸/帧数/音频模式不会单独触发重校准；明显更大的负载首次仍会再校准一次。开启/关闭二采（`--latent-upscaler`）不会换模型族：有同阶段基线时优先用，只有一采基线时按保守的二采安全余量估算并直接尝试装载。
7. 面板会显示模式、提供方、主机内存、基线数量（模型族数 / 仅精确匹配数）、最近一次测得的私有工作集/提交内存/共享工作集峰值及负载、工作集和形如 `V:\` 的挂载路径、已复制文件、基线匹配（同族复用/同权重族阶段复用/精确命中/未覆盖/本次负载）与上次决策。
8. 点击**卸载工作集**或**关闭**会释放内存盘；Studio 正常退出，或启动时清理已失效的 PID，也会释放。

**已装载工作集复用：** 如果当前工作集已挂载且文件与候选方案一致，规划器会直接复用它，不重复计入卷大小；允许有效保留量比配置低最多 1 GiB（且不低于 4 GiB），避免任务结束后宿主内存波动导致降级为 TE 或卸载重拷。测试机因任务后空闲约 46.8 GiB，把 `ram_weights_reserve_gb` 设为 6.0（自动值 8 GiB）；默认仍是 `0` = 12.5%、最低 4 GiB。

**一采/二采阶段切换（v0.2.1）：** 加/减二采只多出 `--latent-upscaler` 参数，checkpoint、文本编码器、LoRA、量化都没变，因此不会被视为换权重族。规划器用 `base_family` 找同权重族的一采/二采基线：当前是二采时优先用覆盖的二采基线；只有一采基线时按保守的二采安全余量（峰值 ×1.8 且至少 +2 GiB，`scale>1.5` 再放大）估算后直接尝试装载。当前是一采而只有二采基线时，直接沿用二采峰值（偏保守），不再校准。只有估算后仍未通过内存/Commit 门控，才回退一次磁盘校准；本次结果会记录为独立基线，之后同配置/同阶段直接命中。旧的二采基线没有 `base_family`，反向切换到一采新模式时首次可能校准一次，该二采配置再成功跑一次即补写。

面板文案为中文，因为目标 Studio 部署使用中文界面；英文 README 描述的是同一组控件。

#### 管理 CLI

`<your path>\scripts\ram-weights.ps1` 在 Studio 运行时通过 HTTP API 工作，在 Studio 停止时直接读写 `studio_config.json`：

```powershell
powershell -ExecutionPolicy Bypass -File "<your path>\scripts\ram-weights.ps1" -Status
powershell -ExecutionPolicy Bypass -File "<your path>\scripts\ram-weights.ps1" -Enable
powershell -ExecutionPolicy Bypass -File "<your path>\scripts\ram-weights.ps1" -Disable
powershell -ExecutionPolicy Bypass -File "<your path>\scripts\ram-weights.ps1" -Plan auto
powershell -ExecutionPolicy Bypass -File "<your path>\scripts\ram-weights.ps1" -ReserveGB 8
powershell -ExecutionPolicy Bypass -File "<your path>\scripts\ram-weights.ps1" -Unload
```

| 参数 | 含义 |
|---|---|
| `-Status` | 显示配置、提供方、主机内存、基线和当前工作集 |
| `-Enable` / `-Disable` | 打开或关闭原生 RAM 权重缓存 |
| `-Plan auto\|both\|te\|dit` | 装载策略，默认 `auto` |
| `-ReserveGB N` | 手动设置保留内存；`0` 表示自动 |
| `-MountRoot PATH` | 使用已挂载的内存盘目录 |
| `-Unload` | 释放工作集（需要 Studio 正在运行） |
| `-Port N` | 指定 Studio 端口；通常会自动发现 |

**关于 `-auto`、`-force`、`-healthy-line` 这几个名称：** 实际 CLI 用 `-Plan auto` 表示自动选择；内存安全线中只有保留内存需要手动调整，用 `-ReserveGB` 设置。**没有 `-force` 开关，也无法绕过内存安全线**：只有“内存盘 + 实测峰值 + 保留内存”放得下时才会装载，否则回退到磁盘。唯一带强制意味的操作是助手的安全回退：正常卸载失败后，助手会对自身空闲、卷标固定的内存盘改用 OSFMount `-D`；这不是规划器层面的强制开关。

本发布同样**没有独立的 `tela-ram` 包装命令**；渲染仍由 Studio 调用官方 `tela render`。在终端中手动执行的 `tela render` 不会被拦截。

#### 配置项

`studio_config.json` 中新增了以下可选键（省略时使用默认值）：

| 键 | 默认值 | 说明 |
|---|---|---|
| `ram_weights_enabled` | `false` | 启用原生 RAM 权重缓存 |
| `ram_weights_plan` | `auto` | `auto`、`both`、`te`、`dit` |
| `ram_weights_reserve_gb` | `0` | `0` 表示自动（12.5%，至少 4 GiB）；非零值也至少为 4 GiB |
| `ram_weights_mount_root` | `""` | 空 = 助手自动挂载；非空 = 已有内存盘根目录，本插件不会挂载或卸载它 |

Studio HTTP API（界面和管理脚本会使用）：

- `GET /api/ram-weights/status`
- `POST /api/ram-weights/set` — `{"enabled": true|false}`
- `POST /api/ram-weights/plan` — `{"plan": "auto|both|te|dit", "reserve_gb": N, "mount_root": "..."}`
- `POST /api/ram-weights/unload`

#### 内存安全线

使用由助手管理的内存盘时，规划器要求：

```text
可用主机内存 >= 内存盘字节数 + 实测私有工作集峰值 + 保留内存
```

同时检查提交内存余量。对于外部或预先挂载的内存盘，只检查该盘的空闲空间、进程峰值和保留内存，绝不会卸载外部内存盘。上述条件中只有 `reserve` 可以配置；实测峰值来自同模型族已校准基线的最大值：本次负载的帧数与像素帧不超过基线 5%、参考图像素不超过 10% 时直接复用，超出部分按峰值×1.5 加安全量；只有跨音频模式（源视频有无音轨）的基线可用时再加 1 GiB，并优先采用同音频模式基线。明显超出包络的负载会先走一次磁盘校准。

若当前工作集已经挂载且文件与候选一致，规划器不会重复计入卷大小：允许有效保留量比配置低最多 1 GiB（不低于 4 GiB）直接复用，并在面板“内存账”中按“当前可用 + 当前卷”显示。

`auto` 会依次尝试 `both`、`te`、`dit`，采用第一个通过检查的方案；如果都不通过，就走磁盘，并在面板和日志中记录原因。`both`、`te`、`dit` 只是指定候选方案，不是强制开关。

### 工作原理

- **Studio 集成**：安装 `studio\ram_weights.py` 和四个钩子块。模块导入时，`capture_native` 会保存原始的 `TaskManager.run_cmd`。RAM 关闭时交给原有实现。
- **命令识别**：只处理 `tela render`；读取显式写出的 `--checkpoint` 和 `--text-encoder`（支持 `--flag value` 与 `--flag=value`），并解析到模型根目录下的实际文件。`--preset` 等间接引用不处理。
- **模型族与负载包络**：按「运行时/exe + 模型文件 + 量化/LoRA/管线参数」形成模型族（`--ref`/`--size`/`--frames`/`--duration`/`--audio` 以及 `--steps`/`--sampler`/`--knots`/`--shift` 不参与族键）；尺寸、帧数、参考素材、音频模式等作为负载包络。改变量化、LoRA、Latent 放大倍率、SeedVR2、refmod、cuda-graph、VRAM 预算等会换族，需要重新校准。
- **首次运行即校准**：没有基线的模型族会按原样走磁盘；后台采样器读取新 tela 进程的私有工作集、工作集、共享工作集和提交内存峰值，把峰值、模型族与负载描述写入 `logs\ram-weights-history.json`。精确签名（v2）会额外忽略提示词、负面提示词、随机种子、输出路径和每次生成的临时文件（换人 guide、inpaint 补齐、故事板 JSON、stage2_tmp 等）；同族负载只要在包络内，即使源素材/画幅不同也可以复用，不再要求精确同一配置。v0.1.0 的旧基线（无 `signature_version`）只保留审计、不参与匹配。
- **方案选择**：后续运行会读取主机当前可用内存，用精确基线或同模型族包络内基线的最大实测峰值，逐个检查候选方案是否满足“内存盘 + 峰值 + 保留内存”以及提交内存余量，再选出所请求的或自动选择的子集。如果存在由 `text=int4`/nvfp4 生成的 `TELA_CACHE` 量化缓存，文本编码器（TE）源文件可能就不需要复制，因为任务实际读取的是生成后的缓存。
- **已装载复用**：如果当前工作集已挂载且文件与候选一致，规划器允许保留量最多比配置低 1 GiB（不低于 4 GiB）直接复用，避免因任务后宿主内存波动导致不必要的降级或重拷。
- **提供方**：内存盘目录为空时，插件会通过已安装的计划任务助手挂载一个固定卷标的 OSFMount 内存盘，卷大小为所选文件加上少量暂存开销。客户端会把自己会话中的盘符和注册表中的网络映射发给助手；助手还会扫描自己会话的盘符、`HKCU\Network`、安装用户的注册表以及文件系统盘符，选择空闲的本地盘符，不会占用已映射的网络盘。助手会写入 `.tela_ramdisk_owner` 标记，授予当前用户访问权限，并返回根路径。
- **复制**：优先使用 `CopyFileExW` 和 `FILE_FLAG_NO_BUFFERING`，失败时回退到普通缓冲复制。复制过程会校验文件大小、修改时间以及文件头尾各 1 MiB，以保护 tela 的缓存键。有效的工作集会跨任务复用，不会重复复制；在显式卸载、关闭缓存、工作集不兼容、Studio 退出或清理已失效的 PID 时释放。
- **执行**：只把 `--checkpoint` 和 `--text-encoder` 改写成 `V:\tela_ram_weights\...`（盘符会变化）。仍然会启动官方 `bin\tela.exe render` 命令，保留 `--preview on` 和 HUD 路径，Studio 仍按原样解析官方 HUD。
- **不修改驱动或引擎**：不修改 tela 二进制和 serve API；内存盘由单独安装的 OSFMount 创建。提供方出错、没有基线或内存安全线不通过时，会自动回退到磁盘。
- **生命周期**：工作集会在同一组 Studio 任务序列中保持有效；不支持多个 Studio 共享，设计上假定同一时刻只有一个 Studio 在写入。

### 实际执行流程与可观察现象

1. **启用 RAM 缓存**：Studio 写入 `ram_weights_enabled=true`；此时还不会挂载内存盘。
2. **新模型族的第一次任务**：面板可能显示校准尚未完成，已记录的基线数量在任务完成前不会变化。官方 CLI 从原始模型路径运行；你会看到正常的 tela HUD（块加载、编码、采样、解码），但**不会出现新的内存盘**，因为该模型族还没有内存基线。采样器会在进程结束后记录峰值与负载元数据。
3. **下一次同族包络内的任务（或同配置）**：如果方案通过检查，助手会挂载一个新的本地卷。在“此电脑”中，它会显示为一个普通本地盘，盘符动态分配（本次实测为 `V:`）；卷标在本机显示为 `TelaRamWeig`（OSFMount 格式化时截断了更长的配置标签），根目录包含 `.tela_ramdisk_owner` 和 `tela_ram_weights\`。首次使用该方案时还会复制选中的文件；Studio 面板会显示模式、卷大小、文件、挂载位置与基线匹配（同族复用/精确命中）。随后 tela HUD 会显示官方加载过程；日志中记录的命令行会包含 `--checkpoint V:\tela_ram_weights\...` 和 `--text-encoder V:\tela_ram_weights\...`。
4. **之后的同族/同配置任务**：复用工作集，不再卸载、不再重拷。v0.2.0 实测中，首次复制/校验 25.17 GiB 工作集约 49 秒；任务结束后工作集保留，下次同配置直接复用。渲染仍会启动新的 tela 进程，区别在于权重文件已经在内存里，而不是从模型盘读取。
5. **方案不通过或助手不可用**：不会挂载内存盘，任务会回退到磁盘。面板中的“上次决策”和 `logs\ram-weights.log` 会说明原因（例如没有基线、OSFMount 不可用、主机内存不足、提交内存余量不足或旧工作集不兼容）。这是设计好的回退，不是渲染错误。
6. **释放**：点击卸载或关闭、Studio 正常退出，或清理已失效的 PID 时，内存盘会被卸载。本次实测中，正常卸载因卷上仍有 Windows 句柄而失败；助手随后对自身空闲、卷标固定的内存盘改用 `-D` 回退卸载，`V:` 从“此电脑”中消失，OSFMount 卷也不再存在。
7. **异常退出后**：助手计划任务会保留；下次 Studio 启动时会扫描已失效的 PID 并释放遗留的工作集。空闲时助手只是本机回环服务，不会占用模型权重。

仓库中的真实面板截图 [evidence/studio-ram-panel.png](evidence/studio-ram-panel.png) 来自 v0.1.0；v0.2.0 面板新增模型族/仅精确匹配数、最近实测负载、基线匹配与内存账行，详见下方实测。

### 使用的工具与测试环境

| 工具/项目 | 作用 | 链接 |
|---|---|---|
| Sfumato `tela` | 官方原生 CUDA CLI 渲染器；本插件只改写两个显式参数 | [sfumato-ai/tela](https://github.com/sfumato-ai/tela) |
| Tela-H3-Studio | 本地 Windows 工作台；本包修改它的任务运行器，并添加 RAM 界面 | [panxxpan/Tela-H3-Studio](https://github.com/panxxpan/Tela-H3-Studio) |
| PassMark OSFMount | Windows 内存盘/镜像挂载驱动和命令行工具；**不随包分发** | [PassMark OSFMount](https://www.osforensics.com/tools/mount-disk-images.html) |
| ImDisk | OSFMount 驱动部分代码的历史来源；厂商 Readme 针对这部分带有 MIT 声明 | [ImDisk](https://www.ltr-data.se/opencode.html/#ImDisk) |
| Windows PowerShell | 助手安装/卸载、管理脚本 | Windows 内置 |
| Python | `studio/ram_weights.py`、安装器、测试 | Studio 自带的 Python 3.10.7 |
| .NET csc | 仅用于不依赖 GPU 的测试，用来编译模拟的 `tela.exe` | Windows SDK / .NET Framework |

《OSFMount 用户指南》内含 PassMark EULA；本项目不分发该指南或厂商二进制。

| 项目 | 值 |
|---|---|
| 操作系统 | Windows 10 22H2，build 19045，x64 |
| CPU | AMD Ryzen 7 5800X3D，8 核 / 16 线程 |
| 主机内存 | 64 GB（操作系统可见 63.91 GiB） |
| GPU | NVIDIA GeForce RTX 4080，16 GB（16376 MiB），驱动 621.47 |
| Python | 3.10.7 |
| PowerShell | Windows PowerShell 5.1 |
| Tela-H3-Studio | v0.5.1 |
| tela | v0.5.21 官方 cu134，`bin\tela.exe` |
| OSFMount | v3.3.1000，由用户自行安装 |
| 后台负载 | DSH、Edge/WebView、微信 WebView 在运行；各次测试期间 GPU 利用率约 17–74% |

计时结果不是受控基准：GPU 并非空闲，测试目标主要是功能和内存验证。

### 本机实测

**v0.2.1（2026-12-16，Studio v0.5.1）—— 一采/二采阶段切换修复**

- **现象**：一采（`latent_upscaler=off`，INT4 ref2va + Pika，512×224 / 141f，`audio=generate`）02:57 磁盘校准 5.15 GiB → 02:59 RAM 命中记录 5.23 GiB；03:05 打开二采（`lms_v01`，refine，x1.5）后被当成新族，释放 `V:` 并进入磁盘校准；03:07 重跑校准记录 5.89 GiB，之后才恢复 RAM。
- **定位**：两条命令逐项对比只差 `--latent-upscaler h3_upscaler_lms_v0.1.safetensors:denoise=0.45:x1.5`；二采族 `47e9c9e2…` 去掉该项后的族键 `5664f856…` 与一采基线 `465f3656…` 的族键完全一致，Studio 并未换权重。二采峰值确有上升（同负载 5.23→5.89 GiB，约 1.13×；此前 1.5MP 全长一采 8.49 GiB、二采 13–14 GiB，约 1.3–1.4×），所以不能裸合并。
- **修复**：新增 `base_family` 与同权重族阶段兄弟匹配；仅有覆盖的一采基线时，二采用保守安全余量（峰值 ×1.8 且至少 +2 GiB，`scale>1.5` 再放大）直接走 RAM，不再释放工作集或校准；二采基线优先。日志/面板新增 `match=stage` 与“同权重族阶段复用 / 二采余量 ×1.8”。历史/状态重放（只保留一采 5.23 GiB 基线、去掉二采条目，真实 `V:` 工作集，释放/暂存替换为哨兵）：`match=stage`、保守峰值 9.41 GiB、卷 25.17 + 峰值 9.41 + 保留 6.0 = 40.58 GiB ≤ 可用 48.9 GiB、`plan both`、未释放/未重拷。
- **验证范围**：v0.2.1 未新增全长 GPU 运行；上表为非 GPU 测试与上述真实历史/状态重放，真实二采 5.89 GiB 低于保守估计 9.41 GiB。生产 Studio 重启后即可用相同低分辨率配置切换验证。

**v0.2.0（2026-12-16，Studio v0.5.1）—— 同模型族包络复用验证**

- **全长换人**：INT4 ref2va DiT + INT4/w4a8 文本编码器 + Pika LoRA + Latent 3d_conv refine，141 帧 / 1632×928，`audio forced`。它与已校准的 soyo04（158 帧 / 1408×1056 / forced，峰值 14.30 GiB）同属一个模型族、负载更小（235M → 214M 像素帧），所以**没有重新校准**，直接沿用 14.30 GiB 包络基线。
- 规划：卷 25.17 + 峰值 14.30 + 保留 8.0 = 47.47 GiB ≤ 当时可用 48.3 GiB；日志记录“匹配：同模型族基线（1 组）”，`tela` 命令行改用 `V:\tela_ram_weights\...`。复制/校验 25.17 GiB 约 49 秒；`enc 7.7 s · dit 1061.4 s · dec 29.1 s`；总耗时 20 分 06 秒，产出 2432×1408 / 134 帧。任务结束记录峰值 14.30 GiB / commit 27.35 GiB，`state=ram_ok`。
- 任务后工作集保留在 `V:`（25.17 GiB）；不卸载/不重拷的只决策探测确认下次同配置 `loaded_reuse=true`、`plan both`、有效保留 7.38 GiB。测试机把 `ram_weights_reserve_gb` 设为 6.0（自动 8 GiB 时，任务后约 46.8 GiB 空闲会让 fresh `both` 差约 0.6 GiB）。
- 说明：全长任务由 DiT 计算主导（约 1061 秒），RAM 轨主要降低权重加载/encode（磁盘轮约 30 秒 → RAM 轮 7.7 秒）并避免重复读 25 GiB 权重，不缩短扩散计算；短片的加载收益更明显。
- **3 秒 soyo03 配置**（INT8 Singularity + INT4 TE，v2 修复后）：首次磁盘校准 64.2 秒；命中基线后 RAM `te` 装载/复用 124 秒 → 116 秒。
- **边界行为**：`158f / 1.49MP` 基线可以覆盖 `141f / 1.51MP`（像素帧 235M ≥ 214M）；`200f / 1.51MP` 超出包络时按设计先磁盘校准一次；同负载改 `audio=generate` 时若只命中异音频基线，峰值加 1 GiB。

**v0.1.0 历史实测（2026-12-15，Studio v0.4.15）**

**成功路径：INT4 fl2va DiT + INT4/w4a8 文本编码器 + turbo 8 步 LoRA，时长 2.5 秒、约 0.5 MP（928×544，56 帧）。** 文本编码器文件为 `qwen3vl_32b_minimax_h3_int4.safetensors`。

| 运行 | 总耗时 | DiT 加载 | 说明 |
|---|---:|---:|---|
| 磁盘校准 | 56.2 秒 | 23.7 秒 | 基线：私有工作集 5.01 GiB，提交内存 17.90 GiB |
| 首次使用内存盘 | 84.3 秒 | 2.3 秒 | 挂载 25.2 GiB 内存盘，首次复制 25 GiB |
| 补拍证据 | 80.2 秒 | — | 相同的命令签名；截图在本次运行后截取 |
| 内存盘复用 | 28.2 秒 | 1.8 秒 | 不复制，复用工作集 |

- 内存盘运行的私有工作集峰值为 5.09–5.10 GiB；提交内存峰值为 17.91 GiB；共享映射约 15.7 GiB。
- 内存安全线的判断使用私有工作集峰值，不把可回收的共享文件页当作不可回收占用。
- 这些数据不是相同随机种子、相同后台负载下的严格基准；主要证据是 DiT 加载阶段从 23.7 秒降到约 1.8–2.3 秒，以及面板中的工作集状态。

**64 GB 机器上未通过内存安全线的组合。** 以下组合都没有实际挂载，也没有绕过检查。

| 组合 | 磁盘运行 | 私有工作集峰值 | 内存盘需求 | 可用内存 | 结果 |
|---|---:|---:|---:|---:|---|
| INT8 DiT Singularity + INT8 文本编码器 | 144.3 秒 | 11.98 GiB | both：45.70 + 11.98 + 7.99 = **65.67 GiB** | 48.66 GiB | 未装载 |
| INT8 DiT + INT4 文本编码器 | 64.2 秒 | 11.88 GiB | both：33.91 + 11.88 + 7.99 = **53.77 GiB** | 48.52 GiB | 未装载 |
| INT8 DiT + INT4 文本编码器，`--preload-codecs on`，仅 DiT | 104.2 秒 | 24.80 GiB | 19.92 + 24.80 + 7.99 = **52.71 GiB** | 49.84 GiB | 未装载 |
| INT8 DiT + INT8 文本编码器，`--preload-codecs on`，仅 DiT | 170.3 秒 | 26.42 GiB | 19.92 + 26.42 + 7.99 = **54.33 GiB** | 49.84 GiB | 未装载 |

上述未通过内存安全线的组合都基于 INT8 Singularity + Pika LoRA；测试针对的是模型与量化组合，不是 LoRA 性能对比。未启用 `--preload-codecs on` 的 INT8 组合中，私有工作集峰值只有 11.88–11.98 GiB。单次 `tela render` 中的 `--preload-codecs on` 会把私有工作集抬到 24.80–26.42 GiB，文本编码器仍要每次从磁盘读入；它不是跨任务的主机缓存。

![Tela Studio RAM 权重面板](evidence/studio-ram-panel.png)

*真实测试实例中的面板（v0.1.0 截图），仅裁剪到面板本身。图中显示挂载于 `V:\` 的 25.2 GiB 工作集、5 组实测基线以及内存盘决策；v0.2.0 面板新增模型族/仅精确匹配数、最近实测负载、基线匹配与内存账行。无关的 Studio 内容均已排除。*

更多数据和脱敏后的原始摘录：

- [evidence/measurements.md](evidence/measurements.md)
- [evidence/native-command-excerpt.txt](evidence/native-command-excerpt.txt)
- [evidence/ram-weights-log-excerpt.txt](evidence/ram-weights-log-excerpt.txt)
- [evidence/test-results.txt](evidence/test-results.txt)

在全新的 Tela-H3-Studio v0.5.1 副本上安装后，不依赖 GPU 的验证结果如下：

| 测试 | 结果 |
|---|---:|
| `ram-weights-selftest.py` | 67 项通过 / 0 项失败 |
| `ram-weights-helper-selftest.py` | 2 项通过 / 0 项失败 |
| `ram-weights-native-hook-selftest.py` | 10 项通过 / 0 项失败 |
| `ram-weights-panel-selftest.js`（`node`） | 6 项通过 / 0 项失败 |
| `test_installer.py` | 6 项通过 |

`-Uninstall` 也做了验证：移除钩子、面板、模块和已安装测试后，`studio/app.py` 与 `studio/static/index.html` 与干净 v0.5.1 逐字节一致。

### 尚未完成与未验证的事项

- **没有做物理磁盘字节计数器的 A/B 对照。** 现有证据是端到端耗时、tela HUD 加载阶段数据和内存盘工作集状态；在桌面空闲、文件缓存已清空的条件下比较 `PhysicalDisk\Disk Read Bytes` 的受控实验尚未进行。
- **没有做固定随机种子的逐帧一致性测试。** 两条路径运行同一个官方 CLI，但尚未用帧 PSNR 或哈希证明内存盘与磁盘的输出逐帧一致。
- **没有做强制内存压力的换页测试。** PassMark 文档称，OSFMount v2+ 在挂载时有足够空闲内存的情况下，会将内存盘保留在物理内存中；本机观察到相应的内存变化，但没有人为耗尽内存来测试页面文件。
- **没有真正挂载超出安全线的组合。** 上表中的 INT8 和 preload 组合都在规划或计算阶段就停止了，没有绕过检查去演示内存耗尽（OOM）。
- **没有独立启动器。** 没有 `tela-ram` 包装命令；只有 Studio 插件和管理 CLI。
- **没有“此电脑”截图。** 盘符通过助手日志和面板确认；本包只附带 RAM 面板截图。
- **没有与 tela 原生 warm serve 做受控 A/B。** 本发布只验证了磁盘与内存盘两条路径。
- **v0.2.1 没有新增全长 GPU 运行。** 一采/二采阶段复用由非 GPU 测试与真实历史/状态重放验证；真实二采峰值来自 03:07 的 5.89 GiB 校准记录。
- **没有验证其他 GPU/主机版本。** 只测试了上表机器；其他显卡、Studio 版本或 Windows 版本可能需要重新校准或调整安装器依赖的插入点。
- **没有测试多个 Studio 共享。**
- **尚未配置自动化 GitHub CI。**

### 已知限制与不足

- **主机内存门槛更高。** tela 原本依赖文件映射的流式加载，在主机内存低得多的情况下也能运行；本插件则改用完整内存盘 + 实测私有工作集峰值 + 保留内存的方案，64 GB 上双 INT8 和混合 INT8 都无法完整容纳。
- **不是常驻服务的替代品。** 本插件优化的是每个新 `tela render` 进程的重复磁盘 I/O；tela 原生 warm serve 在热态下可能更快。本插件不修改或取代 tela 原生 warm serve。
- **首次更慢。** 新模型族或明显超出包络的第一次负载会走磁盘校准；方案通过检查后首次使用时，还要复制选中的文件（本次 25.17 GiB，约 49 秒）。收益来自之后的复用。
- **只改写显式路径。** `--preset`、间接模型引用、LoRA、VAE、分词器和参考图仍从原位置读取，输出路径也保持不变；通过 `--preset` 引用的权重仍从磁盘读取。
- **族键与包络边界。** 更改模型、量化、LoRA、SeedVR2、refmod、cuda-graph、VRAM 预算等会换族并需要重新校准；同族内换源视频、画幅、帧数、参考素材在包络内可复用，超出包络（帧/像素帧 >5%、参考图像素 >10%）或仅跨音频模式可用时按规则加安全量或重新校准。提示词、负面提示词、随机种子、输出路径和每次生成的临时文件会被忽略。一采/二采切换及 Latent 倍率变化现在按同权重族阶段复用：二采安全余量是启发式（×1.8 / 至少 +2 GiB，倍率 >1.5 再放大），宁可高估；高估后仍未通过门控则回退校准。旧二采基线没有 `base_family`，反向“二采→一采新模式”首次可能校准一次，该二采配置再跑一次即补写。
- **量化缓存的处理。** 使用 `text=int4`/nvfp4 且已存在由量化流程生成的 `TELA_CACHE` 缓存时，文本编码器源文件可能不再值得复制，因为任务实际读取的是缓存。
- **校准与共享前提。** 假定同一时刻只有一个活跃的 Studio；不共享工作集；采样测量的是进程峰值，不对 WDDM/GPU 共享的主机内存逐项归因，余量由保留内存覆盖。
- **OSFMount 是外部依赖。** 需要管理员安装并注册计划任务；助手是特权服务，但只监听本机回环地址、需要令牌鉴权、卷标固定，不接受任意路径。不支持非 Windows 系统。
- **内存盘是可见的。** 激活时会在“此电脑”中显示为普通本地盘；本机的 OSFMount 格式化工具把配置的标签截断成了 `TelaRamWeig`。不要把它当作持久磁盘，它只保存临时模型副本。
- **卸载可能需要回退。** Windows 索引或杀毒软件可能短暂持有刚格式化卷的句柄；正常 `-d` 卸载失败后，助手会对自身管理、卷标固定且处于空闲状态的卷改用 `-D`，仅限本插件卷且仅在正常卸载失败后。
- **顶部工具栏的胶囊按钮布局。** 1440 px 测试窗口下，Studio 自身布局会压缩顶部工具栏的按钮，RAM 胶囊可能只显示短前缀；悬停提示和点击区域仍在。面板截图不受影响。本发布的界面为中文。
- **没有能绕过内存安全线的 `--force`。** 超出内存安全线就回退磁盘；想降低安全余量，只能调整文档中说明的保留内存，不能绕过检查。
- **Studio 升级会覆盖补丁。** 升级后需要重新安装；安装器依赖的插入点可能改变。
- **OSFMount 的再分发未获许可。** 本插件有意不包含；要捆绑必须先取得 PassMark 书面许可。
- **预览状态。** v0.2.1 只在上述机器和 Studio v0.5.1 上验证过；v0.4.15 未在本轮复测。

### 代码来源（AI Agent）

核心实现（`studio/ram_weights.py`、助手和安装脚本、RAM 界面片段、测试以及本文档初稿）由 **DeepSeek Harness**（使用 `deepseek-flash` 模型的 AI 编码代理）在人类维护者的指导和审查下生成，并在上述机器上验证。人类维护者对仓库、技术审查、许可证、支持和后续改动负责。此处明确披露；请不要把代码视为由人类独立编写，或经过第三方审计。

### 合规说明：不随包分发 OSFMount

以下内容属于工程合规讨论，**不构成法律意见**。

OSFMount 是 PassMark Software 提供的免费工具，但“免费”不等于“可以再分发”。本机安装的 OSFMount 3.3.1000 所附的 `Readme.txt` 包含：

- `Copyright (C) 2010-2026 PassMark Software` 与 `All Rights Reserved`；
- 针对 ImDisk 衍生部分（ImDisk-derived portions）的 MIT 风格许可声明。

OSFMount 用户指南的第 4 部分还包含完整的 PassMark 最终用户许可协议（EULA）。

这份 MIT 声明只适用于带有该声明的部分，不能被理解为对整个 PassMark OSFMount 产品的再分发授权。本机已安装的文件中未发现允许重新打包 OSFMount 安装器、可执行文件、驱动或帮助文件的明确授权。因此：

- **本仓库及发布附件不包含 OSFMount**，也不包含它的安装器、`osfmount.com`、`osfmount.sys` 或厂商文档。
- `scripts/install-ram-weights-helper.ps1` 只检查本机是否已安装 OSFMount；如果找不到，会中止并提示用户安装。用户需要自行从 PassMark 的官方页面安装并接受其 EULA。
- 如果希望将 OSFMount 与本插件一起分发，必须先取得 PassMark 针对具体版本和文件的**书面许可**，并随附厂商的完整许可证和声明。不要把 ImDisk 部分的 MIT 文本当作整个产品的授权。

Tela-H3-Studio 使用 **Source-Available Community License, Version 1.0**；本插件的集成补丁是该项目的修改与扩展，因此同样沿用该许可证，并保留原版权、标注修改。它并非经 OSI 认可的开源许可证，并设有商业使用门槛。tela 使用 **Business Source License 1.1**；本仓库不包含 tela 的二进制、源码或模型权重。tela、Studio、OSFMount 和模型权重均由用户按各自许可证获取。

详细讨论和官方链接见 [COMPLIANCE.md](COMPLIANCE.md)。

### 与其他仓库的关系

- **[Tela-H3-Studio](https://github.com/panxxpan/Tela-H3-Studio)**：宿主应用。本发布是针对 Studio v0.5.1 的插件补丁（v0.1.0 面向 v0.4.15），不是 fork；其 `app.py`/`index.html` 钩子带有标记；集成代码沿用该项目的 Source-Available Community License, Version 1.0。上游未对本插件作出认可或背书。
- **[sfumato-ai/tela](https://github.com/sfumato-ai/tela)**：官方引擎与 CLI；本仓库不包含引擎二进制或源码，只调用用户已有的官方安装。tela 使用 Business Source License 1.1，用户需遵守其条款。
- **OSFMount / PassMark**：内存盘驱动和命令行工具；不包含，由用户自行安装。见 [COMPLIANCE.md](COMPLIANCE.md)。


### 许可证

本插件及其修改使用 **Source-Available Community License, Version 1.0**（参照 Sfumato Source-Available Community License v1.0），与 Tela-H3-Studio 相同。完整文本见 [LICENSE](LICENSE)。该许可证并非经 OSI 认可的开源许可证，并设有商业使用门槛。再分发时必须保留许可证和版权声明、标注修改，并继续受其商业使用门槛约束；原 Studio 的版权得到保留。本仓库不包含 tela 二进制、OSFMount 二进制、模型权重或用户生成的媒体。第三方细节见 [COMPLIANCE.md](COMPLIANCE.md)。
