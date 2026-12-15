"""Loopback protocol / auth smoke test for scripts/ramdisk_helper.ps1.

This does not call mount or unmount and therefore never creates or destroys a
real RAM disk.  It requires Windows PowerShell and a free loopback port.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from studio import ram_weights as rw  # noqa: E402


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def main() -> int:
    if os.name != "nt":
        print("SKIP (Windows only)")
        return 0
    import tempfile

    tmp = Path(tempfile.mkdtemp(prefix="tela-ram-helper-selftest-"))
    proc = None
    pass_count = fail_count = 0
    old_info = rw._HELPER_INFO
    try:
        port = free_port()
        token = "selftest-token-0123456789abcdef"
        cfg = tmp / "helper.json"
        cfg.write_text(json.dumps({
            "host": "127.0.0.1",
            "port": port,
            "token": token,
            "osfmount": "",
            "max_bytes": 8 * 1024**3,
            "user_sid": "",
            "label": "TelaRamWeights",
            "log": str(tmp / "helper.log"),
        }), encoding="utf-8")
        helper = ROOT / "scripts" / "ramdisk_helper.ps1"
        proc = subprocess.Popen(
            ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive",
             "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
             "-File", str(helper), "-Config", str(cfg)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        deadline = time.time() + 12
        listening = False
        while time.time() < deadline:
            try:
                s = socket.create_connection(("127.0.0.1", port), timeout=0.3)
                s.close()
                listening = True
                break
            except OSError:
                time.sleep(0.2)
        if not listening:
            print("FAIL helper did not start listening")
            return 1
        rw._HELPER_INFO = cfg
        res = rw._helper_call("status")
        ok = bool(res.get("ok")) and "mounted" in res
        print(("PASS" if ok else "FAIL"), "authenticated status", res)
        pass_count += int(ok)
        fail_count += int(not ok)
        # An unauthenticated request must be rejected.  The helper still replies
        # with an error instead of dropping the connection.
        raw = socket.create_connection(("127.0.0.1", port), timeout=3)
        raw.settimeout(3)
        raw.sendall((json.dumps({"token": "wrong", "op": "status"}) + "\n").encode("utf-8"))
        buf = bytearray()
        while b"\n" not in buf:
            chunk = raw.recv(4096)
            if not chunk:
                break
            buf.extend(chunk)
        raw.close()
        resp = json.loads(bytes(buf).split(b"\n", 1)[0].decode("utf-8"))
        rejected = (not resp.get("ok")) and resp.get("error") == "unauthorized"
        print(("PASS" if rejected else "FAIL"), "unauthenticated request rejected", resp)
        pass_count += int(rejected)
        fail_count += int(not rejected)
    except Exception as exc:
        print("FAIL", exc)
        fail_count += 1
    finally:
        rw._HELPER_INFO = old_info
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        try:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)
        except Exception:
            pass
    print(f"\n{pass_count} PASS, {fail_count} FAIL")
    return 0 if fail_count == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
