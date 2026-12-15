# Design notes and engineering history

This file is the technical appendix to the [Chinese README](../README.md)
and [English README](../README_EN.md).
It records how the RAM add-on behaves, why the health line is where it is, and
what was deliberately not forced.

## 1. Hook placement and command ownership

The add-on is a Studio extension, not a tela engine change:

- `studio/ram_weights.py` is copied into the Studio package.
- `studio/app.py` gets a capture block and an install block before its
  final `if __name__ == "__main__": main()` guard. Studio v0.5.1 also has an
  early bootstrap guard (`if __name__ == "__main__": sys.modules[...]`) near
  the top; the installer must skip it, because hooks inserted there run before
  `TaskManager` exists and silently do nothing.
- `capture_native` stores the original `TaskManager.run_cmd`.
- The wrapper only considers `tela render` commands. It rewrites explicit
  `--checkpoint` / `--text-encoder` arguments and leaves everything else
  alone.

## 2. First-run calibration and history

`choose_plan` has no baseline to use for a new model family. It must send the
first run to the original disk paths. A background sampler watches the new
`tela.exe` process and records:

- private working-set peak;
- working-set peak;
- shared working-set peak;
- commit peak.

The measurements are persisted in `logs\ram-weights-history.json` together
with a model-family key and a payload descriptor.

- **Model family** (`family_key`): runtime/exe identity + model files +
  normalised argv, with payload flags (`--ref`, `--ref-mask`, `--first-frame`,
  `--last-frame`, `--canvas`, `--mask`, `--control*`, `-i`/`--input`,
  `--size`, `--frames`, `--duration`, `--audio`) and sampling-schedule flags
  (`--steps`, `--sampler`, `--knots`, `--shift`) replaced by placeholders.
  Model identifiers, quantisation, LoRA, CUDA graph, VRAM budget,
  latent-upscaler model/scale, pixel upscaler, refmods and spark settings
  stay in the family key. Because that split made a one-pass/two-pass toggle
  look like a new weight family, v0.2.1 adds a second key: `base_family_key`
  hashes the same payload with `--latent-upscaler` removed. For a single-stage
  command `base_family == family`; for a two-stage command it equals the
  single-stage sibling's family.
- **Payload envelope** (`payload_descriptor`): width/height, frames,
  pixel-frames, reference-image pixels, latent-upscaler scale and audio mode.
  A guide's frames are the generated frames, not the trimmed output frames.
- **Exact signature v2**: additionally ignores prompts, negative prompts,
  seeds, output paths and per-run scratch files (swap guide, inpaint padding,
  storyboard JSON, stage2_tmp, etc.). It is used for exact hits; family
  baselines cover payload differences.

`choose_family_baseline` covers a payload when its frames and pixel-frames are
within 5% of a baseline and reference-image pixels within 10%; excess inside
that tolerance adds a 1.5× peak uplift. Same-audio baselines are preferred;
if only a different audio mode covers the payload, 1 GiB is added. The
adjusted worst peak becomes the conservative planner input. A payload outside
every envelope calibrates from disk once and extends the family.

### 2.1 One-pass/two-pass stage siblings (v0.2.1)

Adding the second pass only appends `--latent-upscaler <model>:denoise=...:x1.5`;
checkpoint, TE, LoRA and quantisation are unchanged. The stage is therefore
not a weight-family switch. When exact and same-family baselines miss, the
planner calls `choose_stage_sibling_baseline` with the current `base_family`,
matching new entries by `base_family` and older single-stage entries through
`family == base_family` (no migration needed).

- A covering two-stage baseline is preferred for a two-stage run.
- With only a covering single-stage baseline, the two-stage peak is uplifted
  by `max(peak × 1.8, peak + 2 GiB)`; the commit peak gets the same treatment.
  When the latent scale is above 1.5, the factor is multiplied by
  `(scale / 1.5)²`. This is deliberately conservative: observed two-stage
  peaks were 1.13× (0.1 MP, 5.23→5.89 GiB) and roughly 1.3–1.4× (1.5 MP
  full-length), so the heuristic over-estimates. A plan that still misses the
  memory/commit gate falls back to one disk calibration.
- A single-stage run covered only by a two-stage baseline reuses the
  two-stage peak directly (conservative, no uplift), so stage toggling in both
  directions avoids an unnecessary recalibration once entries exist.
- Audio preference (+1 GiB for a different audio mode), payload excess uplift
  (1.5×) and the health line are applied unchanged.

`record_measurement` stores `base_family`; payloads also record `stage2`,
`latent_spec` and `scale`. Old payloads without `stage2` infer it from
`scale > 1.0`. Older two-stage entries that predate `base_family` are still
matched exactly and by same family; their `base_family` is backfilled on the
next exact run, so a reverse switch to a new single-stage payload may calibrate
once. Logs, the panel chip and the RAM panel show `match=stage` as
“同权重族阶段复用” / “same-weight stage reuse” with the two-stage margin.

Baselines recorded by v0.1.0 (no `signature_version`) are kept for audit and
are not matched. Local v2 baselines can be enriched with family/payload
metadata through the optional `logs\ram-weights-enrichment.json` file; it is
local migration data and is not shipped in the release.

The planner's non-reclaimable term is the private WS peak. Shared
file-backing is recorded for diagnostics but is not treated as a hard
reservation; the reserve covers unmodelled kernel/GPU-shared allocations.

## 3. The healthy line

For a managed OSFMount volume:

```text
available_host_ram >= volume_bytes + private_ws_peak + reserve
```

plus a commit-headroom check. `reserve` is `ram_weights_reserve_gb` when
nonzero, otherwise automatic 12.5% of total host RAM, with a 4 GiB minimum.
An external/pre-mounted volume is never mounted or unmounted by this add-on;
it is treated as already allocated and only its free space is checked.

When the current working set is already mounted and exactly matches the
candidate files, the planner does not charge the volume again. It may reduce
the effective reserve by at most 1 GiB, never below the 4 GiB minimum:
`reserve_eff = min(reserve, host_available - peak)`, accepted when
`host_available - peak >= max(4 GiB, reserve - 1 GiB)`. This was added after
the real full-length run: after staging, host-available fell from 48.3 GiB to
21.7 GiB, so a fresh 8 GiB reserve would have rejected `both` by about 0.6 GiB
and unnecessarily downgraded or recopied. `Plan.available_before` uses
`host_available + current volume` for this reuse case so the panel ledger
still adds up.

`auto` tries `both`, then `te`, then `dit`. `both`, `te` and `dit` request
that single candidate. Missing baseline, provider error, an unhealthy plan or
copy failure falls back to the original disk command. There is no planner
`--force`. The only forced operation is the helper's separate retry with
OSFMount `-D` when a normal `-d` failed on its own idle fixed-label volume.

## 4. Drive-letter safety and the provider

The helper is a scheduled task running as the installing user with highest
privileges and a loopback-only, token-authenticated JSON protocol. It accepts
only `status`, `mount(size)` and `unmount`.

Elevated Windows sessions do not reliably see the user's mapped network
drives. An early helper version chose `Z:` and shadowed the user's mapped
network drive. This was a real defect found during local testing. The fix:

- the client sends the drive letters visible in its own session;
- the client also reads `HKCU\Network`;
- the helper scans its own logical drives, its `Get-PSDrive` file-system
  views, `HKCU\Network`, and the installing user's `HKEY_USERS\<SID>\Network`;
- a free letter is selected only after all of those are excluded.

The helper writes a `.tela_ramdisk_owner` marker, grants access to the
installing user, and returns the root. On the test machine the corrected run
selected `V:` while the `Z:` network mapping remained intact.

Normal unmount uses OSFMount `-d`. A freshly formatted volume can be held by
Windows indexing or antivirus even when Studio is idle; if the normal command
is refused, the helper retries with `-D` only for its fixed-label/owned
volume and only when the manager has already decided the working set should
be released. This was observed in the final evidence run.

## 5. Staging and integrity

The selected files are copied under `<root>\tela_ram_weights\...` using
`CopyFileExW` with `FILE_FLAG_NO_BUFFERING` first; if the RAM filesystem
rejects unbuffered I/O, a buffered fallback is used. The copy:

- uses a temporary `.part` file and an atomic replace;
- preserves exact file name, size and modification time (tela cache keys);
- compares the first and last 1 MiB;
- is persisted in `logs\ram-weights-state.json`;
- is reused until explicit unload, mode-off, an incompatible set, clean
  Studio exit or dead-PID startup cleanup.

The planner adds 2% staging overhead (minimum 256 MiB, capped). The working
set is not shared between multiple Studio processes; the design assumes one
active writer.

## 6. Why the larger combinations were not forced

The tests used 64 GB of host RAM. The positive dual-INT4 plan fit:
25.2 GiB RAM volume + ~5.1 GiB private peak + 8 GiB reserve, with measured
available memory around 48–50 GiB. It produced the 56.2 s disk / 84.3 s first
RAM / 28.2 s reused RAM evidence.

The larger files did not fit:

- INT8 DiT Singularity + INT8 TE: ~45.7 GiB volume; private peak ~12 GiB;
  required ~65.7 GiB with the default reserve.
- INT8 DiT + INT4 TE: ~33.9 GiB volume; private peak ~11.9 GiB; required
  ~53.8 GiB.

The tests also tried the proposed `--preload-codecs on` workaround with only
DiT in RAM. In a one-shot render, that option preloads codec memory into the
current process; it is not a cross-task host cache and the process discards
it on exit. Measured private WS rose from ~11.9 GiB to 24.8 GiB (INT4 TE) or
26.4 GiB (INT8 TE), and the TE still had to be read from disk. The smaller
DiT-only plans then required ~52.7–54.3 GiB against ~49.8 GiB available. They
were left at the planning stage rather than mounted or forced.

The guard is intentionally conservative: it prevents tests from turning a
memory-fit argument into an OOM. Lowering the reserve to the 4 GiB minimum is
a user-configurable trade-off, not a hidden override; the release did not
do that.

## 7. What the installer changes

`install.ps1` is a thin wrapper around `installer/install.py`. The Python
installer:

1. validates the target Studio tree and preflight-compiles the generated
   `app.py` before writing;
2. copies the module and helper scripts;
3. inserts the hooks before the final `main()` guard and installs the RAM
   wrapper (the early v0.5.1 bootstrap guard is skipped);
4. inserts the RAM chip and panel, or replaces a previous release's chip/panel
   in place (upgrade from v0.1.0);
5. creates `_backup\tela-ram-weights-<timestamp>\`;
6. does not write `studio_config.json`, does not install OSFMount and does not
   register the helper task;
7. with `--with-tests`, copies the four self-tests into Studio's `scripts`
   (three Python plus one Node fake-DOM panel test).

`install.py --uninstall` removes the injected blocks, chip, panel, module and
the copied tests (when they still match the package). Panel/chip removal is
marker-based, so it also removes a v0.1.0 UI; blank-line padding added by the
installer is consumed, restoring `app.py` and `index.html` byte-for-byte. It
leaves the helper scripts so the separate helper uninstaller can run.

In a clean Tela-H3-Studio v0.5.1 tree, the installed self-tests reported
67/67 (unit), 2/2 (helper), 10/10 (native hook) and 6/6 (Node fake-DOM panel);
the installer's pure-function tests passed 6/6. Uninstall was checked to
restore the clean `app.py` / `index.html` byte-for-byte. The panel test uses a
fake DOM, not a real browser; the real UI was verified manually with the
production Studio and a live full-length task.

## 8. Deliberate release boundaries

- No tela engine source or binary, no OSFMount files, no model weights and no
  generated media are included.
- The add-on is a Studio extension. It does not intercept manual terminal
  `tela render` calls and does not provide a standalone CLI wrapper.
- It requires a user-installed OSFMount. The vendor EULA/freeware terms are
  discussed in [COMPLIANCE.md](../COMPLIANCE.md); no redistribution permission
  was obtained.
- The add-on keeps the official tela CLI and HUD. It does not replace tela's
  native warm serve; it focuses on fresh `tela render` processes.

## 9. Open validation

- physical-disk byte counters, idle desktop, dropped caches;
- fixed-seed frame PSNR/hash equality between disk and RAM;
- forced memory-pressure/paging test of the OSFMount volume;
- larger configs on a host with more RAM;
- other Studio/tela versions and GPU models;
- automated CI.
