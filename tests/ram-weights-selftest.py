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
    def __init__(self, cfg: dict) -> None:
        self.cfg = cfg
        self.saved = None
        self.TASKS = FakeTask()

    def load_config(self):
        return dict(self.cfg)

    def save_config(self, cfg):
        self.saved = dict(cfg)
        self.cfg = dict(cfg)

    def __getattr__(self, name):
        raise AttributeError(name)


def main() -> int:
    global PASS, FAIL
    tmp = Path(tempfile.mkdtemp(prefix="tela-ram-weights-selftest-"))
    rw.LOG_FILE = tmp / "logs" / "ram-weights.log"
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
