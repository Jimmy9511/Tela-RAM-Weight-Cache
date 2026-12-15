# Design notes and engineering history

This file is the technical appendix to the [Chinese README](../README_CN.md)
and [English README](../README_EN.md).
It records how the RAM add-on behaves, why the health line is where it is, and
what was deliberately not forced.

## 1. Hook placement and command ownership

The add-on is a Studio extension, not a tela engine change:

- `studio/ram_weights.py` is copied into the Studio package.
- `studio/app.py` gets a capture block and an install block before its
  `if __name__ == "__main__":` guard.
- `capture_native` stores the original `TaskManager.run_cmd`.
- If a warm-engine add-on has already wrapped `run_cmd`, the installer puts
  the capture before that wrapper and installs the RAM wrapper **after** it.
  That makes the RAM wrapper the outermost decision layer: when RAM is on it
  can stop the warm daemon and invoke the saved original command; when RAM is
  off it delegates to the warm wrapper unchanged.
- The wrapper only considers `tela render` commands. It rewrites explicit
  `--checkpoint` / `--text-encoder` arguments and leaves everything else
  alone.

The release does not ship or modify the optional warm engine. It only
preserves the ordering when one is already present. The warm guard in the
maintainer's own deployment (refusing warm activation while RAM is enabled)
is a separate local change and is not required for the release to function.

## 2. First-run calibration and history

`choose_plan` has no baseline to use for a new command signature. It must send
the first run to the original disk paths. A background sampler watches the
new `tela.exe` process and records:

- private working-set peak;
- working-set peak;
- shared working-set peak;
- commit peak.

The measurements are persisted in `logs\ram-weights-history.json`. The
signature is a SHA-256 of a normalized argument vector; prompts, negative
prompts, seed and output path are removed, while model identifiers, quant
settings, LoRA and other model-affecting arguments and input paths remain.
While the signature intentionally ignores prompt/seed, changing the rest of
the model pipeline can require recalibration.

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
3. inserts the hooks before the main guard; if the warm marker is present it
   captures the original command before that wrapper and installs the RAM
   wrapper after it;
4. inserts the RAM chip and panel, using the existing warm chip as an anchor
   if present, otherwise the models chip;
5. creates `_backup\tela-ram-weights-<timestamp>\`;
6. does not write `studio_config.json`, does not install OSFMount and does not
   register the helper task;
7. with `--with-tests`, copies the three self-tests into Studio's `scripts`.

`install.py --uninstall` removes the injected blocks, chip, panel, module and
the copied tests (when they still match the package). It leaves the helper
scripts so the separate helper uninstaller can run. The Studio installer
supports a pre-existing warm add-on by ordering, but the warm engine itself is
not part of this release.

In a clean Tela-H3-Studio v0.4.15 tree, the installed self-tests reported
26/26, 2/2 and 5/5; the installer's pure-function tests passed 3/3. Those
tests exercise the app wrapper and helper protocol. The RAM UI insertion was
checked with an inline-JS syntax pass and a real headless-browser panel
capture; there is no automated browser UI test.

## 8. Deliberate release boundaries

- No tela engine source or binary, no OSFMount files, no model weights and no
  generated media are included.
- The add-on is a Studio extension. It does not intercept manual terminal
  `tela render` calls and does not provide a standalone CLI wrapper.
- It requires a user-installed OSFMount. The vendor EULA/freeware terms are
  discussed in [COMPLIANCE.md](../COMPLIANCE.md); no redistribution permission
  was obtained.
- The add-on keeps the official tela CLI and HUD. The maintainer's optional
  warm serve remains separate; in the tested hot case it was still about 4 s
  faster than the native RAM route.

## 9. Open validation

- physical-disk byte counters, idle desktop, dropped caches;
- fixed-seed frame PSNR/hash equality between disk and RAM;
- forced memory-pressure/paging test of the OSFMount volume;
- larger configs on a host with more RAM;
- other Studio/tela versions and GPU models;
- automated CI.
