# Measurements and verification

All numbers below are from the development machine and the RAM-only add-on.
They are engineering evidence, not a controlled benchmark.

## Environment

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
| Old warm serve, cold | 120.3 s | — | Includes daemon cold start |
| Old warm serve, hot | 24.2 s | — | `host_resident_bytes` about 28.7 GiB |

Details:

- Working set: `both`, 25.2 GiB RAM volume; checkpoint 11.0 GiB and TE 13.7 GiB.
- RAM-run private WS peak: 5.09–5.10 GiB; commit peak 17.91 GiB; shared
  mapping about 15.7 GiB. The planner uses the non-reclaimable private peak,
  not the shared file mapping.
- The first four rows are the native one-shot CLI path. The last two rows use
  the optional local warm-serve add-on (not part of this release).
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

## Non-GPU tests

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
