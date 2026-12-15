# Tela RAM Weight Cache

**An independent Windows add-on for [Tela-H3-Studio](https://github.com/panxxpan/Tela-H3-Studio) and the official [`tela render`](https://github.com/sfumato-ai/tela) CLI. It keeps selected checkpoint / text-encoder files in an OSFMount RAM volume and passes their paths to the fresh official `tela render` process that Studio starts.**

[English](#english) · [中文](#中文) · [Release notes](RELEASE_NOTES.md) · [Compliance](COMPLIANCE.md)

Repository: [Jimmy9511/Tela-RAM-Weight-Cache](https://github.com/Jimmy9511/Tela-RAM-Weight-Cache)

![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11%20x64-0078D4)
![Status](https://img.shields.io/badge/status-v0.1.0%20preview-orange)
![License](https://img.shields.io/badge/license-Source--Available%20Community%20v1.0-lightgrey)
![OSFMount](https://img.shields.io/badge/OSFMount-not%20bundled-red)

> **One line (EN):** On Windows, Tela RAM Weight Cache puts selected tela DiT/text-encoder files on a RAM disk and lets the official `tela render` CLI read them from RAM instead of the model disk on repeated same-model tasks.
>
> **一句话（中文）：** 在 Windows 上，Tela RAM Weight Cache 把选定的 tela DiT / 文本编码器文件放进内存盘，让官方 `tela render` CLI 在同底座重复创作时从内存读取权重，而不是每次从模型盘读取。

**Version:** 0.1.0 preview · 2026-12-15  
**Tested with:** Tela-H3-Studio v0.4.15, tela v0.5.21 (official cu134), OSFMount 3.3.1000, Windows 10 22H2, 64 GB host RAM, RTX 4080 16 GB.  
**Not a standalone CLI:** this release is a Studio add-on plus a small management CLI. It patches Studio so that **Studio's** fresh `tela render` children use the RAM paths; it does not intercept an unrelated manual `tela render` invocation.  
**OSFMount is not distributed with this project.** See [Compliance first](#compliance-first-do-not-bundle-osfmount) before installing.  
**License:** Source-Available Community License v1.0, inherited from Tela-H3-Studio (see [LICENSE](LICENSE)).  
**Code provenance:** AI-assisted implementation; see [Code provenance](#code-provenance-agent).

---

## English

### One-line summary

Tela RAM Weight Cache is a Windows RAM-disk weight cache for **Tela-H3-Studio** and the **official `tela render` CLI**. The Studio runs a fresh tela process for almost every task; this add-on remembers a measured memory baseline for each model/command configuration, places the selected checkpoint and/or text-encoder files on a local OSFMount RAM volume, and rewrites only those two explicit CLI arguments to the RAM paths. The official CLI still does all rendering and HUD work; no custom tela preview runtime is needed.

### Why this exists

Tela-H3-Studio launches a new `tela render` process for each task. A fresh process must map/read the model files again. On a 64 GB machine with a fast NVMe this is still visible: the INT4 fl2va test loaded 50 DiT blocks in about 23.7 s from disk, while the same load took about 1.8 s after the file was in the RAM working set. A resident serve can keep weights warm across tasks, but it requires a different lifecycle and, in this project's history, a locally compiled preview runtime for the rich HUD. This add-on takes the simpler route: keep the official CLI and official HUD, and remove the repeated weight-read I/O by staging the files in a RAM disk. It does not change tela, its renderer, or the GPU math.

The trade-off is explicit: tela's normal file-backed streaming path can run with a much lower host-RAM floor. This add-on deliberately uses *more* host RAM to hold the working set, in exchange for less repeated disk I/O and continuity across same-base tasks. On 64 GB only the dual-INT4 combination fully fitted in the tested environment; larger INT8 combinations were rejected by the health guard rather than forced.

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

### Requirements

| Component | Tested version | Notes |
|---|---|---|
| Windows | 10 22H2 build 19045, x64 | Windows 10/11 x64 only |
| Tela-H3-Studio | v0.4.15 | The installer targets this version's app/index hooks |
| tela | v0.5.21, official cu134 | The official `bin\tela.exe`; not bundled |
| OSFMount | 3.3.1000 | User-installed; not bundled |
| Python | 3.10.7, Studio's embedded Python | Used by `install.ps1`/`install.py` |
| PowerShell | Windows PowerShell 5.1 | Helper install/uninstall scripts |
| Host RAM | 64 GB in tests | Must fit the planned RAM volume + measured peak + reserve |
| GPU | RTX 4080 16 GB in tests | The add-on does not change VRAM planning |
| Privileges | Administrator for the helper installer | The Studio patch itself does not require admin |

The helper uses Windows scheduled tasks and the OSFMount CLI; this is Windows-only.

### Installation

Close Studio before patching it. Download/extract this release outside or beside your Studio tree.

**1. Install OSFMount (user action, not bundled).**

Download and install OSFMount 3.3.1000 from the [official PassMark page](https://www.osforensics.com/tools/mount-disk-images.html). The helper looks in the standard Program Files locations, or you can pass `-OsFmountPath` later. Accept PassMark's EULA yourself.

**2. Apply the RAM-only Studio patch (no admin required).**

From the release directory, with the Studio embedded Python available:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -StudioRoot "F:\Tela"
```

The installer:

- validates `studio\app.py` and `studio\static\index.html` before writing;
- copies `studio\ram_weights.py` and the helper/management scripts;
- inserts the RAM hooks before the `__main__` guard; if an existing warm-engine add-on is present, it captures the original `run_cmd` before the warm wrapper and installs the RAM wrapper after it;
- adds the RAM chip and panel to the Studio UI;
- creates a backup under `<StudioRoot>\_backup\tela-ram-weights-<timestamp>\`;
- does **not** modify `studio_config.json`, and does **not** install the helper task or OSFMount.

`-DryRun` shows what would change. `-WithTests` also copies the three non-GPU self-tests into `<StudioRoot>\scripts\`.

**3. Install the RAM-disk helper (administrator).**

Open an elevated PowerShell and run the copy installed in Studio:

```powershell
powershell -ExecutionPolicy Bypass -File "F:\Tela\scripts\install-ram-weights-helper.ps1"
```

If OSFMount is in a nonstandard place:

```powershell
powershell -ExecutionPolicy Bypass -File "F:\Tela\scripts\install-ram-weights-helper.ps1" -OsFmountPath "D:\Tools\OSFMount\osfmount.com"
```

This registers the scheduled task `TelaRamDiskHelper` for the current user with highest privileges, writes a token-protected loopback configuration under `C:\ProgramData\TelaRamDisk\helper.json`, and adds a loopback-only firewall rule. The helper accepts only `status`, `mount(size)`, and `unmount`; it does not accept arbitrary commands or paths and operates only on its fixed RAM volume.

**4. Start Studio and open the RAM panel.**

Restart Studio. A RAM chip is added to the top bar. At narrow window widths the host Studio layout may truncate its label; hover for the full title and click it. The panel shows host RAM, provider state, measured baselines, working set, last decision and the controls.

**Optional tests.**

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -StudioRoot "F:\Tela" -WithTests
& "F:\Tela\python_embeded\Scripts\python.exe" "F:\Tela\scripts\ram-weights-selftest.py"
& "F:\Tela\python_embeded\Scripts\python.exe" "F:\Tela\scripts\ram-weights-helper-selftest.py"
& "F:\Tela\python_embeded\Scripts\python.exe" "F:\Tela\scripts\ram-weights-native-hook-selftest.py"
```

The installer's own pure-function tests run from the release directory:

```powershell
& "F:\Tela\python_embeded\Scripts\python.exe" tests\test_installer.py
```

**Uninstall.**

First run the helper uninstaller as administrator, then uninstall the Studio patch:

```powershell
powershell -ExecutionPolicy Bypass -File "F:\Tela\scripts\uninstall-ram-weights-helper.ps1"
powershell -ExecutionPolicy Bypass -File .\install.ps1 -StudioRoot "F:\Tela" -Uninstall
```

Uninstall OSFMount separately if you no longer need it. The Studio installer removes its hooks, UI and module and keeps the helper scripts so the helper uninstaller remains available. `install.py --uninstall` reports if it cannot exactly remove an injected block.

**Studio updates.** Studio upgrades replace `app.py`, `index.html` and possibly scripts. Re-run `install.ps1` after an upgrade and re-check the compatibility of the target Studio version. The installer targets v0.4.15 in this release.

### Usage and tunable parameters

#### Studio UI

1. Click the RAM chip; the panel shows the configuration and live status.
2. Set **Load strategy / 装载策略** to `auto` (default), `both`, `te` or `dit`.
3. Leave **RAM disk folder / 内存盘目录** empty to use the managed OSFMount helper. Enter an existing RAM-disk root to use a pre-mounted volume instead; the add-on will not mount or unmount that external volume.
4. **Reserve memory / 保留内存** `0` means automatic: 12.5% of total host RAM, minimum 4 GiB. A nonzero value is clamped to at least 4 GiB.
5. Press **Save options / 保存选项**, then **Enable / 启用**.
6. Run generations. The first task for a new command configuration runs from disk and records a baseline. A later matching task is the first one that can mount/use RAM.
7. The panel shows the mode, provider, host RAM, baseline count, last measured private WS/commit/shared peaks, the working set and `V:\`-style mount root, downloaded files and the last decision.
8. **Unload working set / 卸载工作集** or **Disable / 关闭** releases the RAM volume. Studio exit and dead-PID startup cleanup also release it.

The panel strings are Chinese because the target Studio deployment is Chinese; the English and Chinese release docs describe the same controls.

#### Management CLI

`<StudioRoot>\scripts\ram-weights.ps1` works with a running Studio (HTTP API) or with `studio_config.json` when Studio is stopped:

```powershell
powershell -ExecutionPolicy Bypass -File "F:\Tela\scripts\ram-weights.ps1" -Status
powershell -ExecutionPolicy Bypass -File "F:\Tela\scripts\ram-weights.ps1" -Enable
powershell -ExecutionPolicy Bypass -File "F:\Tela\scripts\ram-weights.ps1" -Disable
powershell -ExecutionPolicy Bypass -File "F:\Tela\scripts\ram-weights.ps1" -Plan auto
powershell -ExecutionPolicy Bypass -File "F:\Tela\scripts\ram-weights.ps1" -ReserveGB 8
powershell -ExecutionPolicy Bypass -File "F:\Tela\scripts\ram-weights.ps1" -Unload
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

There is also no standalone `tela-ram` wrapper in v0.1.0. The rendering call is still the official `tela render` launched by Studio. Manual `tela render` invocations are not intercepted.

#### Configuration keys

`studio_config.json` gains (all optional; defaults are safe):

| Key | Default | Meaning |
|---|---|---|
| `ram_weights_enabled` | `false` | Enables the native RAM route. Enabling via API also stops the warm daemon and writes `warm_engine_use=false`. |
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

and checks commit headroom. For a pre-mounted/external volume it checks free space in that volume plus the process peak and reserve, and never unmounts the external volume. `reserve` is the configurable part; the measured peak is recorded from the first disk run for the matching command signature.

`auto` tries `both`, then `te`, then `dit`, and takes the first healthy candidate. If none is healthy the task runs from disk and the panel/log records why. `both`, `te` and `dit` request only that candidate; they are not a force switch.

### How it works

- **Studio integration.** The release installs `studio\ram_weights.py` and four hook blocks. On module import, `capture_native` saves the original `TaskManager.run_cmd`. If a warm-engine add-on is present, the capture is inserted before it; the RAM wrapper is installed after it. The wrapper delegates to the previous implementation when RAM mode is disabled, and can stop a warm daemon when RAM mode is enabled.
- **Command recognition.** Only `tela render` commands are considered. The wrapper reads explicit `--checkpoint` and `--text-encoder` values (both `--flag value` and `--flag=value` forms). It resolves them to real files under the model roots. `--preset` and other indirect references are left to disk.
- **First run = calibration.** A command configuration with no recorded baseline runs unmodified from disk. A background sampler reads the new tela process's Private Working Set, Working Set, shared working set and Commit peaks. The strongest private WS and commit values are stored in `logs\ram-weights-history.json` keyed by a normalized command signature. The signature ignores prompts, negative prompts, seeds and output paths, but retains model identities and the other model-affecting arguments and input paths.
- **Selection.** On later runs the planner reads the current host's available RAM, checks the candidate volumes against the measured peak and reserve, and picks the requested/auto subset. It also checks commit headroom. If the text configuration has a generated `TELA_CACHE` quantization cache (`text=int4` / nvfp4 patterns), the TE may be marked not worth staging because the generated cache, not the source file, is what the task reads.
- **Provider.** With an empty mount root, the wrapper asks the installed scheduled-task helper to mount a fixed-label OSFMount volume sized to the chosen files plus a small staging overhead. The client sends the session drive letters plus the registry-network mappings; the helper also scans the current session, `HKCU\Network`, the installing user's registry and file-system drives. It picks a free local letter and never shadows a mapped network drive. It writes a `.tela_ramdisk_owner` marker, grants the current user access, and returns the root path.
- **Staging.** Files are copied with `CopyFileExW` using `FILE_FLAG_NO_BUFFERING` first, with a normal buffered fallback. Size, modification time and a cheap first/last-1 MiB check are used to verify the copy while preserving tela's cache keys. Staging is reused across tasks; an existing valid set is not copied again. Explicit unload, mode-off, an incompatible set, Studio exit or dead-PID startup cleanup release it.
- **Execution.** The command is rewritten only at `--checkpoint` / `--text-encoder` to `V:\tela_ram_weights\...` (the letter is dynamic). The same official `bin\tela.exe render` is launched with the original `--preview on` and HUD path. The official JSON-ish/ANSI HUD is parsed by Studio as usual.
- **No driver or engine hack.** No tela binary or serve API is modified, and no local preview runtime is built or loaded. The RAM disk is created by a separately installed OSFMount. The helper and the add-on fall back to the disk route on provider errors, missing baselines or unhealthy memory.
- **Lifecycle.** A working set lives while a suitable Studio task sequence uses it. There is no multi-Studio sharing; the design assumes one active writer at a time.

### Execution flow: what happens and what you will see

1. **You enable the RAM chip.** The Studio writes `ram_weights_enabled=true`; if a warm daemon is running, it is stopped and `warm_engine_use=false` is written. No RAM disk is created yet.
2. **First task with a new configuration.** The panel may show a calibration state and the measured history count stays unchanged until completion. The official CLI runs from the original model paths. You see the usual tela HUD (loading blocks, encode, sampling, decode) but no new drive, because the memory baseline was missing. The sampler records the peaks after the process ends.
3. **Next matching task.** If the plan is healthy, the helper mounts a new local volume. In Windows Explorer / "This PC" it appears as an ordinary local drive with a dynamic letter (in the test: `V:`). The volume label is `TelaRamWeig` on this machine (the vendor formatter truncated the configured 11+ character label), and the root contains `.tela_ramdisk_owner` plus `tela_ram_weights\`. The first such run also copies the selected files; the Studio panel shows the mode, volume size, files and mount root. The tela HUD then shows the official loading steps. The log's command line contains `--checkpoint V:\tela_ram_weights\...` and `--text-encoder V:\tela_ram_weights\...`.
4. **Later matching tasks.** The same working set is reused without copying. In the test the RAM reuse run took 28.2 s versus 56.2 s for the disk calibration; the DiT load phase dropped from 23.7 s to about 1.8 s. Rendering still starts a fresh tela process; the difference is that the weight file is now in RAM instead of the model disk.
5. **If the plan is unhealthy or the helper is unavailable.** No drive is mounted; the task runs from disk. The panel's "last decision" and `logs\ram-weights.log` explain the reason (for example missing baseline, unavailable OSFMount, insufficient host RAM, insufficient commit headroom, or a stale set). This fallback is intentional and is not an error in the render.
6. **Release.** Clicking Unload/Disable, exiting Studio cleanly, or cleaning a dead-PID state unmounts the drive. In the test the helper first received a normal OSFMount `-d`, which was refused because a Windows handle remained on the freshly formatted volume; it then used its idle fixed-label fallback with `-D` and removed the drive. `V:` disappeared from This PC and the OSFMount volume no longer appeared.
7. **Crash case.** The helper task remains installed. The next Studio start scans state with dead PIDs and releases the orphaned working set. The scheduled task itself may still be shown in Task Scheduler; it is only a loopback helper and does not hold model weights when idle.

A cropped real screenshot of the panel from the test run is in [evidence/studio-ram-panel.png](evidence/studio-ram-panel.png) and is reproduced under Measurements below.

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
| Tela-H3-Studio | v0.4.15 |
| tela | v0.5.21, official cu134 `bin\tela.exe` |
| OSFMount | v3.3.1000, user-installed |
| Background load | DSH, Edge/WebView and WeChat WebView were running; GPU utilization roughly 17–74% during different runs |

The timing data is not a controlled benchmark: the GPU was not idle, and the runs were aimed at functional and memory validation.

### Local measurements

**Success path — INT4 fl2va DiT + INT4/w4a8 TE + turbo 8-step LoRA, 2.5 s / 0.5 MP (928×544, 56 frames).** The TE file is `qwen3vl_32b_minimax_h3_int4.safetensors`; the positive rows use this combination.

| Run | Wall time | DiT load | Notes |
|---|---:|---:|---|
| Native disk calibration | 56.2 s | 23.7 s | Baseline private WS 5.01 GiB, commit 17.90 GiB |
| Native RAM, first use | 84.3 s | 2.3 s | Mounts 25.2 GiB RAM volume; copies 25 GiB once |
| Fresh evidence run | 80.2 s | — | Same history signature; screenshot was taken after this run |
| Native RAM, reuse | 28.2 s | 1.8 s | No copy; working set reused |
| Old warm serve, cold | 120.3 s | — | Includes daemon cold start |
| Old warm serve, hot | 24.2 s | — | `host_resident_bytes` about 28.7 GiB; not included in this release |

- RAM-run private WS peak: 5.09–5.10 GiB; commit peak 17.91 GiB; shared mapping about 15.7 GiB.
- The memory guard uses the private peak, not the reclaimable shared file pages.
- The numeric comparison is useful but not a like-for-like benchmark: different seeds and background load were used. The load-phase difference (23.7 s → about 1.8–2.3 s) and the panel's working-set state are the primary evidence that the RAM path was active.
- The old warm serve was faster in this hot test (24.2 s vs 28.2 s). This add-on is not a drop-in replacement for that hot host cache; the maintainer kept the warm add-on available and this release coexists with it.

**Health-line failures on the 64 GB machine.** None of the following were mounted; the guard was not bypassed.

| Combination | Native disk | Private WS peak | RAM need | Available | Outcome |
|---|---:|---:|---:|---:|---|
| INT8 DiT Singularity + INT8 TE | 144.3 s | 11.98 GiB | both: 45.70 volume + 11.98 + 7.99 = **65.67 GiB** | 48.66 GiB | Not fitted |
| INT8 DiT + INT4 TE | 64.2 s | 11.88 GiB | both: 33.91 + 11.88 + 7.99 = **53.77 GiB** | 48.52 GiB | Not fitted |
| INT8 DiT + INT4 TE, `--preload-codecs on`, DiT only | 104.2 s | 24.80 GiB | 19.92 + 24.80 + 7.99 = **52.71 GiB** | 49.84 GiB | Not fitted |
| INT8 DiT + INT8 TE, `--preload-codecs on`, DiT only | 170.3 s | 26.42 GiB | 19.92 + 26.42 + 7.99 = **54.33 GiB** | 49.84 GiB | Not fitted |

The health-failure rows use the Pika LoRA on the INT8 Singularity DiT; they are a model/quantisation test, not a LoRA benchmark. The no-preload INT8 combinations had private peaks of only 11.88–11.98 GiB. `--preload-codecs on` in a one-shot `tela render` process raised private WS to 24.80–26.42 GiB and still required the TE from disk; it is not a cross-task host cache.

![Tela Studio RAM weight panel](evidence/studio-ram-panel.png)

*Real panel from the test instance; cropped to the panel only. It shows the 25.2 GiB working set mounted at `V:\`, 5 measured baselines and the RAM decision. All unrelated Studio content is excluded.*

More detail and redacted raw excerpts:

- [evidence/measurements.md](evidence/measurements.md)
- [evidence/native-command-excerpt.txt](evidence/native-command-excerpt.txt)
- [evidence/ram-weights-log-excerpt.txt](evidence/ram-weights-log-excerpt.txt)
- [evidence/test-results.txt](evidence/test-results.txt)

Non-GPU verification from a clean Studio v0.4.15 tree after the installer:

| Test | Result |
|---|---:|
| `ram-weights-selftest.py` | 26 PASS / 0 FAIL |
| `ram-weights-helper-selftest.py` | 2 PASS / 0 FAIL |
| `ram-weights-native-hook-selftest.py` | 5 PASS / 0 FAIL |
| `test_installer.py` | 3 tests passed |

### Unfinished / not validated

- **No physical-disk byte counter A/B.** The evidence is task wall time, the tela HUD load-phase numbers and the RAM working-set state. A controlled `PhysicalDisk\Disk Read Bytes` run with an idle desktop and dropped caches is still open.
- **No fixed-seed frame-level equality test** between the disk and RAM routes. The pipeline is the same official CLI, but this is not yet proven with frame PSNR/hash checks.
- **No forced memory-pressure paging test.** PassMark documents that OSFMount v2+ holds the RAM disk in physical RAM when free memory is available at mount; this run observed the expected memory effect, but did not artificially exhaust RAM to test paging.
- **No live over-limit mount.** The INT8 and preload combinations above were stopped at the planner/arithmetic; the guard was not bypassed to demonstrate an OOM.
- **No standalone launcher.** There is no `tela-ram` wrapper; only the Studio add-on and management CLI.
- **No "This PC" screenshot.** The drive is observed through the helper log and the panel; only a RAM-panel screenshot is included.
- **No warm-serve A/B for INT8 combos.** Only the dual-INT4 payload had a warm/cold comparison.
- **No other GPU/host versions.** Only the machine table above was tested; other GPUs, Studio versions and Windows builds may need different calibration or anchors.
- **No multi-Studio sharing test.**
- **No automated GitHub CI yet.**

### Known limitations

- **Higher host-RAM floor.** This add-on gives up tela's ability to operate with a low host-RAM footprint via file-backed streaming. It reserves a full RAM volume plus the measured private peak plus a reserve; on 64 GB the full INT8 and mixed-INT8 combinations did not fit.
- **The hot path is not the fastest.** In the tested dual-INT4 case, the old warm serve was 24.2 s hot versus 28.2 s for the RAM route. The add-on's value is removing repeated disk I/O with the official CLI/HUD, not beating every resident cache.
- **First use is slower.** The first task for a new configuration calibrates from disk. The first use of a healthy plan also copies the selected files once (25 GiB, roughly 40–50 s on this machine). Reuse is where the benefit appears.
- **Only explicit paths are rewritten.** `--preset`, indirect model references, LoRA, VAE, tokenizer, references and output paths stay on their original locations. If a task's weights are reached through a preset, this add-on leaves them on disk.
- **Signatures include the rest of the argument vector.** Changing an input path, model, LoRA or other model-affecting argument may require a new calibration. The signature ignores prompt/negative-prompt/seed/output.
- **Quantized-cache nuance.** For `text=int4`/nvfp4 configurations with an existing generated `TELA_CACHE` quantization cache, the TE may be marked not worth staging because the generated cache, not the source file, is what is read.
- **Calibration and model-sharing assumptions.** A single active Studio writer is assumed; no cross-Studio working-set sharing. The calibration measures process peaks and does not attribute every WDDM/GPU shared host allocation; the reserve is the safety margin.
- **OSFMount is an external dependency.** It requires admin installation and a scheduled task. The helper is a privileged service, albeit loopback/authenticated and fixed-label-only. The add-on does not work on non-Windows.
- **The drive is visible.** While active, the RAM volume appears in File Explorer / This PC as a normal local drive. The vendor formatter truncates the configured label to `TelaRamWeig` on this machine. Do not treat it as persistent storage; its contents are temporary model copies.
- **Unmount can need a fallback.** Windows indexing/antivirus may briefly hold handles on the freshly formatted volume; the helper's normal `-d` may fail and it then uses `-D` on its own idle fixed-label volume. This is intentionally limited to the add-on's volume and only after a normal failure.
- **Top-bar chip layout.** On the 1440 px test window the host Studio layout compresses the top-bar chips; the RAM chip may show only a short prefix even though its title tooltip and click target are present. The panel screenshot is unaffected. The UI is Chinese in this release.
- **No `--force` safety bypass.** If the config is over the health line, the task falls back to disk. Users who want to trade safety margin for a tighter fit must change the documented reserve, not bypass the guard.
- **Studio upgrades overwrite patches.** Re-run the installer after a Studio update; version anchors may change.
- **OSFMount redistribution is not cleared.** The add-on intentionally does not include it. Bundling would require written permission from PassMark.
- **Preview status.** v0.1.0 has only been exercised on the machine and versions listed above.

### Code provenance (agent)

The core implementation (`studio/ram_weights.py`, the helper/installer scripts, the RAM UI fragments, the tests, and the first draft of this release documentation) was generated with **DeepSeek Harness**, an AI coding agent, using the `deepseek-flash` model, under the direction and review of the human maintainer. The implementation was then tested on the machine described above. The human maintainer is responsible for the repository, technical review, licensing, support and any future changes. This disclosure is part of the release; do not assume the code was written by a human or independently audited.

### Relationship to other repositories

- **[Tela-H3-Studio](https://github.com/panxxpan/Tela-H3-Studio)** — the host application. This release is an add-on patch for v0.4.15, not a fork. Its `app.py`/`index.html` hooks are marked; the project's Source-Available Community License v1.0 applies to the integration. The upstream project is not affiliated with or endorsing this add-on.
- **[sfumato-ai/tela](https://github.com/sfumato-ai/tela)** — the official engine and CLI. No engine binaries or source are included; this project calls an existing official installation. tela is under the Business Source License 1.1; users must comply with its own terms.
- **OSFMount / PassMark** — the RAM-disk driver and CLI. Not included; user-installed. See [COMPLIANCE.md](COMPLIANCE.md).
- **Optional warm-engine add-on** — the maintainer's deployment also keeps a local warm-serve/preview-runtime add-on. It is not part of this release. The installer detects the warm `app.py` marker and inserts the native capture before that wrapper; enabling RAM stops the warm daemon and sets `warm_engine_use=false`.

### License

This add-on and its modifications are distributed under the **Source-Available Community License, Version 1.0** (modelled after the Sfumato Source-Available Community License v1.0), the same licence as Tela-H3-Studio. The full text is in [LICENSE](LICENSE). Redistributions must keep that licence and copyright notice, indicate modifications, and remain subject to its commercial-use threshold. The original Studio copyright is retained. No tela binaries, no OSFMount binaries, no model weights and no generated user media are included. Third-party details are in [COMPLIANCE.md](COMPLIANCE.md).

---

## 中文

### 一句话简介

Tela RAM Weight Cache 是面向 **Tela-H3-Studio** 与**官方 `tela render` CLI** 的 Windows 内存盘权重缓存插件。Studio 几乎每个任务都会新建一个 tela 进程；本插件会为每组模型/命令配置记录实测内存基线，把选定的 checkpoint 和/或文本编码器文件放入本地 OSFMount 内存盘，并只把显式 `--checkpoint` / `--text-encoder` 参数改写为内存盘路径。渲染与 HUD 仍由官方 CLI 完成，不需要自编译 tela 预览运行时。

### 开发理由

Tela-H3-Studio 每个任务都会启动新的 `tela render` 进程，新进程就要重新映射/读取模型文件。在 64 GB 内存和 NVMe 的机器上，这一点仍然明显：INT4 fl2va 测试从磁盘加载 50 个 DiT block 约 23.7 s；同一文件放进 RAM 工作集后约 1.8 s。常驻 serve 可以让权重跨任务保持热态，但需要不同的生命周期，而且本项目历史上为了完整 HUD 需要自编译预览运行时。本插件选择更简单的路线：保留官方 CLI 与官方 HUD，用内存盘消除重复的权重读 I/O。它不改 tela、不改渲染器、不改 GPU 计算。

代价是明确的：tela 原本基于文件映射的流式加载可以用较低的主机内存门槛运行；本插件为了减少重复磁盘 I/O、提高同底座连续创作时的连贯性，刻意占用更多主机内存来保留工作集。测试机 64 GB 上只有双 INT4 组合能完整放进内存；更大的 INT8 组合被健康门控拒绝，没有强跑。

### 先讨论合规：不要随包分发 OSFMount

以下为工程合规讨论，**不构成法律意见**。

OSFMount 是 PassMark Software 的免费工具，但“免费”不等于“可再分发”。本机安装的 OSFMount 3.3.1000 `Readme.txt` 中有：

- `Copyright (C) 2010-2026 PassMark Software` / `All Rights Reserved`；
- 针对 ImDisk 衍生部分的一段 MIT 风格许可；

OSFMount User Guide 第 4 部分另包含完整 PassMark 最终用户许可协议（EULA）。

其中的 ImDisk MIT 声明不是对整个 PassMark OSFMount 产品的一揽子再分发授权。本机安装材料中没有找到允许重新打包 OSFMount 安装器、可执行文件、驱动或帮助文件的明确授权。因此：

- **本仓库与发布附件不包含 OSFMount**，也不包含它的安装器、`osfmount.com`、`osfmount.sys` 或厂商文档。
- `scripts/install-ram-weights-helper.ps1` 只查找本机已安装的 OSFMount；找不到就停止并给出安装提示。用户应自行从 PassMark 官方安装并接受其 EULA。
- 如果要把 OSFMount 与本插件一起分发，必须先向 **PassMark 取得针对具体版本和文件的书面许可**，并按厂商要求保留完整许可与声明。不要把 ImDisk 部分的 MIT 文本当作整个产品的授权。

Tela-H3-Studio 使用 **Source-Available Community License v1.0**；本插件的集成补丁是该项目的修改/扩展，因此同样保留该许可证并标注修改。tela 使用 **Business Source License 1.1**；本仓库不包含 tela 二进制、源码或模型权重。tela、Studio、OSFMount 和模型权重都由用户按各自许可获取。

详细讨论与官方链接见 [COMPLIANCE.md](COMPLIANCE.md)。

### 环境要求

| 组件 | 测试版本 | 说明 |
|---|---|---|
| Windows | 10 22H2 build 19045，x64 | 仅 Windows 10/11 x64 |
| Tela-H3-Studio | v0.4.15 | 安装器针对该版本的 app/index 锚点 |
| tela | v0.5.21 官方 cu134 | 使用官方 `bin\tela.exe`，不随包分发 |
| OSFMount | 3.3.1000 | 用户自行安装，不随包分发 |
| Python | 3.10.7（Studio 自带） | `install.ps1` / `install.py` 使用 |
| PowerShell | Windows PowerShell 5.1 | 助手安装/卸载脚本 |
| 主机内存 | 测试机 64 GB | 必须能容纳 RAM 卷 + 实测峰值 + 保留量 |
| GPU | 测试机 RTX 4080 16 GB | 本插件不改变显存规划 |
| 权限 | 安装助手需要管理员 | 安装 Studio 补丁本身不需要管理员 |

助手依赖 Windows 计划任务和 OSFMount 命令行，只能在 Windows 上使用。

### 安装

安装前请关闭 Studio。将发布包解压到 Studio 目录之外或旁边。

**1. 安装 OSFMount（用户自行操作，不随包分发）。**

从 [PassMark 官方页面](https://www.osforensics.com/tools/mount-disk-images.html) 下载安装 OSFMount 3.3.1000。助手会在标准 Program Files 路径查找；也可以稍后传 `-OsFmountPath`。请自行接受 PassMark EULA。

**2. 安装 Studio 的 RAM 补丁（不需要管理员）。**

在发布包目录执行：

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -StudioRoot "F:\Tela"
```

安装器会：

- 写入前校验 `studio\app.py` 与 `studio\static\index.html`；
- 复制 `studio\ram_weights.py` 以及助手/管理脚本；
- 在 `__main__` 守卫前插入 RAM hooks；若已有常驻引擎插件，则在常驻包装之前捕获原始 `run_cmd`，在常驻包装之后安装 RAM 包装；
- 在 Studio UI 中加入 RAM 胶囊与面板；
- 在 `<StudioRoot>\_backup\tela-ram-weights-<timestamp>\` 创建备份；
- **不**修改 `studio_config.json`；
- **不**安装助手任务，**不**安装 OSFMount。

`-DryRun` 只显示计划；`-WithTests` 会把三个非 GPU 自测复制到 `<StudioRoot>\scripts\`。

**3. 安装内存盘助手（管理员）。**

用管理员 PowerShell 执行 Studio 中的副本：

```powershell
powershell -ExecutionPolicy Bypass -File "F:\Tela\scripts\install-ram-weights-helper.ps1"
```

如果 OSFMount 不在默认位置：

```powershell
powershell -ExecutionPolicy Bypass -File "F:\Tela\scripts\install-ram-weights-helper.ps1" -OsFmountPath "D:\Tools\OSFMount\osfmount.com"
```

该脚本为当前用户注册最高权限的计划任务 `TelaRamDiskHelper`，在 `C:\ProgramData\TelaRamDisk\helper.json` 写入受令牌保护的本地回环配置，并添加仅允许回环的防火墙规则。助手只接受 `status`、`mount(size)`、`unmount`，不接受任意命令或路径，只操作自己的固定 RAM 卷。

**4. 启动 Studio 并打开 RAM 面板。**

重启 Studio。顶栏新增 RAM 胶囊；窗口较窄时 Studio 自身布局可能截断胶囊文字，悬停可看到完整标题，点击即可打开面板。面板显示宿主内存、Provider、实测基线、工作集、上次决策以及操作控件。

**可选测试。**

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1 -StudioRoot "F:\Tela" -WithTests
& "F:\Tela\python_embeded\Scripts\python.exe" "F:\Tela\scripts\ram-weights-selftest.py"
& "F:\Tela\python_embeded\Scripts\python.exe" "F:\Tela\scripts\ram-weights-helper-selftest.py"
& "F:\Tela\python_embeded\Scripts\python.exe" "F:\Tela\scripts\ram-weights-native-hook-selftest.py"
```

安装器自身的纯函数测试从发布包执行：

```powershell
& "F:\Tela\python_embeded\Scripts\python.exe" tests\test_installer.py
```

**卸载。**

先用管理员运行助手卸载脚本，再卸载 Studio 补丁：

```powershell
powershell -ExecutionPolicy Bypass -File "F:\Tela\scripts\uninstall-ram-weights-helper.ps1"
powershell -ExecutionPolicy Bypass -File .\install.ps1 -StudioRoot "F:\Tela" -Uninstall
```

不需要 OSFMount 时请自行卸载。Studio 卸载会移除 hooks、UI 和模块，并保留助手脚本以便卸载助手任务；`install.py --uninstall` 若无法精确移除某个注入块会给出警告。

**Studio 升级。** 升级会覆盖 `app.py`、`index.html`，也可能覆盖脚本；升级后需要重新运行 `install.ps1`，并复核目标 Studio 版本。v0.1.0 针对 v0.4.15 测试。

### 使用方法和可调参数

#### Studio 界面

1. 点击顶栏 RAM 胶囊，打开面板；
2. 设置**装载策略**：`auto`（默认）、`both`、`te`、`dit`；
3. **内存盘目录**留空 = 使用管理员助手自动挂载；填入已挂载的 RAM 盘根目录 = 使用已有卷，本插件不会挂载/卸载外部卷；
4. **保留内存** `0` = 自动（总内存的 12.5%，至少 4 GiB）；非零值至少 4 GiB；
5. 点击**保存选项**，再点击**启用**；
6. 开始生成。新命令配置的第一次会走磁盘并记录基线；之后同配置的任务才可能挂载/使用 RAM；
7. 面板显示模式、Provider、宿主内存、基线数量、最近实测的私有 WS/commit/shared 峰值、工作集与 `V:\` 挂载位置、文件、上次决策；
8. **卸载工作集**或**关闭**释放 RAM 卷；Studio 正常退出与 dead-PID 启动清理也会释放。

面板文案为中文，因为目标 Studio 部署是中文版；本双语发布页描述的是同一组控件。

#### 管理 CLI

`<StudioRoot>\scripts\ram-weights.ps1` 可在 Studio 运行时通过 HTTP API 工作，也可在 Studio 停止时读写 `studio_config.json`：

```powershell
powershell -ExecutionPolicy Bypass -File "F:\Tela\scripts\ram-weights.ps1" -Status
powershell -ExecutionPolicy Bypass -File "F:\Tela\scripts\ram-weights.ps1" -Enable
powershell -ExecutionPolicy Bypass -File "F:\Tela\scripts\ram-weights.ps1" -Disable
powershell -ExecutionPolicy Bypass -File "F:\Tela\scripts\ram-weights.ps1" -Plan auto
powershell -ExecutionPolicy Bypass -File "F:\Tela\scripts\ram-weights.ps1" -ReserveGB 8
powershell -ExecutionPolicy Bypass -File "F:\Tela\scripts\ram-weights.ps1" -Unload
```

| 参数 | 含义 |
|---|---|
| `-Status` | 显示配置、Provider、宿主内存、基线、工作集 |
| `-Enable` / `-Disable` | 打开/关闭原生 RAM 轨 |
| `-Plan auto\|both\|te\|dit` | 装载策略，默认 `auto` |
| `-ReserveGB N` | 手动设置保留量；`0` = 自动 |
| `-MountRoot PATH` | 使用已挂载的 RAM 盘目录 |
| `-Unload` | 释放工作集（需要 Studio 运行） |
| `-Port N` | 指定 Studio 端口；通常自动发现 |

**关于 `-auto`、`-force`、`-healthy-line`：** 当前 CLI 用 `-Plan auto` 表示自动选择，用 `-ReserveGB` 调整安全线中唯一可手调的部分。**故意没有 `-force` 开关绕过健康检查**；只有“卷 + 实测峰值 + 保留量”能放下时才装载，否则自动回退磁盘。唯一带“force”的操作是助手在正常卸载失败后，对自己空闲的固定标签卷回退 OSFMount `-D`，这不是规划器强开。

v0.1.0 也**没有独立的 `tela-ram` 包装器**；渲染仍是 Studio 启动官方 `tela render`。手动在终端执行的 `tela render` 不会被本插件拦截。

#### 配置键

`studio_config.json` 新增（均可省略，默认安全）：

| 键 | 默认 | 说明 |
|---|---|---|
| `ram_weights_enabled` | `false` | 启用原生 RAM 轨；通过 API 启用时会停止常驻 daemon 并写入 `warm_engine_use=false` |
| `ram_weights_plan` | `auto` | `auto`、`both`、`te`、`dit` |
| `ram_weights_reserve_gb` | `0` | `0` = 自动（12.5%，至少 4 GiB）；非零至少 4 GiB |
| `ram_weights_mount_root` | `""` | 空 = 助手自动挂载；非空 = 已有 RAM 盘根，本插件不会挂载/卸载它 |

Studio HTTP API（UI 与管理脚本使用）：

- `GET /api/ram-weights/status`
- `POST /api/ram-weights/set` — `{"enabled": true|false}`
- `POST /api/ram-weights/plan` — `{"plan": "auto|both|te|dit", "reserve_gb": N, "mount_root": "..."}`
- `POST /api/ram-weights/unload`

#### 安全线

使用管理卷时，规划器要求：

```text
可用宿主内存 >= RAM 卷字节数 + 实测私有工作集峰值 + 保留量
```

并检查 commit 余量。使用已挂载/外部卷时，只检查该卷空闲空间与进程峰值/保留量，绝不卸载外部卷。`reserve` 是可配置部分；实测峰值来自该命令签名的首次磁盘运行。

`auto` 依次尝试 `both`、`te`、`dit`，取第一个健康方案；都不健康则走磁盘并记录原因。`both`/`te`/`dit` 只请求该候选，不是强开开关。

### 底层原理

- **Studio 集成**：安装 `studio\ram_weights.py` 和四个 hook；导入时 `capture_native` 保存原始 `TaskManager.run_cmd`。如已有常驻引擎插件，捕获块在该插件之前，RAM 包装安装在其后。RAM 关闭时委托给原实现；启用时可停常驻 daemon。
- **命令识别**：只考虑 `tela render`；读取显式 `--checkpoint`、`--text-encoder`（支持 `--flag value` 和 `--flag=value`），解析到模型根下的真实文件。`--preset` 等间接引用不处理。
- **首次 = 校准**：没有基线的配置先原样走磁盘，后台采样新 tela 进程的 Private Working Set、Working Set、共享工作集、Commit 峰值，把私有/commit 峰值写入 `logs\ram-weights-history.json`，按归一化命令签名保存。签名忽略 prompt、负面 prompt、seed、输出路径，保留模型身份与其余影响模型的参数/输入路径。
- **选择**：后续运行读取宿主可用内存，对候选卷检查“卷 + 实测峰值 + 保留量”和 commit 余量，取请求/自动子集。若存在 `text=int4`/nvfp4 生成式 `TELA_CACHE` 量化缓存，TE 源文件可能不再值得搬。
- **Provider**：内存盘目录为空时，通过已安装的计划任务助手机制挂载固定标签 OSFMount 卷，大小为选中文件加上少量 staging 开销。客户端发送当前会话盘符与注册表网络映射；助手还扫描当前会话、`HKCU\Network`、安装用户注册表和文件系统盘符，选择空闲本地盘符，绝不复用已映射网络盘；写入 `.tela_ramdisk_owner` 标记、授予当前用户访问权限，并返回根路径。
- **装载**：优先 `CopyFileExW` + `FILE_FLAG_NO_BUFFERING`，失败回退普通缓冲复制；校验大小、mtime 和首尾各 1 MiB，保护 tela 的量化缓存键。有效工作集跨任务复用，不重复复制；显式卸载、关闭模式、不兼容集、Studio 退出或 dead-PID 清理时释放。
- **执行**：只把 `--checkpoint` / `--text-encoder` 改写成 `V:\tela_ram_weights\...`（盘符动态）；仍启动官方 `bin\tela.exe render`，保留 `--preview on` 与 HUD 路径，Studio 像往常一样解析官方 HUD。
- **不改驱动和引擎**：不改 tela 二进制、serve API，也不构建/加载本地预览运行时；RAM 盘由单独安装的 OSFMount 创建。Provider 错误、基线缺失或不健康时自动回退磁盘。
- **生命周期**：工作集在适合的 Studio 任务序列中保持；不支持多 Studio 共享，设计假定同一时刻一个活跃写者。

### 实际执行流程与可观察现象

1. **启用 RAM 胶囊**：Studio 写 `ram_weights_enabled=true`；若常驻 daemon 在运行则停止并写 `warm_engine_use=false`。此时尚未挂载 RAM 盘。
2. **新配置的第一次任务**：面板可能显示待校准，实测基线数量在任务完成前不变。官方 CLI 从原始模型路径运行；你会看到正常的 tela HUD（块加载、编码、采样、解码），但**不会看到新盘**，因为还没有内存基线。采样器在进程结束后记录峰值。
3. **下一次同配置任务**：若规划健康，助手挂载一个新的本地卷。在“此电脑”中它是一个普通本地盘，盘符动态（本次实测为 `V:`）；卷标在本机显示为 `TelaRamWeig`（厂商格式化程序截断了更长的配置标签），根目录包含 `.tela_ramdisk_owner` 与 `tela_ram_weights\`。首次还会复制选中文件；Studio 面板显示模式、卷大小、文件和挂载位置。随后 tela HUD 显示官方加载进度；日志命令中出现 `--checkpoint V:\tela_ram_weights\...` 与 `--text-encoder V:\tela_ram_weights\...`。
4. **之后的同配置任务**：复用工作集、不再复制。本次实测 RAM 复用 28.2 s，对比磁盘校准 56.2 s；DiT 加载阶段从 23.7 s 降到约 1.8 s。渲染仍启动新的 tela 进程，区别是权重文件已在内存而不是模型盘。
5. **方案不健康或助手不可用**：不会挂载新盘，任务回退磁盘。面板的“上次决策”和 `logs\ram-weights.log` 会说明原因（缺少基线、OSFMount 不可用、宿主内存不足、commit 余量不足或旧工作集不兼容等）。这是设计的回退，不是渲染错误。
6. **释放**：点击卸载/关闭、Studio 正常退出或 dead-PID 清理会卸载卷。本次实测正常卸载被 Windows 句柄拒绝，助手随后用空闲固定标签卷的 `-D` 回退卸载，`V:` 从本机消失，OSFMount 卷不再存在。
7. **崩溃场景**：助手任务保留；下次 Studio 启动会扫描 dead PID 并释放孤儿工作集。空闲时助手只是本地回环服务，不占模型权重。

本次运行的真实面板截图见 [evidence/studio-ram-panel.png](evidence/studio-ram-panel.png)，并在下方测量部分展示。

### 引用的工具与版本

| 工具/项目 | 作用 | 链接 |
|---|---|---|
| Sfumato `tela` | 官方原生 CUDA CLI 渲染器；本插件只改写两个显式路径 | [sfumato-ai/tela](https://github.com/sfumato-ai/tela) |
| Tela-H3-Studio | 本地 Windows 工作台；本包给它的任务运行器打补丁并添加 RAM UI | [panxxpan/Tela-H3-Studio](https://github.com/panxxpan/Tela-H3-Studio) |
| PassMark OSFMount | Windows 内存盘/镜像挂载驱动和 CLI；**不随包分发** | [PassMark OSFMount](https://www.osforensics.com/tools/mount-disk-images.html) |
| ImDisk | OSFMount 驱动部分代码的历史来源；厂商 Readme 对其部分带 MIT 声明 | [ImDisk](https://www.ltr-data.se/opencode.html/#ImDisk) |
| Windows PowerShell | 助手安装、管理包装 | Windows 内置 |
| Python | `studio/ram_weights.py`、安装器、测试 | Studio 自带 Python 3.10.7 |
| .NET csc | 仅用于非 GPU 测试编译假 `tela.exe` | Windows SDK / .NET Framework |

OSFMount 的 User Guide 内含 PassMark EULA；本项目不再分发该 Guide 或厂商二进制。

### 开发/测试机器

| 项目 | 值 |
|---|---|
| 操作系统 | Windows 10 22H2，build 19045，x64 |
| CPU | AMD Ryzen 7 5800X3D，8 核 / 16 线程 |
| 主机内存 | 64 GB（宿主探测可见 63.91 GiB） |
| GPU | NVIDIA GeForce RTX 4080，16 GB（16376 MiB），驱动 621.47 |
| Python | 3.10.7 |
| PowerShell | Windows PowerShell 5.1 |
| Tela-H3-Studio | v0.4.15 |
| tela | v0.5.21 官方 cu134 `bin\tela.exe` |
| OSFMount | v3.3.1000，用户自行安装 |
| 背景负载 | DSH、Edge/WebView、微信 WebView 在运行；不同测试时 GPU 利用率约 17–74% |

计时不是受控基准：GPU 并非空闲，测试目标主要是功能和内存验证。

### 本机实测

**成功路径 —— INT4 fl2va DiT + INT4/w4a8 TE + turbo 8-step LoRA，2.5 s / 0.5 MP（928×544，56 帧）。** TE 文件为 `qwen3vl_32b_minimax_h3_int4.safetensors`。

| 运行 | 实际耗时 | DiT 加载 | 说明 |
|---|---:|---:|---|
| 原生磁盘校准 | 56.2 s | 23.7 s | 基线 private WS 5.01 GiB，commit 17.90 GiB |
| 原生 RAM 首次 | 84.3 s | 2.3 s | 挂载 25.2 GiB RAM 卷，复制 25 GiB 一次 |
| 证据补拍运行 | 80.2 s | — | 同一历史签名；截图在本次运行后截取 |
| 原生 RAM 复用 | 28.2 s | 1.8 s | 不复制，复用工作集 |
| 旧常驻 serve，冷 | 120.3 s | — | 含 daemon 冷启动 |
| 旧常驻 serve，热 | 24.2 s | — | `host_resident_bytes` 约 28.7 GiB；不属于本发布包 |

- RAM 运行的 private WS 峰值 5.09–5.10 GiB；commit 峰值 17.91 GiB；共享映射约 15.7 GiB。
- 内存门控使用私有峰值，不把可回收的共享文件页当作不可回收占用。
- 数据不是严格同 seed/同背景负载的基准；主要证据是 DiT 加载阶段 23.7 s → 约 1.8–2.3 s，以及面板的工作集状态。
- 旧常驻 serve 热态更快（24.2 s 对 28.2 s）。本插件不是热态主机缓存的替代品；维护者仍保留常驻插件，本发布与它共存。

**64 GB 上的健康线失败组合。** 以下都没有实际挂载；没有绕过健康门控。

| 组合 | 原生磁盘 | private WS 峰值 | RAM 需求 | 可用 | 结果 |
|---|---:|---:|---:|---:|---|
| INT8 DiT Singularity + INT8 TE | 144.3 s | 11.98 GiB | both：45.70 卷 + 11.98 + 7.99 = **65.67 GiB** | 48.66 GiB | 未装载 |
| INT8 DiT + INT4 TE | 64.2 s | 11.88 GiB | both：33.91 + 11.88 + 7.99 = **53.77 GiB** | 48.52 GiB | 未装载 |
| INT8 DiT + INT4 TE，`--preload-codecs on`，仅 DiT | 104.2 s | 24.80 GiB | 19.92 + 24.80 + 7.99 = **52.71 GiB** | 49.84 GiB | 未装载 |
| INT8 DiT + INT8 TE，`--preload-codecs on`，仅 DiT | 170.3 s | 26.42 GiB | 19.92 + 26.42 + 7.99 = **54.33 GiB** | 49.84 GiB | 未装载 |

健康线失败行使用 INT8 Singularity + Pika LoRA；这些是模型/量化组合测试，不是 LoRA 性能对比。无 preload 的 INT8 组合 private 峰值只有 11.88–11.98 GiB。单次 `tela render` 的 `--preload-codecs on` 把 private WS 抬到 24.80–26.42 GiB，TE 仍要每次从磁盘读入；它不是跨任务主机缓存。

![Tela Studio RAM 权重面板](evidence/studio-ram-panel.png)

*真实测试实例面板，裁剪到面板本身。显示挂载于 `V:\` 的 25.2 GiB 工作集、5 组实测基线和 RAM 决策；无关 Studio 内容已排除。*

更多数据与脱敏原始摘录：

- [evidence/measurements.md](evidence/measurements.md)
- [evidence/native-command-excerpt.txt](evidence/native-command-excerpt.txt)
- [evidence/ram-weights-log-excerpt.txt](evidence/ram-weights-log-excerpt.txt)
- [evidence/test-results.txt](evidence/test-results.txt)

在干净的 Studio v0.4.15 副本上安装后的非 GPU 验证：

| 测试 | 结果 |
|---|---:|
| `ram-weights-selftest.py` | 26 PASS / 0 FAIL |
| `ram-weights-helper-selftest.py` | 2 PASS / 0 FAIL |
| `ram-weights-native-hook-selftest.py` | 5 PASS / 0 FAIL |
| `test_installer.py` | 3 tests passed |

### 未完成项

- **没有物理磁盘字节计数器 A/B**。现有证据是任务实际耗时、tela HUD 加载阶段数据与 RAM 工作集状态；空闲桌面、清缓存后的 `PhysicalDisk\Disk Read Bytes` 受控对照仍未做。
- **没有固定 seed 的帧级一致性测试**。两条路径运行同一个官方 CLI，但尚未用帧 PSNR/哈希证明 RAM 与磁盘输出逐帧一致。
- **没有强制内存压力的换页实验**。PassMark 文档称 OSFMount v2+ 在挂载时有足够空闲内存会把 RAM 盘保留在物理内存；本机观察到相应内存变化，但没有人为耗尽内存测试 pagefile。
- **没有做超标组合的真实挂载**。上表 INT8 / preload 组合在规划器/算术阶段停止，没有绕过门控去演示 OOM。
- **没有独立启动器**。没有 `tela-ram` 包装命令；只有 Studio 插件和管理 CLI。
- **没有“此电脑”截图**。盘符通过助手日志和面板确认；本包只附带 RAM 面板截图。
- **没有 INT8 组合的常驻 serve A/B**。只有双 INT4 payload 做了 warm/cold 对比。
- **没有其他 GPU/主机版本验证**。仅测试了上表机器；其他显卡、Studio 版本或 Windows 版本可能需要重新校准或调整锚点。
- **没有多 Studio 共享测试。**
- **尚没有自动 GitHub CI。**

### 已知缺陷

- **更高的主机内存门槛**。tela 原先基于文件映射流式加载，可以在很低的主机内存下运行；本插件用完整 RAM 卷 + 实测私有峰值 + 保留量替代，64 GB 上双 INT8 与混合 INT8 都放不下。
- **热态不是最快**。本机双 INT4 测试中旧常驻 serve 热态 24.2 s，RAM 轨 28.2 s。本插件的价值是“官方 CLI/HUD + 降低重复磁盘 I/O”，不是超越所有常驻缓存。
- **首次更慢**。新配置首次走磁盘校准；健康方案第一次使用还要复制选中文件（本次 25 GiB，约 40–50 s）。收益出现在之后的复用。
- **只改写显式路径**。`--preset`、间接模型引用、LoRA、VAE、tokenizer、参考图和输出路径都留在原路径；经 preset 引用的权重仍会读磁盘。
- **签名包含其余参数**。更改输入路径、模型、LoRA 或其他影响模型的参数通常要重新校准；prompt、负面 prompt、seed、输出路径被忽略。
- **量化缓存细则**。`text=int4`/nvfp4 且已存在生成式 `TELA_CACHE` 时，TE 源文件可能不再值得搬，因为任务实际读的是缓存。
- **校准与共享假设**。假定同一时刻一个活跃 Studio；不共享工作集；采样测量进程峰值，不对 WDDM/GPU 共享主机内存逐项归因，余量靠保留量覆盖。
- **OSFMount 是外部依赖**。需要管理员安装和计划任务；助手是特权服务，但仅本地回环、带令牌、固定标签且不接受任意路径。不支持非 Windows。
- **内存盘可见**。激活时在“此电脑”中显示为普通本地盘；本机厂商格式化标签被截断为 `TelaRamWeig`。不要把它当持久磁盘，它只保存临时模型副本。
- **卸载可能需要回退**。Windows 索引/杀毒可能短暂持有刚格式化卷的句柄，正常 `-d` 失败后助手会对自己的空闲固定标签卷使用 `-D`；仅限本插件卷且仅在正常失败后。
- **顶栏胶囊布局**。1440 px 测试窗口下 Studio 自身布局会压缩顶栏胶囊，RAM 胶囊可能只显示短前缀；title 提示与点击区域仍存在。面板截图不受影响。本发布 UI 为中文。
- **没有 `--force` 安全绕过。** 超健康线就回退磁盘；想更紧的余量需要修改文档化的保留量，而不是绕过门控。
- **Studio 升级会覆盖补丁。** 升级后需要重新安装；版本锚点可能改变。
- **OSFMount 再分发未获许可。** 本插件有意不包含；要捆绑必须先取得 PassMark 书面许可。
- **预览状态**：v0.1.0 只在上述机器与版本上验证。

### 代码来源（Agent）

核心实现（`studio/ram_weights.py`、助手/安装脚本、RAM UI 片段、测试以及本文档初稿）由 **DeepSeek Harness**（AI 编码代理，使用 `deepseek-flash` 模型）在人类维护者的方向与审查下生成，并在上述机器上验证。人类维护者对仓库、技术审查、许可、支持和后续变更负责。此处明确披露；不要把代码视为人类独立编写或经过第三方审计。

### 与其他仓库的关联

- **[Tela-H3-Studio](https://github.com/panxxpan/Tela-H3-Studio)**：宿主应用。本发布是针对 v0.4.15 的插件补丁，不是 fork；其 `app.py`/`index.html` hooks 有标记；集成代码沿用该项目的 Source-Available Community License v1.0。上游未认可或背书本插件。
- **[sfumato-ai/tela](https://github.com/sfumato-ai/tela)**：官方引擎与 CLI；本仓库不包含引擎二进制或源码，只调用用户已有的官方安装；tela 使用 Business Source License 1.1，用户需遵守其条款。
- **OSFMount / PassMark**：内存盘驱动和 CLI；不包含，用户自行安装。见 [COMPLIANCE.md](COMPLIANCE.md)。
- **可选的常驻引擎插件**：维护者的部署仍保留本地 warm-serve/预览运行时插件，它不属于本发布。安装器检测 warm 的 `app.py` 标记，在包装之前插入原生捕获；启用 RAM 时会停 warm daemon 并写 `warm_engine_use=false`。

### 许可

本插件及其修改使用 **Source-Available Community License, Version 1.0**（参照 Sfumato Source-Available Community License v1.0），与 Tela-H3-Studio 相同。完整文本见 [LICENSE](LICENSE)。再分发必须保留该许可证与版权声明、标注修改，并继续受其商业使用门槛约束；保留原 Studio 版权。本仓库不包含 tela 二进制、OSFMount 二进制、模型权重或生成用户媒体。第三方细节见 [COMPLIANCE.md](COMPLIANCE.md)。
