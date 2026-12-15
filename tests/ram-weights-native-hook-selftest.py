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
        arglog = tmp / "fake-tela-args.log"
        cmd = [
            str(fake), "render",
            "--models", str(models),
            "--checkpoint", "ckpt.safetensors",
            "--text-encoder", "te.safetensors",
            "--quant", "text=w4a8",
            "--prompt", "hook test",
            "--seed", "1",
            "-o", str(tmp / "out.bin"),
            "--frames", "5",
        ]
        tm = sa.TaskManager()
        rc1 = tm.run_cmd(list(cmd), env={"FAKE_TELA_LOG": str(arglog), "FAKE_TELA_MB": "96"})
        time.sleep(0.2)
        # The Studio render path normally enables the official CLI HUD parser.
        # Exercise that flag on the RAM-rewritten invocation as well.
        rc2 = tm.run_cmd(list(cmd), env={"FAKE_TELA_LOG": str(arglog), "FAKE_TELA_MB": "96"},
                         capture_tela_hud=True)
        lines = arglog.read_text(encoding="utf-8").splitlines() if arglog.exists() else []
        state = rw._state_load()
        checks = [
            ("both fake renders return 0", rc1 == 0 and rc2 == 0),
            ("first render runs from disk", len(lines) >= 2 and "tela_ram_weights" not in lines[0]),
            ("second render uses RAM staging paths", len(lines) >= 2 and "tela_ram_weights" in lines[1]),
            ("working set state persisted", bool(state) and len(state.get("files") or []) == 2),
            ("history recorded measured peak", any(int(e.get("private_ws_peak") or 0) > 0
                                                   for e in rw._load_history().values())),
        ]
        failed = 0
        for name, ok in checks:
            print(("PASS" if ok else "FAIL"), name)
            failed += (not ok)
        print("first argv:", lines[0] if lines else "(none)")
        print("second argv:", lines[1] if len(lines) > 1 else "(none)")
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
