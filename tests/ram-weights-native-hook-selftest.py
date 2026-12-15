"""Integration test for the native Studio hook without a GPU.

Builds a tiny fake tela.exe that logs its argv and allocates ~96 MiB of host
memory for 1.4 s, then drives the real Studio TaskManager.run_cmd wrapper:

  first run  -> calibration path (disk paths), records measured host peak
  second run -> healthy plan, argv uses the RAM staging paths

The test never touches tela's GPU path and never changes studio_config.json.
Run it in a separate process; it imports studio.app for the real wrapper.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_CSC_CANDIDATES = [
    r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe",
    r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe",
]

_FAKE_TELA_CS = r"""
using System;
using System.IO;
using System.Threading;

class FakeTela
{
    static int Main(string[] args)
    {
        string log = Environment.GetEnvironmentVariable("FAKE_TELA_LOG");
        if (!string.IsNullOrEmpty(log))
            File.AppendAllText(log, string.Join("|", args) + "\n");
        if (args.Length < 1 || args[0] != "render")
        {
            Console.Error.WriteLine("tela: fake only supports render");
            return 2;
        }
        int mb = 96;
        try
        {
            string env = Environment.GetEnvironmentVariable("FAKE_TELA_MB");
            if (!string.IsNullOrEmpty(env)) mb = int.Parse(env);
        }
        catch { }
        byte[] mem = new byte[Math.Max(1, mb) * 1024 * 1024];
        for (int i = 0; i < mem.Length; i += 4096) mem[i] = 1;
        Console.Error.WriteLine("text_encoder prefix=miss");
        Console.Error.WriteLine("dit_stream resident=5/5");
        Console.Error.WriteLine("decode 1.0s");
        Console.Out.Flush();
        Console.Error.Flush();
        Thread.Sleep(1400);
        GC.KeepAlive(mem);
        return 0;
    }
}
"""


def _compile_fake(dst: Path) -> bool:
    csc = next((c for c in _CSC_CANDIDATES if Path(c).is_file()), "")
    if not csc:
        return False
    src = dst.with_suffix(".cs")
    src.write_text(_FAKE_TELA_CS, encoding="utf-8")
    r = subprocess.run([csc, "/nologo", "/target:exe", f"/out:{dst}", str(src)],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if r.returncode != 0:
        print(r.stdout)
        return False
    return dst.is_file()


def main() -> int:
    if os.name != "nt":
        print("SKIP (Windows only)")
        return 0
    tmp = Path(tempfile.mkdtemp(prefix="tela-native-hook-selftest-"))
    # Redirect every persistent RAM-weight asset before importing Studio: the
    # import log and startup orphan cleanup must not touch the deployment.
    logs = tmp / "logs"
    env = {
        "TELA_RAM_WEIGHTS_STATE_DIR": str(logs),
        "TELA_RAM_WEIGHTS_STATE_FILE": str(logs / "state.json"),
        "TELA_RAM_WEIGHTS_HISTORY_FILE": str(logs / "history.json"),
        "TELA_RAM_WEIGHTS_ENRICHMENT_FILE": str(logs / "enrichment.json"),
        "TELA_RAM_WEIGHTS_LOG": str(logs / "ram-weights.log"),
        "TELA_RAM_HELPER_CONFIG": str(tmp / "no-helper.json"),
    }
    old_env = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    try:
        fake = tmp / "fake-tela" / "tela.exe"
        fake.parent.mkdir(parents=True)
        if not _compile_fake(fake):
            print("SKIP (csc.exe unavailable or fake compile failed)")
            return 0
        # Studio's warm_engine install registers an atexit handler that would
        # otherwise stop a real resident daemon owned by this Windows account.
        try:
            from studio import warm_engine as _we  # noqa: E402
            _we.shutdown = lambda: None
        except Exception:
            pass
        from studio import app as sa  # noqa: E402
        from studio import ram_weights as rw  # noqa: E402

        sa.DEBUG_LOG_FILE = tmp / "debug.log"
        models = tmp / "models"
        (models / "diffusion_models").mkdir(parents=True)
        (models / "text_encoders").mkdir(parents=True)
        (models / "diffusion_models" / "ckpt.safetensors").write_bytes(b"x" * (2 * 1024 * 1024))
        (models / "text_encoders" / "te.safetensors").write_bytes(b"y" * (2 * 1024 * 1024))
        ramroot = tmp / "ramdisk"
        ramroot.mkdir()
        cfg = {
            "models_dir": str(models),
            "ram_weights_enabled": True,
            "ram_weights_plan": "auto",
            "ram_weights_reserve_gb": 0.0,
            "ram_weights_mount_root": str(ramroot),
            "text_quant": "w4a8",
            "comfyui_fallback": False,
        }
        rw._cfg = lambda: dict(cfg)
        rw._stop_warm_daemon = lambda: None
        # Emulate Studio's per-run scratch directory: every run gets a fresh
        # swap guide video name while the media shape stays the same.
        io_dir = tmp / "io-cache"
        io_dir.mkdir()
        guide_meta = {"duration": 5.17, "nb_frames": 124, "width": 1408, "height": 1056, "fps": 24.0}
        guide_meta_short = {"duration": 4.17, "nb_frames": 100, "width": 1408, "height": 1056, "fps": 24.0}
        guides = [io_dir / f"guide_1215_00000{i}_abcdef_in.mp4" for i in (1, 2, 3)]
        for g in guides:
            g.write_bytes(b"fake-guide-video")
        sa._safe_tela_io_dir = lambda: io_dir

        def _probe(path):
            return dict(guide_meta_short if Path(path).name == guides[2].name else guide_meta)

        sa.probe_media_file = _probe
        arglog = tmp / "fake-tela-args.log"
        cmd = [
            str(fake), "render",
            "--models", str(models),
            "--checkpoint", "ckpt.safetensors",
            "--text-encoder", "te.safetensors",
            "--quant", "text=w4a8",
            "--prompt", "hook test",
            "--seed", "1",
            "--ref", str(guides[0]),
            "-o", str(tmp / "out.bin"),
            "--frames", "5",
        ]
        cmd_next = list(cmd)
        cmd_next[cmd_next.index("--prompt") + 1] = "hook test round 2"
        cmd_next[cmd_next.index("--seed") + 1] = "2"
        cmd_next[cmd_next.index("--ref") + 1] = str(guides[1])
        cmd_next[cmd_next.index("-o") + 1] = str(tmp / "out2.bin")
        cmd_family = list(cmd)
        cmd_family[cmd_family.index("--prompt") + 1] = "hook test round 3, smaller payload"
        cmd_family[cmd_family.index("--seed") + 1] = "3"
        cmd_family[cmd_family.index("--ref") + 1] = str(guides[2])
        cmd_family[cmd_family.index("-o") + 1] = str(tmp / "out3.bin")
        tm = sa.TaskManager()
        rc1 = tm.run_cmd(list(cmd), env={"FAKE_TELA_LOG": str(arglog), "FAKE_TELA_MB": "96"})
        time.sleep(0.2)
        decision1 = dict(rw._LAST_DECISION)
        # The Studio render path normally enables the official CLI HUD parser.
        # Exercise that flag on the RAM-rewritten invocation as well.  This
        # second run is the same config but gets a brand-new guide temp name.
        rc2 = tm.run_cmd(list(cmd_next), env={"FAKE_TELA_LOG": str(arglog), "FAKE_TELA_MB": "96"},
                         capture_tela_hud=True)
        decision2 = dict(rw._LAST_DECISION)
        status_after2 = rw._ui_status()
        # Third run: same model family / pipeline, but a different guide media
        # shape (100f instead of 124f).  It has no exact signature baseline yet;
        # the family envelope must reuse the first run's measured peak.
        rc3 = tm.run_cmd(list(cmd_family), env={"FAKE_TELA_LOG": str(arglog), "FAKE_TELA_MB": "96"},
                         capture_tela_hud=True)
        decision3 = dict(rw._LAST_DECISION)
        lines = arglog.read_text(encoding="utf-8").splitlines() if arglog.exists() else []
        state = rw._state_load()
        status_final = rw._ui_status()
        checks = [
            ("all fake renders return 0", rc1 == 0 and rc2 == 0 and rc3 == 0),
            ("first render runs from disk", len(lines) >= 2 and "tela_ram_weights" not in lines[0]),
            ("second render uses RAM staging paths", len(lines) >= 2 and "tela_ram_weights" in lines[1]),
            ("first run reports calibration_recorded",
             decision1.get("mode") == "baseline"
             and decision1.get("state") == "calibration_recorded"
             and decision1.get("recorded") is True,
             f"after1 mode={decision1.get('mode')} state={decision1.get('state')}"),
            ("second run reports ram_ok",
             decision2.get("mode") == "both"
             and decision2.get("state") == "ram_ok"
             and decision2.get("ok") is True
              and decision2.get("exit_code") == 0,
              f"after2 mode={decision2.get('mode')} state={decision2.get('state')}"),
            ("status reports one reusable baseline and no legacy",
             int(status_after2.get("history_current") or 0) == 1
             and int(status_after2.get("history_legacy") or 0) == 0,
             f"current={status_after2.get('history_current')} legacy={status_after2.get('history_legacy')}"),
            ("third render reuses same-family baseline without new calibration",
             len(lines) >= 3 and "tela_ram_weights" in lines[2]
             and decision3.get("mode") == "both"
             and decision3.get("state") == "ram_ok"
             and decision3.get("match") == "family",
             f"after3 mode={decision3.get('mode')} state={decision3.get('state')} match={decision3.get('match')}"),
            ("family reuse records the third exact baseline",
             int(status_final.get("history_current") or 0) == 2
             and int(status_final.get("history_families") or 0) == 1
             and int(status_final.get("history_exact_only") or 0) == 0,
             f"current={status_final.get('history_current')} families={status_final.get('history_families')}"),
            ("working set state persisted", bool(state) and len(state.get("files") or []) == 2),
            ("history recorded measured peak", any(int(e.get("private_ws_peak") or 0) > 0
                                                   for e in rw._load_history().values())),
        ]
        failed = 0
        for item in checks:
            name, ok = item[0], item[1]
            detail = item[2] if len(item) > 2 else ""
            print(("PASS" if ok else "FAIL"), name, ("" if ok else detail))
            failed += (not ok)
        print("first argv:", lines[0] if lines else "(none)")
        print("second argv:", lines[1] if len(lines) > 1 else "(none)")
        print("third argv:", lines[2] if len(lines) > 2 else "(none)")
        try:
            rw._release_state(rw._state_load(), cfg)
        except Exception:
            pass
        return 0 if failed == 0 else 1
    except Exception as exc:
        print("FAIL", exc)
        return 1
    finally:
        for k, v in old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
