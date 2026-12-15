# Measurements and verification

All numbers below are from the development machine and the RAM-only add-on.
They are engineering evidence, not a controlled benchmark.

## v0.2.1 verification (2026-12-16, Studio v0.5.1)

### One-pass -> two-pass stage switch (fix target)

Low-resolution swap test (INT4 ref2va + INT4/w4a8 TE + Pika LoRA, 512x224,
141 frames, `audio generate`), observed on the production Studio while
developing v0.2.1:

- One-pass (`latent_upscaler=off`): 02:57 disk calibration recorded 5.15 GiB;
  02:59:29 task hit RAM `both`, measured peak 5.23 GiB (03:00:46 log).
- Two-pass (`--latent-upscaler h3_upscaler_lms_v0.1.safetensors:denoise=0.45:x1.5`):
  03:05 task required disk calibration and released `V:`; that run (mp=1.5) was
  cancelled. 03:07:47 at mp=0.1 calibrated from disk and recorded 5.89 GiB at
  03:09:42; 03:11:01 and 03:12:47 then hit RAM exactly. That is the
  interruption fixed in v0.2.1.
- Command comparison: the one-pass and two-pass commands differ only by the
  `--latent-upscaler h3_upscaler_lms_v0.1.safetensors:denoise=0.45:x1.5` pair.
  Two-stage family `47e9c9e2...`; the same command without that option hashes
  to `5664f856...`, which equals the single-stage baseline `465f3656...`
  family. Studio did not switch the checkpoint, TE, LoRA or quantisation.
- Fix: `base_family_key` plus same-weight stage-sibling matching. With only a
  covering single-stage baseline, a two-pass run is estimated as
  `max(ceil(peak * 1.8), peak + 2 GiB)` (commit peak scaled the same way);
  a real two-pass baseline is preferred, and a single-stage run covered only
  by a two-pass baseline reuses the conservative two-pass peak.
- Real-history/state replay: copied production history and removed the 47e9
  two-pass entries, keeping the 465f single-stage baseline (5.23 GiB). With
  the real current `V:` working set and release/stage replaced by throwing
  sentinels, replaying the 03:12 two-pass command produced: `match=stage`,
  conservative peak 9.41 GiB, commit 36.53 GB, plan `both`,
  25.17 + 9.41 + 6.0 = 40.58 GiB <= 48.9 GiB available, no release/copy,
  command paths on `V:\`. The measured two-pass peak (5.89 GiB) is below the
  conservative estimate.
- Scope: no new full-length GPU run was added for v0.2.1. The measured
  one-pass/two-pass peaks above are existing production observations; the fix
  validation is the non-GPU suite plus the real-history/state replay.

### Non-GPU tests (clean Studio v0.5.1 copy)

| Test | Result |
|---|---:|
| `scripts\ram-weights-selftest.py` | 67 PASS / 0 FAIL |
| `scripts\ram-weights-helper-selftest.py` | 2 PASS / 0 FAIL |
| `scripts\ram-weights-native-hook-selftest.py` | 10 PASS / 0 FAIL |
| `scripts\ram-weights-panel-selftest.js` (`node`, fake DOM) | 6 PASS / 0 FAIL |
| `tests\test_installer.py` | 6 tests passed |

`install.ps1 -Uninstall` restores `studio/app.py` and `studio/static/index.html`
byte-identically to the clean v0.5.1 files.

---

## v0.2.0 verification (2026-12-16, Studio v0.5.1)

Same development machine (Windows 10 22H2, Ryzen 7 5800X3D, 64 GB RAM,
RTX 4080 16 GB, OSFMount 3.3.1000, tela v0.5.21 official cu134); Studio was
upgraded from v0.4.15 to **v0.5.1**. The desktop was not GPU-idle (DSH, Edge
and WeChat WebView running).

### Same-family full-length run

Request: INT4 ref2va DiT (`minimax-h3-ref2va-int4.safetensors`) + INT4/w4a8 TE
(`qwen3vl_32b_minimax_h3_int4.safetensors`) + Pika LoRA + Latent 3d_conv refine,
141 frames / 1632x928, `audio forced`.

- Family baseline: soyo04 (158 frames / 1408x1056 / forced, 14.30 GiB peak,
  235M pixel-frames). This run's payload is 141f / 1.51 MP = 214M
  pixel-frames, so it is covered by the same family envelope.
- No recalibration: exact signature was new, but `choose_family_baseline`
  selected the soyo04 baseline. Plan: 25.17 GiB volume + 14.30 GiB peak +
  8.0 GiB reserve = 47.47 GiB <= 48.3 GiB available. Log:
  `匹配：同模型族基线（1 组）`.
- Copy/verify of the 25.17 GiB working set: about 49 s.
- HUD: `enc 7.7 s / dit 1061.4 s / dec 29.1 s`; total 20 min 06 s; output
  `soyo06_2pass_01.mp4` (2432x1408, 134 frames).
- RAM run baseline: private WS peak 14.30 GiB, commit 27.35 GiB (17,464
  samples); `state=ram_ok`, `match=family`, `recorded=true`; history 6 entries
  (3 in this family + 3 exact-only).
- Post-task: the `V:` working set stayed loaded (both, 25.17 GiB; host
  available about 22 GiB). A decision-only probe with release/stage disabled
  returned `loaded_reuse=true`, `plan both`, effective reserve 7.38 GiB, and
  the command still using `V:\` paths.
- Reserve: the test machine set `ram_weights_reserve_gb` to 6.0 GiB because
  with the auto 8 GiB reserve and about 46.8 GiB free when unmounted, a fresh
  `both` plan (25.17 + 14.30 + 8.0 = 47.47 GiB) was about 0.6 GiB short.
  During the task about 7.6 GiB remained free.
- This task is DiT-bound. The RAM route mainly cuts weight load/encode
  (about 30 s on the disk round to 7.7 s) and avoids re-reading 25 GiB; it does
  not shorten diffusion math. Short clips show a larger load-phase win (see
  the v0.1.0 dual-INT4 history below).

### Non-GPU tests at v0.2.0 (historical; superseded by the v0.2.1 table above)

| Test | Result |
|---|---:|
| `scripts\ram-weights-selftest.py` | 58 PASS / 0 FAIL |
| `scripts\ram-weights-helper-selftest.py` | 2 PASS / 0 FAIL |
| `scripts\ram-weights-native-hook-selftest.py` | 10 PASS / 0 FAIL |
| `scripts\ram-weights-panel-selftest.js` (`node`, fake DOM) | 5 PASS / 0 FAIL |
| `tests\test_installer.py` | 6 tests passed |

`install.ps1 -Uninstall` was also checked: after removal, `studio/app.py` and
`studio/static/index.html` were byte-identical to the clean v0.5.1 files.

---

## v0.1.0 historical evidence (2026-12-15, Studio v0.4.15)

### Environment

| Item | Value |
|---|---|
| OS | Windows 10 22H2, build 19045, x64 |
| CPU | AMD Ryzen 7 5800X3D, 8 cores / 16 threads |
| Host RAM | 64 GB (63.91 GiB visible to the host probe) |
| GPU | NVIDIA GeForce RTX 4080, 16 GB (16376 MiB), driver 621.47 |
| Python | 3.10.7 (Studio's embedded Python) |
| PowerShell | Windows PowerShell 5.1 |
| Tela-H3-Studio | v0.4.15 |
| tela engine | v0.5.21, official cu134 `bin\tela.exe` |
| OSFMount | v3.3.1000 (user-installed; not distributed) |
| Test date | 2026-12-15 |

The desktop was not GPU-idle: DSH, Edge/WebView, and WeChat WebView were
running in the background (observed GPU utilization roughly 17–74%). Treat
absolute times as indicative. The same model and payload were used for each
comparison row.

## Positive path: dual INT4 files

Model: `minimax-h3-fl2va-int4.safetensors`; TE:
`qwen3vl_32b_minimax_h3_int4.safetensors`; LoRA:
`minimax_h3_fl2v_turbo_8step_v1.0_768p_comfyui_bf16`; 2.5 s / 0.5 MP
(928×544, 56 frames).

| Run | Wall time | DiT load | Notes |
|---|---:|---:|---|
| Native disk calibration | 56.2 s | 23.7 s | Records private WS peak 5.01 GiB, commit 17.90 GiB |
| Native RAM, first use | 84.3 s | 2.3 s | Mounts 25.2 GiB RAM volume; copies 25 GiB once |
| Fresh evidence run | 80.2 s | — | Same history signature; fresh screenshot below |
| Native RAM, reuse | 28.2 s | 1.8 s | No copy; working set reused |

Details:

- Working set: `both`, 25.2 GiB RAM volume; checkpoint 11.0 GiB and TE 13.7 GiB.
- RAM-run private WS peak: 5.09–5.10 GiB; commit peak 17.91 GiB; shared
  mapping about 15.7 GiB. The planner uses the non-reclaimable private peak,
  not the shared file mapping.
- All rows are the native one-shot CLI path.
- The measured eviction-free load phase (DiT) moved from 23.7 s on disk to
  about 1.8–2.3 s when the file was in the RAM working set. Other weights
  (LoRA, VAE, tokenizer, etc.) still come from their original paths.

![RAM panel](studio-ram-panel.png)

The screenshot is cropped strictly to the RAM panel. It was captured from the
test Studio instance while the 25.2 GiB working set was mounted at `V:\`.
The rest of the page is intentionally excluded.

## Health-line failures on this 64 GB machine

The planner condition for a managed RAM volume is:

`available_host_ram >= volume_bytes + measured_private_ws_peak + reserve`

with a commit-headroom check. `reserve` was 7.99 GiB in these runs
(12.5% automatic, minimum 4 GiB). A `both` plan that does not fit is not
forced; the no-force behavior was observed in the code and by the guard
math, and no over-limit mount was attempted.

The health-line failure rows below use the Pika LoRA on the INT8 Singularity
DiT; the positive rows above use the turbo 8-step LoRA on the INT4 base. The
comparison is the model/quantization combination, not a LoRA benchmark.

| Tested combination | Native disk result | Private WS peak | RAM need | Available | Outcome |
|---|---:|---:|---:|---:|---|
| INT8 DiT Singularity + INT8 TE | 144.3 s | 11.98 GiB | both: 45.70 GiB volume + 11.98 + 7.99 = **65.67 GiB** | 48.66 GiB | not fitted; no mount attempted |
| INT8 DiT + INT4 TE | 64.2 s | 11.88 GiB | both: 33.91 + 11.88 + 7.99 = **53.77 GiB** | 48.52 GiB | not fitted; no mount attempted |
| INT8 DiT + INT4 TE, `--preload-codecs on`, RAM only DiT | 104.2 s | 24.80 GiB | DiT-only: 19.92 + 24.80 + 7.99 = **52.71 GiB** | 49.84 GiB | not fitted; no mount attempted |
| INT8 DiT + INT8 TE, `--preload-codecs on`, RAM only DiT | 170.3 s | 26.42 GiB | DiT-only: 19.92 + 26.42 + 7.99 = **54.33 GiB** | 49.84 GiB | not fitted; no mount attempted |

Why the preload rows matter: the same two combinations without
`--preload-codecs on` had private WS peaks of only 11.88 GiB and 11.98 GiB.
In a one-shot `tela render` process, `--preload-codecs on` preloads codec
memory into that process; it is not a cross-task host cache, and the process
exit discards it. It therefore did not replace a RAM-disk TE cache and made
the DiT-only plan worse. See [docs/design-notes.md](../docs/design-notes.md)
for the detailed history.

## Non-GPU tests (v0.1.0 historical)

From a clean Tela-H3-Studio v0.4.15 tree after copying this release's files
with the installer (`--with-tests`):

| Test | Result |
|---|---:|
| `scripts\ram-weights-selftest.py` | 26 PASS / 0 FAIL |
| `scripts\ram-weights-helper-selftest.py` | 2 PASS / 0 FAIL |
| `scripts\ram-weights-native-hook-selftest.py` | 5 PASS / 0 FAIL |
| `tests\test_installer.py` | 3 tests passed |

The native-hook test compiles a fake `tela.exe`, drives the real Studio
`TaskManager.run_cmd`, verifies the first run uses disk names and records a
peak, and verifies the second run uses RAM staging paths. It does not use a
GPU.

## Evidence files

- [studio-ram-panel.png](studio-ram-panel.png) — real RAM panel crop.
- [native-command-excerpt.txt](native-command-excerpt.txt) — redacted actual
  command showing the two `V:\tela_ram_weights\...` arguments.
- [ram-weights-log-excerpt.txt](ram-weights-log-excerpt.txt) — raw Studio and
  OSFMount helper log excerpts, including the mount and forced fallback
  unmount.
- [test-results.txt](test-results.txt) — non-GPU test summary.

Raw deployment paths have been replaced with `<STUDIO>` and `<MODELS>`; prompt
file content and generated media are not included.
