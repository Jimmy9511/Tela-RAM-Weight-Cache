# Tela RAM Weight Cache v0.2.0 — 2026-12-16

[中文](#中文) · [English](#english)

**完整文档、安装步骤与证据见仓库中的 `README.md` / `README_EN.md` 与 `COMPLIANCE.md`。**

## 中文

### 本版重点

v0.2.0 修复了“换一段源视频就得重新校准、RAM 缓存看起来一直没生效”的问题，并把目标 Studio 升级到 **v0.5.1**。

- **同模型族 + 负载包络复用。** 新增模型族键（运行时 + 模型/量化/LoRA/管线参数；`--ref`、`--size`、`--frames`、`--duration`、`--audio` 以及 `--steps`/`--sampler`/`--knots`/`--shift` 不参与）和负载描述（帧数、像素帧、参考图像素、Latent 放大倍率、音频模式）。同族负载在包络内（帧/像素帧 ≤ 基线×1.05、参考图像素 ≤ 基线×1.10，超出部分按峰值×1.5 加安全量；仅跨音频模式可用时 +1 GiB）直接沿用该族最大实测峰值；明显更大的负载才需再磁盘校准一次。
- **精确签名 v2。** 继续忽略提示词、负面提示词、随机种子、输出路径和每次生成的临时文件（换人 guide、inpaint 补齐、故事板 JSON、stage2_tmp 等）；即使源视频尺寸/帧数/音频模式变化，只要同族包络覆盖就能复用。
- **已装载工作集复用容差。** 当前工作集已挂载且文件与候选一致时，允许有效保留量比配置低最多 1 GiB（不低于 4 GiB）直接复用，避免任务结束后宿主内存波动导致降级为 TE 或卸载重拷；面板内存账同步修正。
- **安装器适配 Studio v0.5.1。** 正确跳过顶部 bootstrap 用的 `__main__` 守卫，把 RAM 钩子插到最终 `main()` 之前（旧插入点会让钩子在 `TaskManager` 定义前执行而静默失效）；支持原地替换 v0.1.0 的胶囊/面板；`-Uninstall` 会连同插入留白一起清理，`studio/app.py` 与 `studio/static/index.html` 可逐字节还原干净文件。
- **界面与状态。** 面板新增模型族/仅精确匹配数、最近实测负载、基线匹配（同族复用 / 精确命中 / 同族未覆盖 / 本次负载）、内存账与同族说明；`state` 增加 `family` 匹配与 `loaded_reuse` 信息。
- **助手卸载超时。** `unmount` 客户端等待 20→150 秒（OSFMount 强制卸载实测约 35 秒）；取消任务不再笼统写作“校准渲染失败”。
- **保留量。** 测试机任务后未挂载时可用约 46.8 GiB，默认 auto（8 GiB）会让 INT4 `both` 差约 0.6 GiB；本机 `ram_weights_reserve_gb` 设为 6.0 GiB（默认仍为 0 = 12.5%，最低 4 GiB）。

### 兼容性与要求

测试环境：Windows 10 22H2、Tela-H3-Studio **v0.5.1**、tela v0.5.21（官方 cu134）、OSFMount 3.3.1000、RTX 4080 16 GB、64 GB 主机内存。v0.4.15 不在本轮验证范围。仅支持 Windows x64；安装助手需要管理员权限；本发布不包含 OSFMount、tela 二进制或模型权重。

### 安装与升级

```powershell
# 1. 自行从 PassMark 官方页面安装 OSFMount。
# 2. 关闭 Studio，应用补丁（无需管理员）：
powershell -ExecutionPolicy Bypass -File .\install.ps1 -StudioRoot "<your path>"
# 3. 以管理员身份打开 PowerShell，安装助手：
powershell -ExecutionPolicy Bypass -File "<your path>\scripts\install-ram-weights-helper.ps1"
# 4. 重启 Studio，打开顶部工具栏的 RAM 胶囊按钮。
```

从 v0.1.0 升级：

- 旧历史基线不参与 v0.2.0 匹配（无 `signature_version` 的条目保留审计）；**每个模型族首次使用需重新校准一次**。
- 关闭 Studio 后重新运行 `install.ps1`；安装器会替换旧面板/胶囊并更新模块，旧备份保留在 `_backup\tela-ram-weights-*`。
- Studio 正常退出会释放旧 RAM 工作集；升级后首次使用会重新挂载/复制。

`-WithTests` 会把四个非 GPU 测试脚本复制到 `<your path>\scripts\`（三个 Python + 一个 Node 假 DOM 面板测试）。详细参数与安全线见 README。

### 快速使用

推荐首次验证或调整内存安全线时，先用**低分辨率短试片**（例如 2.5 秒 / 0.5 MP）跑一轮，最快测出本机内存峰值并确认基线记录、挂载与缓存命中链路；全长任务的负载通常更大，首次仍会按实际负载重新校准一次（或复用同族更大的已校准基线）。

全局面板步骤：打开 RAM 胶囊 → 选择装载策略（`auto`/`both`/`te`/`dit`）→ 留空内存盘目录使用助手 → 保留内存填 `0` 自动或自定义（≥4 GiB）→ 保存并启用 → 生成。首个模型族首次运行走磁盘；之后同族包络内或同配置任务才尝试挂载内存盘。

### 验证摘要

非 GPU（在全新的 Studio v0.5.1 副本上安装后运行）：

| 测试 | 结果 |
|---|---:|
| `ram-weights-selftest.py` | 58 PASS / 0 FAIL |
| `ram-weights-helper-selftest.py` | 2 PASS / 0 FAIL |
| `ram-weights-native-hook-selftest.py` | 10 PASS / 0 FAIL |
| `ram-weights-panel-selftest.js`（`node`） | 5 PASS / 0 FAIL |
| `test_installer.py` | 6 tests passed |

`-Uninstall` 验证：移除后 `studio/app.py` 与 `studio/static/index.html` 与干净 v0.5.1 逐字节一致。

真实 GPU（RTX 4080，Studio v0.5.1，生产配置）：

- **全长换人**（INT4 ref2va + INT4/w4a8 TE + Pika LoRA + Latent 3d_conv refine，141 帧 / 1632×928，`audio forced`）：与已校准的 soyo04（158 帧 / 1408×1056 / forced，峰值 14.30 GiB）同族且负载更小，**没有重新校准**，直接沿用 14.30 GiB 包络基线。卷 25.17 GiB，`enc 7.7 s · dit 1061.4 s · dec 29.1 s`，总耗时 20 分 06 秒，产出 2432×1408 / 134 帧；任务结束记录峰值 14.30 GiB / commit 27.35 GiB，`state=ram_ok`。任务后工作集保留在 `V:`；只决策探测确认下次同配置 `loaded_reuse=true`、`plan both`、有效保留 7.38 GiB。
- **3 秒 soyo03 配置**（INT8 Singularity + INT4 TE）：磁盘校准 64.2 秒；命中基线后 RAM `te` 装载/复用 124 秒 → 116 秒。
- 全长任务由 DiT 计算主导，RAM 轨主要降低权重加载/encode（约 30 秒 → 7.7 秒）和避免重复读取 25 GiB，不缩短扩散计算。

### 已知限制 / 未完成项

- 预览版，只在上述机器与 Studio v0.5.1 上验证；v0.4.15 未复测。
- 首次装载仍会复制选中文件（本次 25.17 GiB 约 49 秒）；新模型族或明显超出包络的负载首次仍要磁盘校准。
- 更改模型、量化、LoRA、Latent 放大倍率、SeedVR2、refmod、cuda-graph、VRAM 预算会换族并需要重新校准。
- 本插件不替代 tela 原生 warm serve；没有独立 `tela-ram` 启动器；`--preset`/间接引用仍从磁盘读取。
- 尚未做物理磁盘计数器 A/B、固定随机种子逐帧一致性、强制页面文件压力测试。
- OSFMount 是需要管理员安装的外部依赖，本发布不重分发它。

### 代码来源 / 合规 / 许可

核心实现与文档由 **DeepSeek Harness**（`deepseek-flash` 模型）在人类维护者指导和审查下生成，详见 README 的“代码来源”。合规讨论见 `COMPLIANCE.md`；本发布不包含 OSFMount、tela 二进制或模型权重。许可证为 Source-Available Community License v1.0（沿用 Tela-H3-Studio）；tela 使用 BSL 1.1。

## English

### Highlights

v0.2.0 fixes the “every new source clip triggers another calibration / the RAM cache never seems to engage” problem and moves the tested target to **Studio v0.5.1**.

- **Model-family + payload-envelope reuse.** A family key (runtime + model/quantisation/LoRA/pipeline; `--ref`, `--size`, `--frames`, `--duration`, `--audio` and `--steps`/`--sampler`/`--knots`/`--shift` do not participate) and a payload descriptor (frames, pixel-frames, reference pixels, latent-upscaler scale, audio mode) are added. A same-family payload inside the envelope (frames/pixel-frames ≤ baseline ×1.05, reference pixels ≤ ×1.10, with a 1.5× peak uplift for any excess; +1 GiB when only a different-audio baseline covers it) reuses the family's maximum measured peak. A clearly larger payload still calibrates from disk once.
- **Exact signature v2.** Prompts, negative prompts, seeds, output paths and per-run scratch files (swap guide, inpaint padding, storyboard JSON, stage2_tmp, etc.) remain ignored; changing the source video's size/frames/audio mode can still reuse a covering same-family baseline.
- **Loaded working-set reuse tolerance.** When the set is already mounted and matches the candidate, the effective reserve may shrink by at most 1 GiB (never below 4 GiB), avoiding a downgrade to TE or an unmount/recopy after a small post-task host-memory shift; the panel memory ledger is updated accordingly.
- **Installer adapted to Studio v0.5.1.** It now skips the early bootstrap `__main__` guard and inserts hooks before the final `main()` (the old anchor would run hooks before `TaskManager` exists and silently do nothing). It replaces an older v0.1.0 chip/panel in place; `-Uninstall` also removes the added blank-line padding so `studio/app.py` and `studio/static/index.html` are restored byte-for-byte.
- **UI/status.** The panel adds model-family/exact-only counts, the last measured payload, baseline match (family reuse / exact hit / family not covering / current payload), the memory ledger and family notes; `state` includes `match` and `loaded_reuse`.
- **Helper unmount timeout.** The client now waits 20→150 s for `unmount` (the forced OSFMount dismount took about 35 s in practice); a cancelled calibration is reported as cancelled.
- **Reserve.** On the test machine about 46.8 GiB was free when the volume was unmounted, so the default auto reserve (8 GiB) left a fresh INT4 `both` plan about 0.6 GiB short; `ram_weights_reserve_gb` was set to 6.0 GiB locally (the default remains `0` = 12.5%, minimum 4 GiB).

### Compatibility and requirements

Tested with Windows 10 22H2, Tela-H3-Studio **v0.5.1**, tela v0.5.21 (official cu134), OSFMount 3.3.1000, RTX 4080 16 GB, 64 GB host RAM. Studio v0.4.15 was not re-tested in this round. Windows x64 only; the helper installer needs administrator rights; OSFMount, tela binaries and model weights are not bundled.

### Install / upgrade

```powershell
# 1. Install OSFMount yourself from PassMark.
# 2. Close Studio and apply the patch (no admin required):
powershell -ExecutionPolicy Bypass -File .\install.ps1 -StudioRoot "<your path>"
# 3. In an elevated PowerShell, install the helper:
powershell -ExecutionPolicy Bypass -File "<your path>\scripts\install-ram-weights-helper.ps1"
# 4. Restart Studio and open the RAM chip in the top bar.
```

Upgrading from v0.1.0:

- Old history baselines are not matched by v0.2.0 (entries without `signature_version` stay for audit); the first use of each model family needs one fresh calibration.
- Close Studio and re-run `install.ps1`; the installer replaces the old chip/panel and updates the module, keeping backups under `_backup\tela-ram-weights-*`.
- A normal Studio exit releases the old RAM working set; the first use after the upgrade mounts/copies again.

`-WithTests` copies four non-GPU test scripts into `<your path>\scripts\` (three Python plus one Node fake-DOM panel test). See the README for every option and the safety line.

### Quick usage

For a first validation or when tuning the memory safety line, run a **low-resolution short test clip** first (for example 2.5 s / 0.5 MP) to measure the host memory peak and confirm baseline recording, mounting and cache-hit behaviour quickly. A full-length task has a larger payload and will still calibrate its actual workload once (or reuse a larger same-family baseline if one covers it).

Panel flow: open the RAM chip → choose load strategy (`auto`/`both`/`te`/`dit`) → leave the RAM disk folder empty for the helper → set reserve to `0` (auto) or a custom value (≥4 GiB) → Save and Enable → generate. The first task of a model family runs from disk; later same-family envelope or same-configuration tasks can mount the RAM disk.

### Validation summary

Non-GPU (after installing into a clean Studio v0.5.1 tree):

| Test | Result |
|---|---:|
| `ram-weights-selftest.py` | 58 PASS / 0 FAIL |
| `ram-weights-helper-selftest.py` | 2 PASS / 0 FAIL |
| `ram-weights-native-hook-selftest.py` | 10 PASS / 0 FAIL |
| `ram-weights-panel-selftest.js` (`node`) | 5 PASS / 0 FAIL |
| `test_installer.py` | 6 tests passed |

`-Uninstall` leaves `studio/app.py` and `studio/static/index.html` byte-identical to the clean v0.5.1 files.

Real GPU (RTX 4080, Studio v0.5.1, production configuration):

- **Full-length swap** (INT4 ref2va + INT4/w4a8 TE + Pika LoRA + Latent 3d_conv refine, 141 frames / 1632×928, `audio forced`): same family as calibrated soyo04 (158 frames / 1408×1056 / forced, 14.30 GiB peak) with a smaller payload, so it **did not recalibrate** and reused the 14.30 GiB envelope baseline. 25.17 GiB volume, `enc 7.7 s · dit 1061.4 s · dec 29.1 s`, total 20 min 06 s, output 2432×1408 / 134 frames; recorded peak 14.30 GiB / commit 27.35 GiB, `state=ram_ok`. The working set stayed loaded at `V:`; a decision-only probe confirmed the next same-config run gets `loaded_reuse=true`, `plan both`, effective reserve 7.38 GiB.
- **3-second soyo03 configuration** (INT8 Singularity + INT4 TE): disk calibration 64.2 s; after hitting the baseline, RAM `te` load/reuse went from 124 s to 116 s.
- The full-length task is DiT-bound; the RAM route mainly cuts weight load/encode (about 30 s → 7.7 s) and avoids re-reading 25 GiB, not diffusion math.

### Known limitations / unfinished

- Preview release; exercised only on the machine above with Studio v0.5.1 (v0.4.15 not re-tested).
- First staging still copies the selected files (about 49 s for 25.17 GiB here); a new model family or a clearly larger payload still calibrates from disk first.
- Changing the model, quantisation, LoRA, latent-upscaler scale, SeedVR2, refmod, cuda-graph or VRAM budget starts a new family and needs calibration.
- This add-on does not replace tela's native warm serve; there is no standalone `tela-ram` launcher; `--preset`/indirect model references still run from disk.
- No physical-disk counter A/B, fixed-seed frame equality or forced-paging test yet.
- OSFMount is an external dependency requiring administrator installation; it is not redistributed here.

### Code provenance / compliance / license

The core implementation and documentation were generated by **DeepSeek Harness** (`deepseek-flash` model) under the direction and review of the human maintainer; see “Code provenance” in the README. Compliance discussion is in `COMPLIANCE.md`; no OSFMount, tela binaries or model weights are included. The add-on is under the Source-Available Community License v1.0 (inherited from Tela-H3-Studio); tela is under BSL 1.1.
