"""Unit / plumbing tests for the native RAM weight cache (no GPU, no driver).

Run with python_embeded\\Scripts\\python.exe scripts\\ram-weights-selftest.py
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

try:
    import winreg
except ImportError:
    winreg = None

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from studio import ram_weights as rw  # noqa: E402

MIB = 1024 * 1024
GIB = 1024 * MIB
PASS = 0
FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"PASS {name}")
    else:
        FAIL += 1
        print(f"FAIL {name} {detail}")


class FakeTask:
    def __init__(self) -> None:
        self.cancel_flag = False
        self.logs: list[str] = []
        self.hud: list[list[str]] = []

    def log(self, message: str) -> None:
        self.logs.append(str(message))

    def update_hud(self, lines: list[str]) -> None:
        self.hud.append(list(lines))


class FakeApp:
    def __init__(self, cfg: dict, io_dir: Path | None = None,
                 media_meta: dict[str, dict] | None = None) -> None:
        self.cfg = cfg
        self.saved = None
        self.TASKS = FakeTask()
        self.io_dir = io_dir
        self.media_meta = media_meta or {}

    def load_config(self):
        return dict(self.cfg)

    def save_config(self, cfg):
        self.saved = dict(cfg)
        self.cfg = dict(cfg)

    def _safe_tela_io_dir(self):
        if self.io_dir is None:
            raise AttributeError("_safe_tela_io_dir")
        return self.io_dir

    def probe_media_file(self, path):
        return dict(self.media_meta.get(Path(path).name, {}))

    def __getattr__(self, name):
        raise AttributeError(name)


def main() -> int:
    global PASS, FAIL
    tmp = Path(tempfile.mkdtemp(prefix="tela-ram-weights-selftest-"))
    rw.LOG_FILE = tmp / "logs" / "ram-weights.log"
    rw.ENRICHMENT_FILE = tmp / "logs" / "no-enrichment.json"
    # The hook tests exercise the native branch with a fake app.  Do not let
    # them touch a real warm daemon that may be running on the test machine.
    rw._stop_warm_daemon = lambda: None
    try:
        host = rw.probe_host_memory()
        check("host probe has total/available", host.total_bytes > 1 * GIB and host.available_bytes > 0,
              repr(host))
        if winreg is not None:
            try:
                expected = set()
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Network") as k:
                    i = 0
                    while True:
                        try:
                            s = winreg.EnumKey(k, i)
                        except OSError:
                            break
                        i += 1
                        expected.add(str(s)[0].upper())
                used = set(rw._used_drive_letters())
                check("drive avoidance includes user network mappings", expected <= used,
                      f"expected={sorted(expected)} used={sorted(used)}")
            except OSError:
                check("drive avoidance registry readable", True)

        # Command model resolution + path rewriting
        models = tmp / "models"
        (models / "diffusion_models").mkdir(parents=True)
        (models / "text_encoders").mkdir(parents=True)
        ckpt = models / "diffusion_models" / "ckpt.safetensors"
        te = models / "text_encoders" / "te.safetensors"
        ckpt.write_bytes(b"checkpoint-test")
        te.write_bytes(b"text-encoder-test")
        cfg = {
            "models_dir": str(models),
            "ram_weights_enabled": True,
            "ram_weights_plan": "auto",
            "ram_weights_reserve_gb": 0.0,
            "ram_weights_mount_root": "",
            "text_quant": "w4a8",
        }
        fake = FakeApp(cfg)
        rw._APP = fake
        cmd = [
            str(ROOT / "bin" / "tela.exe"), "render",
            "--models", str(models),
            "--checkpoint", "ckpt.safetensors",
            "--text-encoder", "te.safetensors",
            "--quant", "text=w4a8",
            "--prompt", "a prompt", "--seed", "123", "-o", str(tmp / "out.mp4"),
            "--size", "512x512", "--frames", "5",
        ]
        refs, _ = rw.collect_model_refs(cmd, cfg, None, ROOT)
        check("resolve both model roles", {x["role"] for x in refs} == {"checkpoint", "text_encoder"},
              repr([(x["role"], x["name"]) for x in refs]))
        sig1 = rw.command_signature(cmd, refs, cfg, fake)
        cmd2 = list(cmd)
        cmd2[cmd2.index("--prompt") + 1] = "another prompt"
        cmd2[cmd2.index("--seed") + 1] = "999"
        cmd2[cmd2.index("-o") + 1] = str(tmp / "other.mp4")
        refs2, _ = rw.collect_model_refs(cmd2, cfg, None, ROOT)
        sig2 = rw.command_signature(cmd2, refs2, cfg, fake)
        check("signature ignores prompt/seed/output", sig1 == sig2)

        # Per-run scratch paths must never create a new baseline:
        # swap guide videos, inpaint padding clips, storyboard JSON, etc.
        io_dir = tmp / "io-cache"
        io_dir.mkdir()
        guides = [f"guide_1215_10000{i}_abcdef_in.mp4" for i in (1, 2)]
        meta = {g: {"duration": 5.17, "nb_frames": 124, "width": 1408, "height": 1056, "fps": 24.0}
                for g in guides}
        for g in guides:
            (io_dir / g).write_bytes(b"guide-video")
        fake_io = FakeApp(cfg, io_dir=io_dir, media_meta=meta)
        base = list(cmd) + ["--ref", str(io_dir / guides[0])]
        refs_io, _ = rw.collect_model_refs(base, cfg, None, ROOT)
        sig_a = rw.command_signature(base, refs_io, cfg, fake_io)
        alt = list(cmd) + ["--ref", str(io_dir / guides[1])]
        alt[alt.index("--prompt") + 1] = "different prompt"
        alt[alt.index("--seed") + 1] = "77"
        alt[alt.index("-o") + 1] = str(tmp / "other-out.mp4")
        refs_alt, _ = rw.collect_model_refs(alt, cfg, None, ROOT)
        sig_b = rw.command_signature(alt, refs_alt, cfg, fake_io)
        check("signature ignores per-run swap guide temp name", sig_a == sig_b,
              f"{sig_a} != {sig_b}")
        norm_a = rw._normalized_command(base, app=fake_io)
        check("guide temp normalized to media descriptor",
              "@ephemeral:guide:5.17s:124f:1408x1056" in norm_a, repr(norm_a))
        eq_base = [str(ROOT / "bin" / "tela.exe"), "render",
                   f"--ref={io_dir / guides[0]}"]
        check("--ref=<temp> equals form normalized",
              any(t.endswith("@ephemeral:guide:5.17s:124f:1408x1056")
                  for t in rw._normalized_command(eq_base, app=fake_io)),
              repr(rw._normalized_command(eq_base, app=fake_io)))
        # Stable user reference paths outside the io dir must stay distinct so
        # changing a real reference image still creates a new baseline.
        u1 = list(cmd) + ["--ref", str(tmp / "user-ref-a.png")]
        u2 = list(cmd) + ["--ref", str(tmp / "user-ref-b.png")]
        r1, _ = rw.collect_model_refs(u1, cfg, None, ROOT)
        r2, _ = rw.collect_model_refs(u2, cfg, None, ROOT)
        check("different stable user reference paths create distinct baselines",
              rw.command_signature(u1, r1, cfg, fake_io) != rw.command_signature(u2, r2, cfg, fake_io))
        # A different clip length/size still creates a distinct baseline.
        extra_guide = "guide_1215_100009_999999_in.mp4"
        (io_dir / extra_guide).write_bytes(b"short-guide")
        fake_io.media_meta[extra_guide] = {"duration": 3.04, "nb_frames": 73,
                                           "width": 1632, "height": 928, "fps": 24.0}
        short = list(cmd) + ["--ref", str(io_dir / extra_guide)]
        refs_short, _ = rw.collect_model_refs(short, cfg, None, ROOT)
        check("different clip length/size creates a distinct baseline",
              rw.command_signature(short, refs_short, cfg, fake_io) != sig_a)
        # inpaint padding files: random names, stable media descriptor.
        fake_io.media_meta["inpaint_canvas_1215_100000_abc123.mp4"] = {
            "duration": 10.42, "nb_frames": 250, "width": 1280, "height": 720, "fps": 24.0}
        fake_io.media_meta["inpaint_mask_1215_100000_def456.mp4"] = {
            "duration": 10.42, "nb_frames": 250, "width": 1280, "height": 720, "fps": 24.0}
        for f in list(fake_io.media_meta):
            if f.startswith("inpaint_"):
                (io_dir / f).write_bytes(b"inpaint")
        cmd_inp = [str(ROOT / "bin" / "tela.exe"), "render", "--checkpoint", "ckpt.safetensors",
                   "--canvas", str(io_dir / "inpaint_canvas_1215_100000_abc123.mp4"),
                   "--mask", str(io_dir / "inpaint_mask_1215_100000_def456.mp4") + ":invert:grow=2"]
        norm_inp = rw._normalized_command(cmd_inp, app=fake_io)
        check("inpaint padding temp normalized",
              "@ephemeral:inpaint-canvas:10.42s:250f:1280x720" in norm_inp
              and "@ephemeral:inpaint-mask:10.42s:250f:1280x720:invert:grow=2" in norm_inp,
              repr(norm_inp))
        # Chained post-upscale pass 2 receives -i <out>_stage2_tmp.mp4 (outside
        # the io dir); standalone SeedVR2 embeds a resolved random :seed=N.
        stage2 = tmp / "outputs" / "videos" / "vid_1215_100000_5.2s_928x544_stage2_tmp.mp4"
        stage2.parent.mkdir(parents=True, exist_ok=True)
        stage2.write_bytes(b"stage2")
        fake_io.media_meta[stage2.name] = {"duration": 5.17, "nb_frames": 124,
                                           "width": 928, "height": 544, "fps": 24.0}
        cmd_s2 = [str(ROOT / "bin" / "tela.exe"), "render", "-i", str(stage2),
                  "--upscaler", "seedvr2-3b:seed=12345"]
        norm_s2 = rw._normalized_command(cmd_s2, app=fake_io)
        check("chained pass-2 -i stage2 temp normalized",
              "@ephemeral:stage2:5.17s:124f:928x544" in norm_s2, repr(norm_s2))
        check("standalone upscaler random seed stripped",
              "seed=12345" not in " ".join(norm_s2) and "seedvr2-3b" in norm_s2, repr(norm_s2))
        # Storyboard JSON: prompts/seeds/random file name ignored, timing kept.
        shots_obj = [
            {"prompt": "p1", "seed": 1, "seconds": 5, "ref": "a.png"},
            {"prompt": "p2", "seed": 2, "seconds": 3, "ref": "b.png", "chain": True},
        ]
        s0 = io_dir / "vid_1215_100000_111111_aaaaaa_shots.json"
        s1 = io_dir / "vid_1215_100001_222222_bbbbbb_shots.json"
        s2 = io_dir / "vid_1215_100002_333333_cccccc_shots.json"
        s0.write_text(json.dumps({"shots": shots_obj}), encoding="utf-8")
        s1.write_text(json.dumps({"shots": [dict(x, prompt="changed", seed=99) for x in shots_obj]}),
                      encoding="utf-8")
        s2.write_text(json.dumps({"shots": [dict(shots_obj[0], seconds=6), shots_obj[1]]}),
                      encoding="utf-8")
        sh_cmd = [str(ROOT / "bin" / "tela.exe"), "render", "--checkpoint", "ckpt.safetensors",
                  "--shots", "@" + str(s0)]
        n0 = rw._normalized_command(sh_cmd, app=fake_io)
        n1 = rw._normalized_command(sh_cmd[:5] + ["@" + str(s1)], app=fake_io)
        n2 = rw._normalized_command(sh_cmd[:5] + ["@" + str(s2)], app=fake_io)
        check("storyboard temp name/prompt/seed ignored",
              n0 == n1 and n0[-1].startswith("@ephemeral:shots:"), f"{n0[-1]} vs {n1[-1]}")
        check("storyboard timing change is a distinct baseline", n0 != n2)

        rw_cmd = rw._rewrite_render_command(cmd, {
            "checkpoint": r"R:\tela_ram_weights\diffusion_models\ckpt.safetensors",
            "text_encoder": r"R:\tela_ram_weights\text_encoders\te.safetensors",
        })
        check("rewrite checkpoint and TE", rw_cmd[rw_cmd.index("--checkpoint") + 1].startswith("R:\\") and
              rw_cmd[rw_cmd.index("--text-encoder") + 1].startswith("R:\\"))
        check("other args untouched", "--size" in rw_cmd and "--prompt" in rw_cmd and rw_cmd[-1] == "5")
        cmd_eq = ["tela.exe", "render", "--checkpoint=ckpt.safetensors", "--text-encoder=te.safetensors"]
        rw_eq = rw._rewrite_render_command(cmd_eq, {"checkpoint": "R:\\x", "text_encoder": "R:\\y"})
        check("rewrite --flag=value form", rw_eq[2] == "--checkpoint=R:\\x" and rw_eq[3] == "--text-encoder=R:\\y",
              repr(rw_eq))

        # Synthetic planner checks
        def fake_ref(role, name, size):
            return {"role": role, "name": name, "spec": name, "path": name, "size": size, "mtime_ns": 1}

        refs_big = [fake_ref("checkpoint", "d.safetensors", 300 * MIB),
                    fake_ref("text_encoder", "t.safetensors", 500 * MIB)]
        hist = {"private_ws_peak": 100 * MIB, "commit_peak": 500 * MIB}
        h9 = rw.HostMemory(64 * GIB, 9 * GIB, 10 * GIB, 200 * GIB)
        plan, diag = rw.choose_plan(cfg, cmd, refs_big, None, history_entry=hist, host=h9,
                                    current_state=None, provider_kind="managed")
        check("planner chooses TE-only when both do not fit", bool(plan) and plan.mode == "te",
              f"mode={getattr(plan, 'mode', None)} reason={diag.get('reason')}")
        h10 = rw.HostMemory(64 * GIB, 10 * GIB, 10 * GIB, 200 * GIB)
        plan_b, _ = rw.choose_plan(cfg, cmd, refs_big, None, history_entry=hist, host=h10,
                                   current_state=None, provider_kind="managed")
        check("planner chooses both when fit", bool(plan_b) and plan_b.mode == "both")
        plan_none, d_none = rw.choose_plan(cfg, cmd, refs_big, None, history_entry=None, host=h10,
                                           current_state=None, provider_kind="managed")
        check("no history -> no plan", plan_none is None and "基线" in str(d_none.get("reason")))
        plan_ex, _ = rw.choose_plan(cfg, cmd, refs_big, None, history_entry=hist, host=h9,
                                    current_state=None, provider_kind="existing", provider_free_bytes=20 * GIB)
        check("existing preallocated disk does not charge volume again", bool(plan_ex) and plan_ex.mode == "both")
        cfg_te = dict(cfg, ram_weights_plan="te")
        plan_forced, diag_forced = rw.choose_plan(cfg_te, cmd, refs_big, None, history_entry=hist,
                                                  host=h10,
                                                  current_state=None, provider_kind="managed")
        check("forced TE plan", bool(plan_forced) and plan_forced.mode == "te")

        # A workspace that is already staged is not re-charged/re-copied when
        # host memory moved by a few hundred MiB: reuse may give up at most
        # _LOADED_REUSE_TOLERANCE (1 GiB) of the reserve, never below 4 GiB.
        loaded_refs, _ = rw.collect_model_refs(cmd, cfg, None, ROOT)
        loaded_vol = rw._volume_bytes(loaded_refs)
        loaded_state = {
            "provider_kind": "managed",
            "root": str(tmp / "loaded-root"),
            "volume_bytes": loaded_vol,
            "files": [
                {
                    "role": r["role"], "name": r["name"],
                    "source_path": r["path"], "source_size": r["size"],
                    "source_mtime_ns": r["mtime_ns"], "ram_path": r["path"],
                }
                for r in loaded_refs
            ],
        }
        loaded_peak = 100 * MIB
        loaded_reserve = 8 * GIB  # auto = total/8
        host_loaded = rw.HostMemory(64 * GIB, loaded_peak + 7 * GIB + 512 * MIB,
                                    10 * GIB, 200 * GIB)
        plan_loaded, diag_loaded = rw.choose_plan(
            cfg, cmd, loaded_refs, None, history_entry=hist, host=host_loaded,
            current_state=loaded_state, provider_kind="managed",
        )
        check("loaded workspace reuses with <=1 GiB reserve tolerance",
              bool(plan_loaded) and plan_loaded.mode == "both"
              and plan_loaded.reserve_bytes == int(host_loaded.available_bytes - loaded_peak)
              and int(diag_loaded.get("reserve_effective") or 0) == plan_loaded.reserve_bytes
              and diag_loaded.get("loaded_reuse") is True,
              f"plan={getattr(plan_loaded, 'mode', None)} reserve={getattr(plan_loaded, 'reserve_bytes', None)} diag={diag_loaded.get('loaded_reuse')}")
        plan_noload, _ = rw.choose_plan(
            cfg, cmd, loaded_refs, None, history_entry=hist, host=host_loaded,
            current_state=None, provider_kind="managed",
        )
        check("same memory without a loaded workspace is rejected",
              plan_noload is None, f"plan={getattr(plan_noload, 'mode', None)}")
        host_too_low = rw.HostMemory(64 * GIB, loaded_peak + 6 * GIB + 512 * MIB,
                                     10 * GIB, 200 * GIB)
        plan_low, _ = rw.choose_plan(
            cfg, cmd, loaded_refs, None, history_entry=hist, host=host_too_low,
            current_state=loaded_state, provider_kind="managed",
        )
        check("loaded reuse never drops below the 4 GiB reserve floor",
              plan_low is None, f"plan={getattr(plan_low, 'mode', None)}")

        # text=int4 with a generated cache must not be advertised as a source-file win
        cfg_int4 = dict(cfg, text_quant="int4")
        cache_stem = te.stem
        test_cache = tmp / "cache"
        cache = test_cache / "text-w4a16"
        cache.mkdir(parents=True, exist_ok=True)
        fake_cache = cache / f"{cache_stem}_w4g32_v5_{te.stat().st_size}.bin"
        wrote_cache = not fake_cache.exists()
        try:
            if wrote_cache:
                fake_cache.write_bytes(b"cache")
            cmd_int4 = list(cmd)
            qi = cmd_int4.index("--quant")
            cmd_int4[qi + 1] = "text=int4"
            reads, why = rw._text_encoder_reads_source(cfg_int4, cmd_int4,
                                                       {"TELA_CACHE": str(test_cache)}, te)
            check("TE generated-cache read set is excluded", reads is False, why)
        finally:
            if wrote_cache:
                fake_cache.unlink(missing_ok=True)

        # Real directory provider, staging, rewriting and reuse.
        rw.STATE_FILE = tmp / "logs" / "state.json"
        rw.HISTORY_FILE = tmp / "logs" / "history.json"
        rw._STATE_CACHE = None
        rw._HISTORY_CACHE = None
        ramroot = tmp / "ramdisk"
        ramroot.mkdir()
        cfg2 = dict(cfg, ram_weights_mount_root=str(ramroot))
        fake.cfg = cfg2
        refs, _ = rw.collect_model_refs(cmd, cfg2, None, ROOT)
        sig = rw.command_signature(cmd, refs, cfg2, fake)
        rw.record_measurement(sig, {"private_ws_peak": 100 * MIB, "commit_peak": 500 * MIB,
                                    "ws_peak": 150 * MIB, "shared_ws_peak": 50 * MIB, "samples": 7}, refs)
        task = FakeTask()
        prep = rw.prepare_command(task, list(cmd), ROOT, None, cfg2)
        check("prepare returns a RAM plan", bool(prep.plan) and prep.plan.mode == "both",
              repr(getattr(prep.plan, "as_dict", lambda: None)()))
        check("command was rewritten to staging root", ("tela_ram_weights" in prep.cmd[prep.cmd.index("--checkpoint") + 1]),
              repr(prep.cmd))
        state = rw._state_load()
        check("state written", bool(state) and len(state.get("files") or []) == 2, repr(state))
        if state:
            for f in state["files"]:
                check("staged file mtime/size preserved: " + f["name"],
                      rw._same_file_identity(Path(f["ram_path"]), f["source_size"], f["source_mtime_ns"]))
        before = rw._state_load() or {}
        prep2 = rw.prepare_command(task, list(cmd), ROOT, None, cfg2)
        after = rw._state_load() or {}
        check("second prepare reuses working set", prep2.plan is not None and
              {f.get("ram_path") for f in (before.get("files") or [])} ==
              {f.get("ram_path") for f in (after.get("files") or [])})
        rw._release_state(after, cfg2)
        check("working set cleaned", rw._state_load() is None and
              not (ramroot / rw._STAGE_SUBDIR).exists())

        # A staging failure after mount must unmount the RAM volume instead of
        # leaving the full-size volume reserved.
        class FailProvider:
            kind = "managed"
            preallocated = False

            def __init__(self, root):
                self.root = Path(root)
                self.unmounted = 0

            def mount(self, size_bytes):
                return rw.ProviderStatus(True, "managed", root=str(self.root), mounted=True,
                                         volume_bytes=int(size_bytes), free_bytes=None,
                                         label="TelaRamWeights")

            def unmount(self):
                self.unmounted += 1

        fail_root = tmp / "fail-ram"
        fail_root.mkdir()
        (fail_root / rw._STAGE_SUBDIR).write_bytes(b"blocker")
        fp = FailProvider(fail_root)
        fp_plan = rw.Plan(
            mode="te",
            files=[{"role": "text_encoder", "name": "te.safetensors", "path": str(te),
                    "size": te.stat().st_size}],
            volume_bytes=te.stat().st_size + 1024, measured_peak=1, commit_peak=1,
            reserve_bytes=1, reason="ok", available_before=1, available_after=1,
            provider_kind="managed",
        )
        raised = False
        try:
            rw._stage_files(fp_plan, fp, FakeTask())
        except Exception:
            raised = True
        check("staging failure after mount unmounts the RAM volume",
              raised and fp.unmounted == 1, f"raised={raised} unmounted={fp.unmounted}")

        # Copy helper smoke test
        src = tmp / "copysrc.bin"
        dst = tmp / "copydst.bin"
        src.write_bytes(os.urandom(2 * MIB + 123))
        rw._copy_file_unbuffered(src, dst)
        check("copy preserves mtime and content ends", rw._sample_equal(src, dst))

        # Process peak monitor must observe a child process that allocates memory.
        child_code = (
            "import time\n"
            "x=bytearray(120*1024*1024)\n"
            "for i in range(0,len(x),4096): x[i]=1\n"
            "time.sleep(0.8)\n"
        )
        mon = rw.ProcessPeakMonitor("python.exe", 0.03)
        mon.start()
        child = subprocess.Popen([sys.executable, "-c", child_code],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        child.wait(timeout=30)
        peak = mon.stop()
        check("process monitor records private WS peak", peak.get("samples", 0) > 0 and
              peak.get("private_ws_peak", 0) > 80 * MIB, repr(peak))

        # ---- model-family / payload-envelope reuse --------------------------
        famdir = tmp / "family"
        famdir.mkdir()
        famroot = tmp / "family-ram"
        famroot.mkdir()
        fam_io = tmp / "family-io"
        fam_io.mkdir()
        img = fam_io / "ref.png"
        img.write_bytes(b"ref-image")
        guide_a = fam_io / "guide_1216_100001_aaaaaa_in.mp4"
        guide_b = fam_io / "guide_1216_100002_bbbbbb_in.mp4"
        guide_c = fam_io / "guide_1216_100003_cccccc_in.mp4"
        guide_gen = fam_io / "guide_1216_100004_dddddd_in.mp4"
        for g in (guide_a, guide_b, guide_c, guide_gen):
            g.write_bytes(b"guide")
        fam_meta = {
            img.name: {"width": 2560, "height": 2048, "nb_frames": 0, "duration": 0.0, "fps": 24.0},
            guide_a.name: {"width": 1408, "height": 1056, "nb_frames": 158, "duration": 6.58, "fps": 24.0},
            guide_b.name: {"width": 1632, "height": 928, "nb_frames": 141, "duration": 5.88, "fps": 24.0},
            guide_c.name: {"width": 1408, "height": 1056, "nb_frames": 200, "duration": 8.33, "fps": 24.0},
            guide_gen.name: {"width": 1632, "height": 928, "nb_frames": 141, "duration": 5.88, "fps": 24.0},
        }
        fam_app = FakeApp(cfg, io_dir=fam_io, media_meta=fam_meta)
        rw._APP = fam_app
        rw.HISTORY_FILE = famdir / "history.json"
        rw.STATE_FILE = famdir / "state.json"
        rw.ENRICHMENT_FILE = famdir / "no-enrichment.json"
        rw._HISTORY_CACHE = None
        rw._STATE_CACHE = None
        cfg_fam = dict(cfg, ram_weights_mount_root=str(famroot), ram_weights_reserve_gb=4.0)
        fam_app.cfg = cfg_fam

        def fam_cmd(guide, size, audio="forced", seed=1, out="out.mp4", steps=None,
                    latent=True, latent_spec="up.safetensors:denoise=0.45:x1.5"):
            c = [str(ROOT / "bin" / "tela.exe"), "render",
                 "--models", str(models), "--checkpoint", "ckpt.safetensors",
                 "--text-encoder", "te.safetensors",
                 "--ref", str(img), "--ref", str(guide), "--size", size, "--audio", audio,
                 "--seed", str(seed), "-o", str(tmp / out)]
            if latent:
                c += ["--latent-upscaler", latent_spec]
            if steps is not None:
                c += ["--steps", str(steps)]
            return c

        base_cmd = fam_cmd(guide_a, "1408x1056", seed=11, out="a.mp4")
        base_refs, _ = rw.collect_model_refs(base_cmd, cfg_fam, None, ROOT)
        base_sig = rw.command_signature(base_cmd, base_refs, cfg_fam, fam_app)
        base_family = rw.family_key(base_cmd, base_refs, cfg_fam, fam_app)
        base_base = rw.base_family_key(base_cmd, base_refs, cfg_fam, fam_app)
        base_payload = rw.payload_descriptor(base_cmd, app=fam_app)
        check("payload descriptor has frames/size/audio",
              base_payload.get("frames") == 158 and base_payload.get("width") == 1408
              and base_payload.get("audio") == "forced"
              and base_payload.get("pixel_frames") == 1408 * 1056 * 158,
              repr(base_payload))
        rw.record_measurement(
            base_sig,
            {"private_ws_peak": 100 * MIB, "commit_peak": 500 * MIB, "ws_peak": 150 * MIB,
             "shared_ws_peak": 50 * MIB, "samples": 5},
            base_refs, "disk", family=base_family, base_family=base_base, payload=base_payload,
        )
        stored = rw._load_history().get(base_sig) or {}
        check("record_measurement stores family and payload",
              stored.get("family") == base_family and stored.get("base_family") == base_base
              and stored.get("payload", {}).get("frames") == 158,
              repr(stored))

        alt_cmd = fam_cmd(guide_b, "1632x928", seed=22, out="b.mp4")
        alt_refs, _ = rw.collect_model_refs(alt_cmd, cfg_fam, None, ROOT)
        alt_family = rw.family_key(alt_cmd, alt_refs, cfg_fam, fam_app)
        alt_payload = rw.payload_descriptor(alt_cmd, app=fam_app)
        check("new media/size/seed keeps the same model family",
              alt_family == base_family
              and rw.command_signature(alt_cmd, alt_refs, cfg_fam, fam_app) != base_sig,
              f"{alt_family[:12]} vs {base_family[:12]}")
        info = rw.choose_family_baseline(rw._load_history(), alt_family, alt_payload)
        check("family envelope covers smaller/equal payload",
              bool(info) and info.get("baselines") == 1 and info.get("peak") == 100 * MIB
              and not info.get("audio_uplift"), repr(info))
        prep = rw.prepare_command(FakeTask(), list(alt_cmd), ROOT, None, cfg_fam)
        check("prepare loads RAM from family baseline without exact match",
              bool(prep.plan) and prep.plan.mode == "both"
              and (prep.diag or {}).get("match") == "family"
              and "tela_ram_weights" in prep.cmd[prep.cmd.index("--checkpoint") + 1],
              f"plan={getattr(prep.plan, 'mode', None)} match={(prep.diag or {}).get('match')}")
        rw._release_state(rw._state_load(), cfg_fam)
        rw._STATE_CACHE = None

        big_cmd = fam_cmd(guide_c, "1408x1056", seed=33, out="c.mp4")
        big_refs, _ = rw.collect_model_refs(big_cmd, cfg_fam, None, ROOT)
        big_payload = rw.payload_descriptor(big_cmd, app=fam_app)
        check("larger payload is not covered by family envelope",
              rw.choose_family_baseline(rw._load_history(), base_family, big_payload) is None,
              rw._payload_summary(big_payload))
        prep_big = rw.prepare_command(FakeTask(), list(big_cmd), ROOT, None, cfg_fam)
        reason_big = str(prep_big.reason or "")
        check("larger payload calibrates on disk and explains envelope miss",
              prep_big.plan is None and (prep_big.diag or {}).get("calibration") is True
              and "超出" in reason_big and "包络" in reason_big,
              reason_big)

        gen_cmd = fam_cmd(guide_gen, "1632x928", audio="generate", seed=44, out="gen.mp4")
        gen_refs, _ = rw.collect_model_refs(gen_cmd, cfg_fam, None, ROOT)
        gen_payload = rw.payload_descriptor(gen_cmd, app=fam_app)
        info_gen = rw.choose_family_baseline(rw._load_history(), base_family, gen_payload)
        check("cross-audio family reuse adds 1 GiB uplift",
              bool(info_gen) and info_gen.get("audio_uplift") is True
              and info_gen.get("peak") == 100 * MIB + rw._FAMILY_AUDIO_UPLIFT,
              repr(info_gen))
        check("cross-audio baseline keeps the same family",
              rw.family_key(gen_cmd, gen_refs, cfg_fam, fam_app) == base_family)

        up_cmd = fam_cmd(guide_b, "1632x928", seed=55, out="up.mp4")
        up_cmd[up_cmd.index("--latent-upscaler") + 1] = "up.safetensors:denoise=0.45:x2.0"
        up_refs, _ = rw.collect_model_refs(up_cmd, cfg_fam, None, ROOT)
        check("latent upscaler change starts a new family",
              rw.family_key(up_cmd, up_refs, cfg_fam, fam_app) != base_family)
        step_cmd = fam_cmd(guide_b, "1632x928", seed=66, out="step.mp4", steps=9)
        step_refs, _ = rw.collect_model_refs(step_cmd, cfg_fam, None, ROOT)
        check("steps changes stay in the same family",
              rw.family_key(step_cmd, step_refs, cfg_fam, fam_app) == base_family)

        st = rw._ui_status()
        check("status counts families and exact-only baselines",
              int(st.get("history_current") or 0) == 1 and int(st.get("history_families") or 0) == 1
              and int(st.get("history_exact_only") or 0) == 0,
              repr({k: st.get(k) for k in ("history_current", "history_families", "history_exact_only")}))

        # ---- one-pass <-> two-pass (latent-upscaler) stage-sibling reuse ----
        stagedir = tmp / "stage"
        stagedir.mkdir()
        stageroot = tmp / "stage-ram"
        stageroot.mkdir()
        rw.HISTORY_FILE = stagedir / "history.json"
        rw.STATE_FILE = stagedir / "state.json"
        rw.ENRICHMENT_FILE = stagedir / "no-enrichment.json"
        rw._HISTORY_CACHE = None
        rw._STATE_CACHE = None
        cfg_stage = dict(cfg_fam, ram_weights_mount_root=str(stageroot))
        fam_app.cfg = cfg_stage

        single_cmd = fam_cmd(guide_b, "1632x928", seed=101, out="s1.mp4", latent=False)
        s_refs, _ = rw.collect_model_refs(single_cmd, cfg_stage, None, ROOT)
        s_family = rw.family_key(single_cmd, s_refs, cfg_stage, fam_app)
        s_base = rw.base_family_key(single_cmd, s_refs, cfg_stage, fam_app)
        s_payload = rw.payload_descriptor(single_cmd, app=fam_app)
        two_cmd = fam_cmd(guide_b, "1632x928", seed=102, out="s2.mp4", latent=True)
        t_refs, _ = rw.collect_model_refs(two_cmd, cfg_stage, None, ROOT)
        t_family = rw.family_key(two_cmd, t_refs, cfg_stage, fam_app)
        t_base = rw.base_family_key(two_cmd, t_refs, cfg_stage, fam_app)
        t_payload = rw.payload_descriptor(two_cmd, app=fam_app)
        check("single-stage base family equals its family key",
              s_base == s_family, f"{s_base[:12]} vs {s_family[:12]}")
        check("two-stage adds a distinct family but the same base family",
              t_family != s_family and t_base == s_family,
              f"t={t_family[:12]} base={t_base[:12]} single={s_family[:12]}")
        check("payload records one-pass vs two-pass and scale",
              s_payload.get("stage2") is False and t_payload.get("stage2") is True
              and s_payload.get("scale") == 1.0 and t_payload.get("scale") == 1.5,
              repr((s_payload.get("stage2"), t_payload.get("stage2"),
                    s_payload.get("scale"), t_payload.get("scale"))))
        rw.record_measurement(
            rw.command_signature(single_cmd, s_refs, cfg_stage, fam_app),
            {"private_ws_peak": 100 * MIB, "commit_peak": 500 * MIB,
             "ws_peak": 150 * MIB, "shared_ws_peak": 50 * MIB, "samples": 5},
            s_refs, "disk", family=s_family, base_family=s_base, payload=s_payload,
        )
        sib = rw.choose_stage_sibling_baseline(rw._load_history(), t_base, t_payload)
        expected_stage_peak = 100 * MIB + rw._STAGE2_MIN_EXTRA
        check("two-stage sibling reuses a single-stage baseline with stage uplift",
              bool(sib) and sib.get("baselines") == 1 and sib.get("stage_uplift") is True
              and sib.get("stage_factor") == rw._STAGE2_UPLIFT
              and sib.get("peak") == expected_stage_peak,
              repr(sib))
        prep_stage = rw.prepare_command(FakeTask(), list(two_cmd), ROOT, None, cfg_stage)
        check("prepare loads RAM from a stage-sibling baseline without calibration",
              bool(prep_stage.plan) and prep_stage.plan.mode == "both"
              and (prep_stage.diag or {}).get("match") == "stage"
              and "tela_ram_weights" in prep_stage.cmd[prep_stage.cmd.index("--checkpoint") + 1],
              f"plan={getattr(prep_stage.plan, 'mode', None)} match={(prep_stage.diag or {}).get('match')} reason={prep_stage.reason}")
        rw._release_state(rw._state_load(), cfg_stage)
        rw._STATE_CACHE = None

        check("two-stage uplift scales up with latent-upscaler scale",
              rw._stage2_factor({"stage2": True, "scale": 1.5}, {"stage2": False, "scale": 1.0}) == rw._STAGE2_UPLIFT
              and rw._stage2_factor({"stage2": True, "scale": 2.0}, {"stage2": False, "scale": 1.0}) > rw._STAGE2_UPLIFT
              and rw._stage2_factor({"stage2": True, "scale": 1.5}, {"stage2": True, "scale": 1.5}) == 1.0)

        # A two-stage baseline at a larger payload can cover a single-stage
        # payload that is outside the single-stage baseline; the two-stage peak
        # is then conservative and needs no stage uplift.
        two_big = fam_cmd(guide_c, "1408x1056", seed=103, out="s3.mp4", latent=True)
        tb_refs, _ = rw.collect_model_refs(two_big, cfg_stage, None, ROOT)
        tb_family = rw.family_key(two_big, tb_refs, cfg_stage, fam_app)
        tb_payload = rw.payload_descriptor(two_big, app=fam_app)
        check("two-stage size/guide change keeps the two-stage family",
              tb_family == t_family, f"{tb_family[:12]} vs {t_family[:12]}")
        rw.record_measurement(
            rw.command_signature(two_big, tb_refs, cfg_stage, fam_app),
            {"private_ws_peak": 300 * MIB, "commit_peak": 700 * MIB,
             "ws_peak": 350 * MIB, "shared_ws_peak": 60 * MIB, "samples": 5},
            tb_refs, "disk", family=tb_family, base_family=s_base, payload=tb_payload,
        )
        single_big = fam_cmd(guide_a, "1408x1056", seed=104, out="s4.mp4", latent=False)
        sb_refs, _ = rw.collect_model_refs(single_big, cfg_stage, None, ROOT)
        sb_family = rw.family_key(single_big, sb_refs, cfg_stage, fam_app)
        sb_payload = rw.payload_descriptor(single_big, app=fam_app)
        sib_back = rw.choose_stage_sibling_baseline(rw._load_history(), s_base, sb_payload)
        check("single-stage payload uses a covering two-stage sibling conservatively",
              sb_family == s_family
              and bool(sib_back) and sib_back.get("baselines") == 1
              and sib_back.get("stage_uplift") is False
              and sib_back.get("peak") == 300 * MIB,
              repr(sib_back))
        prep_back = rw.prepare_command(FakeTask(), list(single_big), ROOT, None, cfg_stage)
        check("prepare loads RAM from a two-stage sibling for a single-stage run",
              bool(prep_back.plan) and (prep_back.diag or {}).get("match") == "stage"
              and prep_back.plan.measured_peak == 300 * MIB,
              f"plan={getattr(prep_back.plan, 'mode', None)} match={(prep_back.diag or {}).get('match')} peak={getattr(prep_back.plan, 'measured_peak', None)}")
        rw._release_state(rw._state_load(), cfg_stage)
        rw._STATE_CACHE = None

        rw._APP = fake

        # Legacy baseline migration: re-key through a mapping file, merge, and
        # stay idempotent across reloads.
        mig_dir = tmp / "migration"
        mig_dir.mkdir()
        old_sig = "1" * 64
        new_sig = "2" * 64
        mig_hist = mig_dir / "history.json"
        mig_hist.write_text(json.dumps({old_sig: {
            "signature": old_sig, "private_ws_peak": 123, "ws_peak": 456,
            "shared_ws_peak": 7, "commit_peak": 890, "samples": 7, "observations": 1,
            "updated_at": 100.0, "models": [], "note": "disk"}}), encoding="utf-8")
        mig_map = mig_dir / "migrations.json"
        mig_map.write_text(json.dumps({"version": rw.SIGNATURE_VERSION,
                                       "mappings": {old_sig: {"new_signature": new_sig}}}),
                           encoding="utf-8")
        rw.HISTORY_FILE = mig_hist
        rw.MIGRATIONS_FILE = mig_map
        rw._HISTORY_CACHE = None
        mh = rw._load_history()
        check("legacy baseline migrated to canonical key",
              old_sig not in mh and isinstance(mh.get(new_sig), dict)
              and mh[new_sig].get("samples") == 7
              and mh[new_sig].get("private_ws_peak") == 123
              and mh[new_sig].get("signature_version") == rw.SIGNATURE_VERSION,
              repr(mh))
        rw._HISTORY_CACHE = None
        mh2 = rw._load_history()
        check("baseline migration is idempotent",
              mh2[new_sig].get("samples") == 7
              and (mig_dir / "history.pre-migration.json").is_file(),
              repr(mh2))
        # A mapping written for another signature version must not be applied.
        old_sig2 = "3" * 64
        new_sig2 = "4" * 64
        bad_hist = mig_dir / "history-v1.json"
        bad_map = mig_dir / "migrations-v1.json"
        bad_hist.write_text(json.dumps({old_sig2: {
            "signature": old_sig2, "private_ws_peak": 5, "ws_peak": 6,
            "shared_ws_peak": 7, "commit_peak": 8, "samples": 1, "observations": 1,
            "updated_at": 1.0, "models": [], "note": "disk"}}), encoding="utf-8")
        bad_map.write_text(json.dumps({"version": 1, "mappings": {old_sig2: {"new_signature": new_sig2}}}),
                           encoding="utf-8")
        rw.HISTORY_FILE = bad_hist
        rw.MIGRATIONS_FILE = bad_map
        rw._HISTORY_CACHE = None
        bh = rw._load_history()
        check("migration version mismatch is ignored", old_sig2 in bh and new_sig2 not in bh,
              repr(bh))
        rw.MIGRATIONS_FILE = tmp / "logs" / "no-migrations.json"

        # One-off enrichment attaches family/payload metadata to old v2 entries.
        enr_hist = mig_dir / "enrich-history.json"
        enr_file = mig_dir / "enrichment.json"
        enr_sig = "5" * 64
        enr_family = "f" * 64
        enr_payload = {
            "v": rw.PAYLOAD_VERSION, "width": 1408, "height": 1056, "frames": 158,
            "pixel_frames": 1408 * 1056 * 158, "ref_pixels": 7602176, "scale": 1.5,
            "scaled_pixel_frames": 528574464, "audio": "forced", "complete": True,
        }
        enr_hist.write_text(json.dumps({enr_sig: {
            "signature": enr_sig, "signature_version": rw.SIGNATURE_VERSION,
            "private_ws_peak": 111, "commit_peak": 222, "samples": 1, "observations": 1,
            "updated_at": 1.0, "models": [], "note": "disk"}}), encoding="utf-8")
        enr_file.write_text(json.dumps({
            "family_version": rw.FAMILY_VERSION,
            "entries": {enr_sig: {"family": enr_family, "payload": enr_payload}},
        }), encoding="utf-8")
        rw.HISTORY_FILE = enr_hist
        rw.ENRICHMENT_FILE = enr_file
        rw._HISTORY_CACHE = None
        eh = rw._load_history()
        check("enrichment attaches family/payload without changing peaks",
              eh[enr_sig].get("family") == enr_family
              and eh[enr_sig].get("payload", {}).get("frames") == 158
              and eh[enr_sig].get("private_ws_peak") == 111,
              repr(eh.get(enr_sig)))
        rw._HISTORY_CACHE = None
        eh2 = rw._load_history()
        check("enrichment is idempotent and backs up history",
              eh2[enr_sig].get("payload", {}).get("frames") == 158
              and (mig_dir / "enrich-history.pre-enrichment.json").is_file(),
              repr(eh2.get(enr_sig)))
        bad_enr = mig_dir / "enrichment-bad.json"
        bad_enr.write_text(json.dumps({"family_version": 999,
                                       "entries": {enr_sig: {"family": "x" * 64}}}),
                           encoding="utf-8")
        enr_hist2 = mig_dir / "enrich-history-2.json"
        enr_hist2.write_text(json.dumps({enr_sig: {
            "signature": enr_sig, "signature_version": rw.SIGNATURE_VERSION,
            "private_ws_peak": 1, "commit_peak": 1, "samples": 1, "observations": 1,
            "updated_at": 1.0, "models": [], "note": "disk"}}), encoding="utf-8")
        rw.HISTORY_FILE = enr_hist2
        rw.ENRICHMENT_FILE = bad_enr
        rw._HISTORY_CACHE = None
        eh3 = rw._load_history()
        check("enrichment version mismatch is ignored", "family" not in eh3[enr_sig],
              repr(eh3.get(enr_sig)))
        rw.ENRICHMENT_FILE = tmp / "logs" / "no-enrichment.json"

        # API/config shape smoke (no FastAPI)
        rw.STATE_FILE = tmp / "logs" / "state.json"
        rw.HISTORY_FILE = tmp / "logs" / "history.json"
        fake.cfg = cfg2
        check("status payload has host/provider/working_set",
              all(k in rw._ui_status() for k in ("host", "provider", "working_set", "enabled")))

        # The Studio hook must never run the official process twice when the
        # official invocation itself throws.
        class HookTaskManager:
            def __init__(self):
                self.calls = []
                self.raise_official = False

            def run_cmd(self, cmd, cwd=None, env=None, capture_tela_hud=False):
                self.calls.append(list(cmd))
                if self.raise_official:
                    raise OSError("official child failed")
                return 0

        class HookApp:
            TaskManager = HookTaskManager

            def __init__(self, cfg):
                self.cfg = dict(cfg)

            def load_config(self):
                return dict(self.cfg)

            def save_config(self, cfg):
                self.cfg = dict(cfg)

        hcfg = dict(cfg2, ram_weights_enabled=False)
        happ = HookApp(hcfg)
        rw._APP = happ
        rw._OFFICIAL_RUN_CMD = None
        rw._NATIVE_RUN_CMD_INSTALLED = False
        rw.capture_native(happ)
        rw.install(happ)
        tm = happ.TaskManager()
        tm.run_cmd(list(cmd))
        check("native hook delegates unchanged when disabled",
              len(tm.calls) == 1 and tm.calls[0][0] == cmd[0])
        happ.cfg = dict(hcfg, ram_weights_enabled=True, ram_weights_mount_root=str(ramroot))
        rw._STATE_CACHE = None
        rw._HISTORY_CACHE = None
        # Need a fresh history so this command takes the disk-calibration path.
        rw.HISTORY_FILE = tmp / "logs" / "history-hook.json"
        rw._HISTORY_CACHE = None
        tm.calls.clear()
        if (tmp / "logs").exists():
            for p in (tmp / "logs").glob("history-hook.json"):
                p.unlink()
        tm = happ.TaskManager()
        tm.run_cmd(list(cmd))
        check("native hook invokes official exactly once on calibration path",
              len(tm.calls) == 1, repr(len(tm.calls)))
        tm.calls.clear()
        tm.raise_official = True
        raised = False
        try:
            tm.run_cmd(list(cmd))
        except OSError:
            raised = True
        check("native hook does not double-run when official raises",
              raised and len(tm.calls) == 1, repr(len(tm.calls)))
    finally:
        try:
            rw._release_for_disk(rw._cfg())
        except Exception:
            pass
        rw._APP = None
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{PASS} PASS, {FAIL} FAIL")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
