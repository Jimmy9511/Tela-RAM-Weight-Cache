# Tela RAM Weight Cache

**An independent Windows add-on for [Tela-H3-Studio](https://github.com/panxxpan/Tela-H3-Studio) and the official [`tela render`](https://github.com/sfumato-ai/tela) CLI. It keeps selected checkpoint / text-encoder files in an OSFMount RAM volume and passes their paths to the fresh official `tela render` process that Studio starts.**

[中文](README.md) · **English** · [Release notes](RELEASE_NOTES.md) · [Compliance](COMPLIANCE.md)

Repository: [Jimmy9511/Tela-RAM-Weight-Cache](https://github.com/Jimmy9511/Tela-RAM-Weight-Cache)

![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11%20x64-0078D4)
![Status](https://img.shields.io/badge/status-v0.2.1%20preview-orange)
![License](https://img.shields.io/badge/license-Source--Available%20Community%20v1.0-lightgrey)
![OSFMount](https://img.shields.io/badge/OSFMount-not%20bundled-red)

> **Summary:** On Windows, Tela RAM Weight Cache keeps selected tela DiT / text-encoder files in an OSFMount RAM volume and lets the official `tela render` CLI read them from RAM instead of the model disk **on later tasks within the same model family and payload envelope**. Toggling the second pass (`--latent-upscaler`) does not change the weight family; it reuses the same-weight family across stages.

**Version:** 0.2.1 preview · 2026-12-16  
**Tested with:** Tela-H3-Studio v0.5.1, tela v0.5.21 (official cu134), OSFMount 3.3.1000, Windows 10 22H2, 64 GB host RAM, RTX 4080 16 GB (v0.1.0 measurements used Studio v0.4.15).  
**Not a standalone CLI:** this release is a Studio add-on plus a small management CLI. It patches Studio so that **Studio's** fresh `tela render` children use the RAM paths; it does not intercept an unrelated manual `tela render` invocation.  
**OSFMount is not distributed with this project.** See [Compliance first](#compliance-first-do-not-bundle-osfmount) before installing.  
**License:** Source-Available Community License, Version 1.0, inherited from Tela-H3-Studio (see [LICENSE](LICENSE)).  
**Code provenance:** AI-assisted implementation; see [Code provenance](#code-provenance-agent).

---

## English

### Introduction

Tela RAM Weight Cache is a Windows RAM-disk weight cache for **Tela-H3-Studio** and the **official `tela render` CLI**. The Studio runs a fresh tela process for almost every task; this add-on records measured host peaks and a payload envelope (size, frames, references, audio mode, etc.) per model family, places the selected checkpoint and/or text-encoder files on a local OSFMount RAM volume, and rewrites **only those two explicit CLI arguments** to the RAM paths. The **official CLI** still does all rendering and HUD work.

### Why this exists

Tela-H3-Studio launches a new `tela render` process for each task. A fresh process must map/read the model files again. On a 64 GB machine with a fast NVMe this is still visible: the INT4 fl2va test loaded 50 DiT blocks in about 23.7 s from disk, while the same load took about 1.8 s after the file was in the RAM working set. tela's native warm serve can keep weights warm across tasks. This add-on does not replace that path; it targets fresh `tela render` processes and reduces repeated weight-read I/O with a RAM disk, while keeping the official CLI and HUD. It does not change tela, its renderer, or the GPU math.

The trade-off is explicit: tela's normal file-backed streaming path can run with a much lower host-RAM floor. This add-on deliberately uses **more host RAM** to hold the working set, in exchange for **less repeated disk I/O** and continuity across same-base tasks. On 64 GB **only the dual-INT4 combination fully fitted** in the tested environment; larger INT8 combinations were rejected by the health guard rather than forced.

### Requirements

| Component | Tested version | Notes |
|---|---|---|
| Windows | 10 22H2 build 19045, x64 | Windows 10/11 x64 only |
| Tela-H3-Studio | v0.5.1 | The installer targets v0.5.1's app/index hooks (including its dual `__main__` guard) |
| tela | v0.5.21, official cu134 | The official `bin\tela.exe`; not bundled |
| OSFMount | 3.3.1000 | User-installed; not bundled |
| Python | 3.10.7, Studio's embedded Python | Used by `install.ps1`/`install.py` |
| PowerShell | Windows PowerShell 5.1 | Helper install/uninstall scripts |
| Host RAM | 64 GB in tests | Must fit the planned RAM volume + measured peak + reserve |
| GPU | RTX 4080 16 GB in tests | The add-on does not change VRAM planning |
| Privileges | Administrator for the helper installer | The Studio patch itself does not require admin |

The helper uses Windows scheduled tasks and the OSFMount CLI; this is Windows-only.

### Installation

In the commands below, `<your path>` means your Tela-H3-Studio installation directory, e.g. `F:\Tela`; `<your OSFMount path>` means your local OSFMount installation directory.

Close Studio before patching it. Download/extract this release outside or beside your Studio tree.

**1. Install OSFMount (user action, not bundled).**

Download and install OSFMount 3.3.1000 from the [official PassMark page](https://www.osforensics.com/tools/mount-disk-images.html). The helper looks in the standard Program Files locations, or you can pass `-OsFmountPath` later. Accept PassMark's EULA yourself.

**2. Apply the RAM-only Studio patch (no admin required).**

From the release directory, with the Studio embedded Python available:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -StudioRoot "<your path>"
```

The installer:

- validates `studio\app.py` and `studio\static\index.html` before writing;
- copies `studio\ram_weights.py` and the helper/management scripts;
- inserts the RAM hooks before the final `main()` guard and preserves the original `TaskManager.run_cmd` (Studio v0.5.1 also has an earlier bootstrap `__main__` guard, which the installer skips);
- adds the RAM chip and panel to the Studio UI;
- creates a backup under `<your path>\_backup\tela-ram-weights-<timestamp>\`;
- does **not** modify `studio_config.json`, and does **not** install the helper task or OSFMount.

`-DryRun` shows what would change. `-WithTests` also copies the four non-GPU self-tests into `<your path>\scripts\` (three Python plus one Node fake-DOM panel test).

**3. Install the RAM-disk helper (administrator).**

Open an elevated PowerShell and run the copy installed in Studio:

```powershell
powershell -ExecutionPolicy Bypass -File "<your path>\scripts\install-ram-weights-helper.ps1"
```

If OSFMount is in a nonstandard place:

```powershell
powershell -ExecutionPolicy Bypass -File "<your path>\scripts\install-ram-weights-helper.ps1" -OsFmountPath "<your OSFMount path>\osfmount.com"
```

This registers the scheduled task `TelaRamDiskHelper` for the current user with highest privileges, writes a token-protected loopback configuration under `C:\ProgramData\TelaRamDisk\helper.json`, and adds a loopback-only firewall rule. The helper accepts only `status`, `mount(size)`, and `unmount`; it does not accept arbitrary commands or paths and operates only on its fixed RAM volume.

**4. Start Studio and open the RAM panel.**

Restart Studio. A RAM chip is added to the top bar. At narrow window widths the host Studio layout may truncate its label; hover for the full title and click it. The panel shows host RAM, provider state, measured baselines, working set, last decision and the controls.

**Optional tests.**

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -StudioRoot "<your path>" -WithTests
& "<your path>\python_embeded\Scripts\python.exe" "<your path>\scripts\ram-weights-selftest.py"
& "<your path>\python_embeded\Scripts\python.exe" "<your path>\scripts\ram-weights-helper-selftest.py"
& "<your path>\python_embeded\Scripts\python.exe" "<your path>\scripts\ram-weights-native-hook-selftest.py"
node "<your path>\scripts\ram-weights-panel-selftest.js"
```

The installer's own pure-function tests run from the release directory:

```powershell
& "<your path>\python_embeded\Scripts\python.exe" tests\test_installer.py
```

**Uninstall.**

First run the helper uninstaller as administrator, then uninstall the Studio patch:

```powershell
powershell -ExecutionPolicy Bypass -File "<your path>\scripts\uninstall-ram-weights-helper.ps1"
powershell -ExecutionPolicy Bypass -File .\install.ps1 -StudioRoot "<your path>" -Uninstall
```

Uninstall OSFMount separately if you no longer need it. The Studio installer removes its hooks, UI and module and keeps the helper scripts so the helper uninstaller remains available. `install.py --uninstall` reports if it cannot exactly remove an injected block.

**Studio updates.** Studio upgrades replace `app.py`, `index.html` and possibly scripts. Re-run `install.ps1` after an upgrade and re-check the compatibility of the target Studio version. v0.2.1 is tested with Studio v0.5.1; v0.4.15 is not part of this validation round.

### Usage and tunable parameters

#### Studio UI

**Quick-test tip:** When first validating the add-on or tuning the memory safety line, run a low-resolution short test clip first (for example 2.5 s / 0.5 MP) to measure the host memory peak quickly and confirm baseline recording, mounting and cache-hit behavior. A full-length task has a larger payload and will still calibrate its actual workload once.

1. Click the RAM chip; the panel shows the configuration and live status.
2. Set **Load strategy / 装载策略** to `auto` (default), `both`, `te` or `dit`.
3. Leave **RAM disk folder / 内存盘目录** empty to use the managed OSFMount helper. Enter an existing RAM-disk root to use a pre-mounted volume instead; the add-on will not mount or unmount that external volume.
4. **Reserve memory / 保留内存** `0` means automatic: 12.5% of total host RAM, minimum 4 GiB. A nonzero value is clamped to at least 4 GiB.
5. Press **Save options / 保存选项**, then **Enable / 启用**.
6. Run generations. **The first task for a new model family runs from disk and records a baseline plus its payload envelope**. Later tasks in the same family and envelope can mount/use RAM. Changing the source video's size/frames/audio mode does not by itself trigger recalibration; a clearly larger payload calibrates once. Toggling the second pass (`--latent-upscaler`) does not change the model family: a same-stage baseline is preferred; with only a single-stage baseline the planner applies a conservative two-stage safety margin and still tries the RAM route.
7. The panel shows the mode, provider, host RAM, baseline count (model families / exact-only), last measured private WS/commit/shared peaks plus payload, the working set and `V:\`-style mount root, copied files, baseline match (family reuse / same-weight stage reuse / exact hit / not covered / current payload) and the last decision.
8. **Unload working set / 卸载工作集** or **Disable / 关闭** releases the RAM volume. Studio exit and dead-PID startup cleanup also release it.

**Loaded working-set reuse:** if the current working set is already mounted and its files match the candidate, the planner reuses it without charging the volume again. It may shrink the effective reserve by at most 1 GiB (never below 4 GiB) so a small post-task host-memory shift does not downgrade the plan to TE or force an unmount/recopy. On the test machine `ram_weights_reserve_gb` was set to 6.0 (auto would be 8 GiB) because about 46.8 GiB was free after the task; the default remains `0` = 12.5%, minimum 4 GiB.

**One-pass / two-pass stage switching (v0.2.1):** adding or removing the second pass only adds `--latent-upscaler`; checkpoint, TE, LoRA and quantisation are unchanged, so it is not treated as a weight-family switch. The planner uses `base_family` to find one-pass/two-pass baselines for the same weight family: a covering two-pass baseline is preferred for a two-pass run; if only a single-stage baseline covers it, the planner estimates with a conservative two-stage safety margin (peak ×1.8 and at least +2 GiB, increased further when `scale>1.5`) and still tries RAM. A single-stage run covered only by a two-pass baseline reuses the two-pass peak (conservative, no uplift). Only when the estimate still fails the RAM/commit gate does it fall back to one disk calibration; the result is recorded as its own baseline so later same-config/same-stage runs hit directly. Old two-pass baselines have no `base_family`; a reverse switch to a new single-stage payload may calibrate once, and a successful re-run of that two-pass configuration backfills the field.

The panel strings are Chinese because the target Studio deployment is Chinese; the English and Chinese release docs describe the same controls.

#### Management CLI

`<your path>\scripts\ram-weights.ps1` works with a running Studio (HTTP API) or with `studio_config.json` when Studio is stopped:

```powershell
powershell -ExecutionPolicy Bypass -File "<your path>\scripts\ram-weights.ps1" -Status
powershell -ExecutionPolicy Bypass -File "<your path>\scripts\ram-weights.ps1" -Enable
powershell -ExecutionPolicy Bypass -File "<your path>\scripts\ram-weights.ps1" -Disable
powershell -ExecutionPolicy Bypass -File "<your path>\scripts\ram-weights.ps1" -Plan auto
powershell -ExecutionPolicy Bypass -File "<your path>\scripts\ram-weights.ps1" -ReserveGB 8
powershell -ExecutionPolicy Bypass -File "<your path>\scripts\ram-weights.ps1" -Unload
```

| Flag | Meaning |
|---|---|
| `-Status` | Show config, provider, host RAM, baselines and working set |
| `-Enable` / `-Disable` | Turn the native RAM route on/off |
| `-Plan auto\|both\|te\|dit` | Selection strategy; `auto` is the default |
| `-ReserveGB N` | The manually tunable reserve; `0` = automatic |
| `-MountRoot PATH` | Use a pre-mounted RAM-disk directory |
| `-Unload` | Release the managed working set (requires live Studio) |
| `-Port N` | Studio port; normally auto-discovered |

**About the suggested `-auto`, `-force`, `-healthy-line` names:** the actual CLI uses `-Plan auto` for auto selection and `-ReserveGB` for the tunable part of the safety line. There is deliberately **no `-force` switch to bypass the health check**. A plan is only staged when the measured peak, RAM volume and reserve fit; otherwise the task falls back to disk. The only forced operation is the helper's separate safe fallback: when a normal OSFMount `-d` fails on its own idle fixed-label volume, it retries with `-D`. This is not a planner override.

There is also no standalone `tela-ram` wrapper in this release. The rendering call is still the official `tela render` launched by Studio. Manual `tela render` invocations are not intercepted.

#### Configuration keys

`studio_config.json` gains (all optional; defaults are safe):

| Key | Default | Meaning |
|---|---|---|
| `ram_weights_enabled` | `false` | Enables the native RAM route. |
| `ram_weights_plan` | `auto` | `auto`, `both`, `te`, or `dit` |
| `ram_weights_reserve_gb` | `0` | `0` = automatic (12.5% of host RAM, minimum 4 GiB); otherwise at least 4 GiB |
| `ram_weights_mount_root` | `""` | Empty = managed helper; nonempty = existing RAM-disk root, never mounted/unmounted by this add-on |

Studio HTTP API (used by the UI and management script):

- `GET /api/ram-weights/status`
- `POST /api/ram-weights/set` — `{"enabled": true|false}`
- `POST /api/ram-weights/plan` — `{"plan": "auto|both|te|dit", "reserve_gb": N, "mount_root": "..."}`
- `POST /api/ram-weights/unload`

#### The safety line

For a managed volume the planner requires:

```text
available_host_ram >= volume_bytes + measured_private_ws_peak + reserve
```

and checks commit headroom. For a pre-mounted/external volume it checks free space in that volume plus the process peak and reserve, and never unmounts the external volume. `reserve` is the configurable part; the measured peak is the maximum across calibrated baselines in the same model family: when this payload's frames and pixel-frames exceed a baseline by at most 5% and reference-image pixels by at most 10%, the baseline is reused, with the excess covered by a 1.5× peak uplift. When only a different audio mode baseline covers the payload, an extra 1 GiB is added; same-audio baselines are preferred. A clearly larger payload calibrates from disk once.

When the current working set is already mounted and matches the candidate, the planner does not charge the volume again: it may shrink the effective reserve by at most 1 GiB (never below 4 GiB) and shows the memory ledger against `current available + current volume`.

`auto` tries `both`, then `te`, then `dit`, and takes the first healthy candidate. If none is healthy the task runs from disk and the panel/log records why. `both`, `te` and `dit` request only that candidate; they are not a force switch.

### How it works

- **Studio integration.** The release installs `studio\ram_weights.py` and four hook blocks. On module import, `capture_native` saves the original `TaskManager.run_cmd`. The wrapper delegates to the previous implementation when RAM mode is disabled.
- **Command recognition.** Only `tela render` commands are considered. The wrapper reads explicit `--checkpoint` and `--text-encoder` values (both `--flag value` and `--flag=value` forms). It resolves them to real files under the model roots. `--preset` and other indirect references are left to disk.
- **Model family and payload envelope.** A model family is keyed by runtime/exe + model files + quantisation/LoRA/pipeline arguments (`--ref`, `--size`, `--frames`, `--duration`, `--audio` and `--steps`/`--sampler`/`--knots`/`--shift` do not participate); size, frames, reference media and audio mode form the payload envelope. Changing quantisation, LoRA, latent-upscaler scale, SeedVR2, refmod, cuda-graph or VRAM budget starts a new family and requires calibration.
- **First run = calibration.** A family with no recorded baseline runs unmodified from disk. A background sampler reads the new tela process's Private Working Set, Working Set, shared working set and Commit peaks and stores the peaks, family and payload in `logs\ram-weights-history.json`. The v2 exact signature additionally ignores prompts, negative prompts, seeds, output paths and per-run scratch files (swap guide, inpaint padding, storyboard JSON, stage2_tmp, etc.); same-family payloads inside the envelope can be reused even when the source media or aspect ratio differs. Old v0.1.0 baselines without `signature_version` are kept for audit and no longer matched.
- **Selection.** On later runs the planner reads the current host's available RAM, uses the exact baseline or the maximum measured peak across same-family baselines that cover the payload, checks the candidate volumes against the peak and reserve, and picks the requested/auto subset. It also checks commit headroom. If the text configuration has a generated `TELA_CACHE` quantization cache (`text=int4` / nvfp4 patterns), the TE may be marked not worth staging because the generated cache, not the source file, is what the task reads.
- **Loaded-set reuse.** When the current working set is already mounted and matches the candidate files, the planner may reuse it while giving up at most 1 GiB of the configured reserve (never below 4 GiB), so a small post-task host-memory shift does not cause an unnecessary downgrade or recopy.
- **Provider.** With an empty mount root, the wrapper asks the installed scheduled-task helper to mount a fixed-label OSFMount volume sized to the chosen files plus a small staging overhead. The client sends the session drive letters plus the registry-network mappings; the helper also scans the current session, `HKCU\Network`, the installing user's registry and file-system drives. It picks a free local letter and never shadows a mapped network drive. It writes a `.tela_ramdisk_owner` marker, grants the current user access, and returns the root path.
- **Staging.** Files are copied with `CopyFileExW` using `FILE_FLAG_NO_BUFFERING` first, with a normal buffered fallback. Size, modification time and a cheap first/last-1 MiB check are used to verify the copy while preserving tela's cache keys. Staging is reused across tasks; an existing valid set is not copied again. Explicit unload, mode-off, an incompatible set, Studio exit or dead-PID startup cleanup release it.
- **Execution.** The command is rewritten only at `--checkpoint` / `--text-encoder` to `V:\tela_ram_weights\...` (the letter is dynamic). The same official `bin\tela.exe render` is launched with the original `--preview on` and HUD path. The official JSON-ish/ANSI HUD is parsed by Studio as usual.
- **No driver or engine hack.** No tela binary or serve API is modified. The RAM disk is created by a separately installed OSFMount. The helper and the add-on fall back to the disk route on provider errors, missing baselines or unhealthy memory.
- **Lifecycle.** A working set lives while a suitable Studio task sequence uses it. There is no multi-Studio sharing; the design assumes one active writer at a time.

### Execution flow: what happens and what you will see

1. **You enable the RAM chip.** The Studio writes `ram_weights_enabled=true`. No RAM disk is created yet.
2. **First task in a new model family.** The panel may show a calibration state and the measured history count stays unchanged until completion. The official CLI runs from the original model paths. You see the usual tela HUD (loading blocks, encode, sampling, decode) but no new drive, because that family had no baseline. The sampler records peaks and payload metadata after the process ends.
3. **Next task inside the same family envelope (or the same configuration).** If the plan is healthy, the helper mounts a new local volume. In Windows Explorer / "This PC" it appears as an ordinary local drive with a dynamic letter (in the test: `V:`). The volume label is `TelaRamWeig` on this machine (the vendor formatter truncated the configured 11+ character label), and the root contains `.tela_ramdisk_owner` plus `tela_ram_weights\`. The first such run also copies the selected files; the Studio panel shows the mode, volume size, files, mount root and baseline match (family reuse / exact hit). The tela HUD then shows the official loading steps. The log's command line contains `--checkpoint V:\tela_ram_weights\...` and `--text-encoder V:\tela_ram_weights\...`.
4. **Later same-family tasks.** The working set is reused without unmounting or copying again. In the v0.2.0 test the initial copy/verify of the 25.17 GiB working set took about 49 s; the set stayed loaded after the task and the next matching run reuses it. Rendering still starts a fresh tela process; the difference is that the weight file is now in RAM instead of the model disk.
5. **If the plan is unhealthy or the helper is unavailable.** No drive is mounted; the task runs from disk. The panel's "last decision" and `logs\ram-weights.log` explain the reason (for example missing baseline, unavailable OSFMount, insufficient host RAM, insufficient commit headroom, or a stale set). This fallback is intentional and is not an error in the render.
6. **Release.** Clicking Unload/Disable, exiting Studio cleanly, or cleaning a dead-PID state unmounts the drive. In the test the helper first received a normal OSFMount `-d`, which was refused because a Windows handle remained on the freshly formatted volume; it then used its idle fixed-label fallback with `-D` and removed the drive. `V:` disappeared from This PC and the OSFMount volume no longer appeared.
7. **Crash case.** The helper task remains installed. The next Studio start scans state with dead PIDs and releases the orphaned working set. The scheduled task itself may still be shown in Task Scheduler; it is only a loopback helper and does not hold model weights when idle.

The real panel screenshot in [evidence/studio-ram-panel.png](evidence/studio-ram-panel.png) is from v0.1.0; the v0.2.0 panel adds model-family/exact-only counts, the last measured payload, baseline-match and memory-ledger rows (see Measurements below).

### Tools and versions

| Tool / project | Role | Link |
|---|---|---|
| Sfumato `tela` | Official native CUDA CLI renderer; this add-on only rewrites two explicit paths | [sfumato-ai/tela](https://github.com/sfumato-ai/tela) |
| Tela-H3-Studio | Local Windows workbench; the package patches its task runner and adds the RAM UI | [panxxpan/Tela-H3-Studio](https://github.com/panxxpan/Tela-H3-Studio) |
| PassMark OSFMount | Windows RAM-disk / image mounting driver and CLI; **not bundled** | [PassMark OSFMount](https://www.osforensics.com/tools/mount-disk-images.html) |
| ImDisk | Historical origin of some OSFMount driver parts; the vendor Readme carries an MIT notice for those parts | [ImDisk](https://www.ltr-data.se/opencode.html/#ImDisk) |
| Windows PowerShell | Helper task installer, management wrapper | built into Windows |
| Python | `studio/ram_weights.py`, installer, tests | Studio's embedded Python 3.10.7 |
| .NET csc | Only used by the non-GPU test to compile a fake `tela.exe` | Windows SDK / .NET Framework |

OSFMount's own User Guide contains the PassMark EULA; this project does not redistribute that guide or the vendor binaries.

### Test machine

| Item | Value |
|---|---|
| OS | Windows 10 22H2, build 19045, x64 |
| CPU | AMD Ryzen 7 5800X3D, 8 cores / 16 threads |
| Host RAM | 64 GB (63.91 GiB visible to the host probe) |
| GPU | NVIDIA GeForce RTX 4080, 16 GB (16376 MiB), driver 621.47 |
| Python | 3.10.7 |
| PowerShell | Windows PowerShell 5.1 |
| Tela-H3-Studio | v0.5.1 |
| tela | v0.5.21, official cu134 `bin\tela.exe` |
| OSFMount | v3.3.1000, user-installed |
| Background load | DSH, Edge/WebView and WeChat WebView were running; GPU utilization roughly 17–74% during different runs |

The timing data is not a controlled benchmark: the GPU was not idle, and the runs were aimed at functional and memory validation.

### Local measurements

**v0.2.1 (2026-12-16, Studio v0.5.1) — one-pass/two-pass stage-switch fix**

- **Symptom:** a single-stage run (`latent_upscaler=off`, INT4 ref2va + Pika, 512×224 / 141f, `audio=generate`) calibrated on disk at 02:57 (5.15 GiB) and then loaded RAM at 02:59 (5.23 GiB); enabling the second pass at 03:05 (`lms_v01`, refine, ×1.5) was treated as a new family, released `V:` and calibrated from disk; after the 03:07 recalibration recorded 5.89 GiB, RAM resumed.
- **Diagnosis:** the two commands differ only by `--latent-upscaler h3_upscaler_lms_v0.1.safetensors:denoise=0.45:x1.5`; the two-stage family `47e9c9e2…` minus that option hashes to `5664f856…`, identical to the single-stage baseline `465f3656…`. Studio did not switch weights. The two-stage peak is genuinely higher (5.23→5.89 GiB on the same payload, about 1.13×; earlier 1.5 MP full-length runs were 8.49 GiB single-stage vs 13–14 GiB two-stage, about 1.3–1.4×), so the stage cannot simply be merged without a safety margin.
- **Fix:** added `base_family` and same-weight stage-sibling matching. With only a covering single-stage baseline, a two-pass run uses the conservative margin (peak ×1.8 and at least +2 GiB; further scaled when `scale>1.5`) and goes straight to RAM instead of releasing the working set or calibrating; a two-pass baseline is preferred. Logs/panel add `match=stage` and “same-weight stage reuse / two-stage margin ×1.8”. A real-history/state replay (single-stage 5.23 GiB baseline only, two-stage entries removed, the real `V:` working set, release/stage calls replaced by throwing sentinels) produced `match=stage`, estimated peak 9.41 GiB, 25.17 volume + 9.41 peak + 6.0 reserve = 40.58 GiB ≤ 48.9 GiB available, `plan both`, and no release/copy.
- **Scope:** v0.2.1 did not add a full-length GPU run; evidence is the non-GPU suite above plus this real-history/state replay. The measured two-stage peak (5.89 GiB) is below the conservative estimate (9.41 GiB).

**v0.2.0 (2026-12-16, Studio v0.5.1) — same-family envelope reuse**

- **Full-length swap:** INT4 ref2va DiT + INT4/w4a8 TE + Pika LoRA + Latent 3d_conv refine, 141 frames / 1632×928, `audio forced`. It shares a model family with the already-calibrated soyo04 (158 frames / 1408×1056 / forced, 14.30 GiB peak) and has a smaller payload (235M → 214M pixel-frames), so it **did not recalibrate** and reused the 14.30 GiB family baseline.
- Plan: 25.17 GiB volume + 14.30 GiB peak + 8.0 GiB reserve = 47.47 GiB ≤ 48.3 GiB available. The log records `匹配：同模型族基线（1 组）`; the tela command line switched to `V:\tela_ram_weights\...`. Copy/verify of 25.17 GiB took about 49 s; `enc 7.7 s · dit 1061.4 s · dec 29.1 s`; total wall time 20 min 06 s, producing 2432×1408 / 134 frames. The run recorded a 14.30 GiB private peak / 27.35 GiB commit, `state=ram_ok`.
- The working set stayed loaded at `V:` (25.17 GiB); a decision-only probe (no unmount/copy) confirmed the next same-configuration run gets `loaded_reuse=true`, `plan both`, effective reserve 7.38 GiB. The test machine set `ram_weights_reserve_gb=6.0` because with auto 8 GiB and about 46.8 GiB free after the task a fresh `both` plan was about 0.6 GiB short.
- Note: the full-length task is DiT-bound (about 1061 s). The RAM route mainly cuts weight load/encode (about 30 s on disk → 7.7 s here) and avoids re-reading 25 GiB; it does not shorten diffusion math. Short clips show a larger load-time win.
- **3-second soyo03 configuration** (INT8 Singularity + INT4 TE, after the v2 fix): first disk calibration 64.2 s; after hitting the baseline, RAM `te` load/reuse went from 124 s to 116 s.
- **Boundary behaviour:** a `158f / 1.49MP` baseline covers `141f / 1.51MP` (235M ≥ 214M pixel-frames); `200f / 1.51MP` is outside the envelope and calibrates from disk once; changing the same payload to `audio=generate` when only a different-audio baseline covers it adds 1 GiB.

**v0.1.0 historical measurements (2026-12-15, Studio v0.4.15)**

**Success path — INT4 fl2va DiT + INT4/w4a8 TE + turbo 8-step LoRA, 2.5 s / 0.5 MP (928×544, 56 frames).** The TE file is `qwen3vl_32b_minimax_h3_int4.safetensors`; the positive rows use this combination.

| Run | Wall time | DiT load | Notes |
|---|---:|---:|---|
| Native disk calibration | 56.2 s | 23.7 s | Baseline private WS 5.01 GiB, commit 17.90 GiB |
| Native RAM, first use | 84.3 s | 2.3 s | Mounts 25.2 GiB RAM volume; copies 25 GiB once |
| Fresh evidence run | 80.2 s | — | Same history signature; screenshot was taken after this run |
| Native RAM, reuse | 28.2 s | 1.8 s | No copy; working set reused |

- RAM-run private WS peak: 5.09–5.10 GiB; commit peak 17.91 GiB; shared mapping about 15.7 GiB.
- The memory guard uses the private peak, not the reclaimable shared file pages.
- The numeric comparison is useful but not a like-for-like benchmark: different seeds and background load were used. The load-phase difference (23.7 s → about 1.8–2.3 s) and the panel's working-set state are the primary evidence that the RAM path was active.

**Health-line failures on the 64 GB machine.** None of the following were mounted; the guard was not bypassed.

| Combination | Native disk | Private WS peak | RAM need | Available | Outcome |
|---|---:|---:|---:|---:|---|
| INT8 DiT Singularity + INT8 TE | 144.3 s | 11.98 GiB | both: 45.70 volume + 11.98 + 7.99 = **65.67 GiB** | 48.66 GiB | Not fitted |
| INT8 DiT + INT4 TE | 64.2 s | 11.88 GiB | both: 33.91 + 11.88 + 7.99 = **53.77 GiB** | 48.52 GiB | Not fitted |
| INT8 DiT + INT4 TE, `--preload-codecs on`, DiT only | 104.2 s | 24.80 GiB | 19.92 + 24.80 + 7.99 = **52.71 GiB** | 49.84 GiB | Not fitted |
| INT8 DiT + INT8 TE, `--preload-codecs on`, DiT only | 170.3 s | 26.42 GiB | 19.92 + 26.42 + 7.99 = **54.33 GiB** | 49.84 GiB | Not fitted |

The health-failure rows use the Pika LoRA on the INT8 Singularity DiT; they are a model/quantisation test, not a LoRA benchmark. The no-preload INT8 combinations had private peaks of only 11.88–11.98 GiB. `--preload-codecs on` in a one-shot `tela render` process raised private WS to 24.80–26.42 GiB and still required the TE from disk; it is not a cross-task host cache.

![Tela Studio RAM weight panel](evidence/studio-ram-panel.png)

*Real panel from the v0.1.0 test instance; cropped to the panel only. It shows the 25.2 GiB working set mounted at `V:\`, 5 measured baselines and the RAM decision. The v0.2.0 panel adds model-family/exact-only counts, last measured payload, baseline-match and memory-ledger rows. All unrelated Studio content is excluded.*

More detail and redacted raw excerpts:

- [evidence/measurements.md](evidence/measurements.md)
- [evidence/native-command-excerpt.txt](evidence/native-command-excerpt.txt)
- [evidence/ram-weights-log-excerpt.txt](evidence/ram-weights-log-excerpt.txt)
- [evidence/test-results.txt](evidence/test-results.txt)

Non-GPU verification from a clean Studio v0.5.1 tree after the installer:

| Test | Result |
|---|---:|
| `ram-weights-selftest.py` | 67 PASS / 0 FAIL |
| `ram-weights-helper-selftest.py` | 2 PASS / 0 FAIL |
| `ram-weights-native-hook-selftest.py` | 10 PASS / 0 FAIL |
| `ram-weights-panel-selftest.js` (`node`) | 6 PASS / 0 FAIL |
| `test_installer.py` | 6 tests passed |

`-Uninstall` was verified as well: after removing hooks, panel, module and installed tests, `studio/app.py` and `studio/static/index.html` are byte-identical to the clean v0.5.1 files.

### Unfinished / not validated

- **No physical-disk byte counter A/B.** The evidence is task wall time, the tela HUD load-phase numbers and the RAM working-set state. A controlled `PhysicalDisk\Disk Read Bytes` run with an idle desktop and dropped caches is still open.
- **No fixed-seed frame-level equality test** between the disk and RAM routes. The pipeline is the same official CLI, but this is not yet proven with frame PSNR/hash checks.
- **No forced memory-pressure paging test.** PassMark documents that OSFMount v2+ holds the RAM disk in physical RAM when free memory is available at mount; this run observed the expected memory effect, but did not artificially exhaust RAM to test paging.
- **No live over-limit mount.** The INT8 and preload combinations above were stopped at the planner/arithmetic; the guard was not bypassed to demonstrate an OOM.
- **No standalone launcher.** There is no `tela-ram` wrapper; only the Studio add-on and management CLI.
- **No "This PC" screenshot.** The drive is observed through the helper log and the panel; only a RAM-panel screenshot is included.
- **No controlled A/B against tela's native warm serve.** This release validates only the disk and RAM paths.
- **No new full-length GPU run for v0.2.1.** Stage-sibling reuse is covered by the non-GPU suite and the real-history/state replay; the measured two-stage peak comes from the 03:07 5.89 GiB calibration record.
- **No other GPU/host versions.** Only the machine table above was tested; other GPUs, Studio versions and Windows builds may need different calibration or anchors.
- **No multi-Studio sharing test.**
- **No automated GitHub CI yet.**

### Known limitations

- **Higher host-RAM floor.** This add-on gives up tela's ability to operate with a low host-RAM footprint via file-backed streaming. It reserves a full RAM volume plus the measured private peak plus a reserve; on 64 GB the full INT8 and mixed-INT8 combinations did not fit.
- **Not a replacement for a resident service.** This add-on targets repeated disk I/O for fresh `tela render` processes; tela's native warm serve may be faster in the hot path. It does not modify or replace tela's native warm serve.
- **First use is slower.** The first task for a new model family, or a clearly larger payload outside the envelope, calibrates from disk. The first use of a healthy plan also copies the selected files once (25.17 GiB, about 49 s on this machine). Reuse is where the benefit appears.
- **Only explicit paths are rewritten.** `--preset`, indirect model references, LoRA, VAE, tokenizer, references and output paths stay on their original locations. If a task's weights are reached through a preset, this add-on leaves them on disk.
- **Family-key and envelope boundaries.** Changing the model, quantisation, LoRA, SeedVR2, refmod, cuda-graph or VRAM budget starts a new family and requires calibration. Within a family, changing source media, aspect ratio, frames or reference images works while inside the envelope (frames/pixel-frames >5% or reference pixels >10% triggers the uplift/recalibration rule; different-audio-only coverage adds 1 GiB). Prompts, negative prompts, seeds, output paths and per-run scratch files are ignored. One-pass/two-pass switching now reuses the same-weight stage sibling: the two-stage margin is a heuristic (×1.8 / at least +2 GiB) that deliberately over-estimates, and it still calibrates if the gate fails. Old two-pass baselines have no `base_family`, so a reverse switch to a new single-stage payload may calibrate once; a successful re-run of that two-pass configuration backfills it.
- **Quantized-cache nuance.** For `text=int4`/nvfp4 configurations with an existing generated `TELA_CACHE` quantization cache, the TE may be marked not worth staging because the generated cache, not the source file, is what is read.
- **Calibration and model-sharing assumptions.** A single active Studio writer is assumed; no cross-Studio working-set sharing. The calibration measures process peaks and does not attribute every WDDM/GPU shared host allocation; the reserve is the safety margin.
- **OSFMount is an external dependency.** It requires admin installation and a scheduled task. The helper is a privileged service, albeit loopback/authenticated and fixed-label-only. The add-on does not work on non-Windows.
- **The drive is visible.** While active, the RAM volume appears in File Explorer / This PC as a normal local drive. The vendor formatter truncates the configured label to `TelaRamWeig` on this machine. Do not treat it as persistent storage; its contents are temporary model copies.
- **Unmount can need a fallback.** Windows indexing/antivirus may briefly hold handles on the freshly formatted volume; the helper's normal `-d` may fail and it then uses `-D` on its own idle fixed-label volume. This is intentionally limited to the add-on's volume and only after a normal failure.
- **Top-bar chip layout.** On the 1440 px test window the host Studio layout compresses the top-bar chips; the RAM chip may show only a short prefix even though its title tooltip and click target are present. The panel screenshot is unaffected. The UI is Chinese in this release.
- **No `--force` safety bypass.** If the config is over the health line, the task falls back to disk. Users who want to trade safety margin for a tighter fit must change the documented reserve, not bypass the guard.
- **Studio upgrades overwrite patches.** Re-run the installer after a Studio update; version anchors may change.
- **OSFMount redistribution is not cleared.** The add-on intentionally does not include it. Bundling would require written permission from PassMark.
- **Preview status.** v0.2.1 has only been exercised on the machine above with Studio v0.5.1; v0.4.15 was not re-tested in this round.

### Code provenance (agent)

The core implementation (`studio/ram_weights.py`, the helper/installer scripts, the RAM UI fragments, the tests, and the first draft of this release documentation) was generated with **DeepSeek Harness**, an AI coding agent, using the `deepseek-flash` model, under the direction and review of the human maintainer. The implementation was then tested on the machine described above. The human maintainer is responsible for the repository, technical review, licensing, support and any future changes. This disclosure is part of the release; do not assume the code was written by a human or independently audited.

### Compliance first: do not bundle OSFMount

This is an engineering-compliance note, **not legal advice**.

OSFMount is a free utility from PassMark Software. "Free" is not the same as "redistributable." The installed OSFMount 3.3.1000 `Readme.txt` contains:

- `Copyright (C) 2010-2026 PassMark Software` / `All Rights Reserved`;
- an additional MIT-style permission notice for portions derived from the ImDisk Virtual Disk Driver;

The OSFMount User Guide additionally contains the PassMark End User Licence
Agreement (Part IV).

The MIT notice for ImDisk-derived portions is not a blanket grant to redistribute the complete PassMark OSFMount product. The installed materials do not contain an explicit permission to repackage the OSFMount installer, executables, driver, or help files. Therefore:

- **This repository and its release assets do not include OSFMount**, its installer, `osfmount.com`, `osfmount.sys`, or vendor documentation assets.
- `scripts/install-ram-weights-helper.ps1` expects an OSFMount installation already present on the machine, locates `osfmount.com`, and stops with an instruction if it is missing. The user installs OSFMount from PassMark and accepts PassMark's EULA directly.
- If you want to redistribute OSFMount together with this add-on, first obtain **written permission from PassMark** for the exact version and files, and include the vendor's exact licence and notices. Do not rely on the ImDisk MIT text as permission for the whole product.

Tela-H3-Studio is under its **Source-Available Community License v1.0**. This add-on modifies and extends that project, so this release keeps that licence and marks its changes. tela is under the **Business Source License 1.1**; no tela binaries, source, or model weights are included here. Users obtain tela, Studio, OSFMount, and model weights under their own terms.

See [COMPLIANCE.md](COMPLIANCE.md) for the file-by-file discussion and official links.

### Relationship to other repositories

- **[Tela-H3-Studio](https://github.com/panxxpan/Tela-H3-Studio)** — the host application. This release is an add-on patch for Studio v0.5.1 (v0.1.0 targeted v0.4.15), not a fork. Its `app.py`/`index.html` hooks are marked; the project's Source-Available Community License v1.0 applies to the integration. The upstream project is not affiliated with or endorsing this add-on.
- **[sfumato-ai/tela](https://github.com/sfumato-ai/tela)** — the official engine and CLI. No engine binaries or source are included; this project calls an existing official installation. tela is under the Business Source License 1.1; users must comply with its own terms.
- **OSFMount / PassMark** — the RAM-disk driver and CLI. Not included; user-installed. See [COMPLIANCE.md](COMPLIANCE.md).


### License

This add-on and its modifications are distributed under the **Source-Available Community License, Version 1.0** (modelled after the Sfumato Source-Available Community License v1.0), the same licence as Tela-H3-Studio. The full text is in [LICENSE](LICENSE). Redistributions must keep that licence and copyright notice, indicate modifications, and remain subject to its commercial-use threshold. The original Studio copyright is retained. No tela binaries, no OSFMount binaries, no model weights and no generated user media are included. Third-party details are in [COMPLIANCE.md](COMPLIANCE.md).
