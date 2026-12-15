# Tela RAM Weight Cache v0.2.1 — 2026-12-16

[中文](#中文) · [English](#english)

**完整文档、安装步骤与证据见仓库中的 `README.md` / `README_EN.md` 与 `COMPLIANCE.md`。**

## 中文

### 本版重点

v0.2.1 修复了“一采切一采+二采时 RAM 缓存中断一次、要重跑一次认峰值”的问题：**加/减二采（`--latent-upscaler`）不再被当作切换权重**。v0.2.0 的同模型族/负载包络复用、Studio v0.5.1 安装器等改动仍全部包含在本版中。

- **一采/二采阶段同权重族复用（v0.2.1 新）。** 核对命令确认一采与二采只差 `--latent-upscaler`，checkpoint/TE/LoRA/量化完全相同；v0.2.0 的族键却把该项算进模型族，导致换阶段=换族=释放 `V:` 并磁盘校准。v0.2.1 新增 `base_family` 与同权重族阶段兄弟匹配：二采当前有覆盖的二采基线就直接用；只有一采基线时按保守的二采安全余量（峰值 ×1.8 且至少 +2 GiB，`scale>1.5` 再放大）直接尝试装载；一采当前用二采基线时直接沿用偏保守峰值。只有估算后仍未通过内存/Commit 门控才回退校准；本次结果会记录为独立基线，之后同配置/同阶段直接命中。旧二采基线会在下次精确命中时补写 `base_family`。日志/面板新增 `match=stage`、“同权重族阶段复用”与“二采余量 ×1.8”。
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
| `ram-weights-selftest.py` | 67 PASS / 0 FAIL |
| `ram-weights-helper-selftest.py` | 2 PASS / 0 FAIL |
| `ram-weights-native-hook-selftest.py` | 10 PASS / 0 FAIL |
| `ram-weights-panel-selftest.js`（`node`） | 6 PASS / 0 FAIL |
| `test_installer.py` | 6 tests passed |

`-Uninstall` 验证：移除后 `studio/app.py` 与 `studio/static/index.html` 与干净 v0.5.1 逐字节一致。

真实历史/状态重放（v0.2.1，无新增 GPU 运行）：

- 现场低分辨率实测：一采（0.1MP/141f）02:57 校准 5.15 GiB → 02:59 RAM 5.23 GiB；03:05 开二采后释放并校准，03:07 记录 5.89 GiB，之后恢复 RAM。
- 复制真实 history 并删掉 47e9 二采条目（只保留 465f 一采 5.23 GiB），用 03:12 二采命令 + 真实当前 `V:` 工作集，释放/暂存替换为哨兵：`match=stage`、保守峰值 9.41 GiB、卷 25.17 + 峰值 9.41 + 保留 6.0 = 40.58 GiB ≤ 可用 48.9 GiB、`plan both`、未释放/未重拷；实际二采 5.89 GiB 低于保守估计。

真实 GPU（RTX 4080，Studio v0.5.1，生产配置）：

- **全长换人**（INT4 ref2va + INT4/w4a8 TE + Pika LoRA + Latent 3d_conv refine，141 帧 / 1632×928，`audio forced`）：与已校准的 soyo04（158 帧 / 1408×1056 / forced，峰值 14.30 GiB）同族且负载更小，**没有重新校准**，直接沿用 14.30 GiB 包络基线。卷 25.17 GiB，`enc 7.7 s · dit 1061.4 s · dec 29.1 s`，总耗时 20 分 06 秒，产出 2432×1408 / 134 帧；任务结束记录峰值 14.30 GiB / commit 27.35 GiB，`state=ram_ok`。任务后工作集保留在 `V:`；只决策探测确认下次同配置 `loaded_reuse=true`、`plan both`、有效保留 7.38 GiB。
- **3 秒 soyo03 配置**（INT8 Singularity + INT4 TE）：磁盘校准 64.2 秒；命中基线后 RAM `te` 装载/复用 124 秒 → 116 秒。
- 全长任务由 DiT 计算主导，RAM 轨主要降低权重加载/encode（约 30 秒 → 7.7 秒）和避免重复读取 25 GiB，不缩短扩散计算。

### 已知限制 / 未完成项

- 预览版，只在上述机器与 Studio v0.5.1 上验证；v0.4.15 未复测。
- v0.2.1 未新增全长 GPU 运行；一采/二采阶段复用由非 GPU 测试与真实历史/状态重放验证。旧二采基线缺 `base_family`，反向“二采→一采新模式”首次可能校准一次，该二采配置再跑一次即补写。
- 首次装载仍会复制选中文件（本次 25.17 GiB 约 49 秒）；新模型族或明显超出包络的负载首次仍要磁盘校准。
- 更改模型、量化、LoRA、SeedVR2、refmod、cuda-graph、VRAM 预算会换族并需要重新校准；一采/二采切换与 Latent 倍率变化按同权重族阶段复用（二采安全余量是启发式：×1.8 / 至少 +2 GiB，宁可高估，仍不过门控则校准）。
- 本插件不替代 tela 原生 warm serve；没有独立 `tela-ram` 启动器；`--preset`/间接引用仍从磁盘读取。
- 尚未做物理磁盘计数器 A/B、固定随机种子逐帧一致性、强制页面文件压力测试。
- OSFMount 是需要管理员安装的外部依赖，本发布不重分发它。

### 代码来源 / 合规 / 许可

核心实现与文档由 **DeepSeek Harness**（`deepseek-flash` 模型）在人类维护者指导和审查下生成，详见 README 的“代码来源”。合规讨论见 `COMPLIANCE.md`；本发布不包含 OSFMount、tela 二进制或模型权重。许可证为 Source-Available Community License v1.0（沿用 Tela-H3-Studio）；tela 使用 BSL 1.1。

## English

### Highlights

v0.2.1 fixes the “switching from one pass to one-pass + two-pass interrupts the RAM cache once and needs a calibration rerun” problem: **adding/removing the second pass (`--latent-upscaler`) is no longer treated as a weight-family switch**. All v0.2.0 changes (model-family/payload-envelope reuse, Studio v0.5.1 installer, etc.) remain included.

- **One-pass/two-pass context: same-weight stage reuse (new in v0.2.1).** Command comparison shows the one-pass and two-pass invocations differ only by `--latent-upscaler`; checkpoint/TE/LoRA/quantisation are identical, yet the v0.2.0 family key included that option, so toggling the stage released `V:` and calibrated from disk. v0.2.1 adds `base_family` and same-weight stage-sibling matching: for a two-pass run a covering two-pass baseline is preferred; with only a single-stage baseline it estimates with a conservative two-stage safety margin (peak ×1.8 and at least +2 GiB, further scaled when `scale>1.5`) and still tries RAM; a single-stage run covered only by a two-pass baseline reuses the conservative two-pass peak. It calibrates only when the estimate still fails the RAM/commit gate; the result is recorded as its own baseline, so later same-config/same-stage runs hit directly. Old two-pass baselines get `base_family` backfilled on their next exact hit. Logs/panel add `match=stage`, “same-weight stage reuse” and “two-stage margin ×1.8”.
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
| `ram-weights-selftest.py` | 67 PASS / 0 FAIL |
| `ram-weights-helper-selftest.py` | 2 PASS / 0 FAIL |
| `ram-weights-native-hook-selftest.py` | 10 PASS / 0 FAIL |
| `ram-weights-panel-selftest.js` (`node`) | 6 PASS / 0 FAIL |
| `test_installer.py` | 6 tests passed |

`-Uninstall` leaves `studio/app.py` and `studio/static/index.html` byte-identical to the clean v0.5.1 files.

Real-history/state replay (v0.2.1; no new GPU run):

- Observed low-resolution run: single-stage (0.1 MP/141f) calibrated at 02:57 (5.15 GiB) and loaded RAM at 02:59 (5.23 GiB); enabling the second pass at 03:05 released `V:` and calibrated; the 03:07 recalibration recorded 5.89 GiB, then RAM resumed.
- Copied the real history and removed the 47e9 two-pass entries (keeping only the 465f single-stage 5.23 GiB baseline); replayed the 03:12 two-pass command with the real current `V:` working set and release/stage calls replaced by throwing sentinels: `match=stage`, estimated peak 9.41 GiB, 25.17 volume + 9.41 peak + 6.0 reserve = 40.58 GiB ≤ 48.9 GiB available, `plan both`, no release/copy. Actual two-pass peak 5.89 GiB is below the conservative estimate.

Real GPU (RTX 4080, Studio v0.5.1, production configuration):

- **Full-length swap** (INT4 ref2va + INT4/w4a8 TE + Pika LoRA + Latent 3d_conv refine, 141 frames / 1632×928, `audio forced`): same family as calibrated soyo04 (158 frames / 1408×1056 / forced, 14.30 GiB peak) with a smaller payload, so it **did not recalibrate** and reused the 14.30 GiB envelope baseline. 25.17 GiB volume, `enc 7.7 s · dit 1061.4 s · dec 29.1 s`, total 20 min 06 s, output 2432×1408 / 134 frames; recorded peak 14.30 GiB / commit 27.35 GiB, `state=ram_ok`. The working set stayed loaded at `V:`; a decision-only probe confirmed the next same-config run gets `loaded_reuse=true`, `plan both`, effective reserve 7.38 GiB.
- **3-second soyo03 configuration** (INT8 Singularity + INT4 TE): disk calibration 64.2 s; after hitting the baseline, RAM `te` load/reuse went from 124 s to 116 s.
- The full-length task is DiT-bound; the RAM route mainly cuts weight load/encode (about 30 s → 7.7 s) and avoids re-reading 25 GiB, not diffusion math.

### Known limitations / unfinished

- Preview release; exercised only on the machine above with Studio v0.5.1 (v0.4.15 not re-tested).
- v0.2.1 did not add a full-length GPU run; stage-sibling reuse is covered by the non-GPU suite and real-history/state replay. Old two-pass baselines lack `base_family`; a reverse switch to a new single-stage payload may calibrate once, and a successful re-run of that two-pass configuration backfills it.
- First staging still copies the selected files (about 49 s for 25.17 GiB here); a new model family or a clearly larger payload still calibrates from disk first.
- Changing the model, quantisation, LoRA, SeedVR2, refmod, cuda-graph or VRAM budget starts a new family and needs calibration. One-pass/two-pass switching and latent-scale changes now reuse the same-weight stage sibling (the two-stage margin is a heuristic: ×1.8 / at least +2 GiB, deliberately over-estimating; it still calibrates if the gate fails).
- This add-on does not replace tela's native warm serve; there is no standalone `tela-ram` launcher; `--preset`/indirect model references still run from disk.
- No physical-disk counter A/B, fixed-seed frame equality or forced-paging test yet.
- OSFMount is an external dependency requiring administrator installation; it is not redistributed here.

### Code provenance / compliance / license

The core implementation and documentation were generated by **DeepSeek Harness** (`deepseek-flash` model) under the direction and review of the human maintainer; see “Code provenance” in the README. Compliance discussion is in `COMPLIANCE.md`; no OSFMount, tela binaries or model weights are included. The add-on is under the Source-Available Community License v1.0 (inherited from Tela-H3-Studio); tela is under BSL 1.1.
