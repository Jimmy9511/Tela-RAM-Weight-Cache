"""Native CLI RAM weight cache for Tela Studio.

This module is intentionally independent of tela serve.  It stages the selected
DiT / text encoder files on a RAM-backed NTFS volume and rewrites only the
corresponding command-line arguments of the official ``tela render`` command.
The native CLI keeps its own HUD and preview output and no patched tela runtime
is required.

Safety model:

* Every plan needs a measured native-render host peak.  The first render of a
  configuration always runs from disk and is sampled; later renders may use RAM
  only when the measured peak, the RAM volume and the safety reserve fit.
* A private working set plus commit headroom is used as the hard requirement.
  Shareable mapped file pages are counted separately and never treated as
  non-reclaimable memory.
* Any failure or unusable plan falls back to the original disk command.

The module is loaded by app.py before warm_engine.install() so that the native
path can be given priority without modifying tela or its serve protocol.
"""

from __future__ import annotations

import atexit
import ctypes
import hashlib
import json
import math
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any, Callable

try:
    import winreg
except ImportError:  # pragma: no cover - Windows only
    winreg = None  # type: ignore

ROOT = Path(__file__).resolve().parent.parent
_RUNTIME_DIR = Path(os.environ.get("TELA_RAM_WEIGHTS_STATE_DIR") or (ROOT / "logs"))
STATE_FILE = Path(os.environ.get("TELA_RAM_WEIGHTS_STATE_FILE") or (_RUNTIME_DIR / "ram-weights-state.json"))
HISTORY_FILE = Path(os.environ.get("TELA_RAM_WEIGHTS_HISTORY_FILE") or (_RUNTIME_DIR / "ram-weights-history.json"))
LOG_FILE = Path(os.environ.get("TELA_RAM_WEIGHTS_LOG") or (_RUNTIME_DIR / "ram-weights.log"))

_MIB = 1024 * 1024
_GIB = 1024 * _MIB
_MIN_RESERVE = 4 * _GIB
_MAX_STAGE_OVERHEAD = 1024 * _MIB
_STAGE_SUBDIR = "tela_ram_weights"
_HELPER_INFO = Path(os.environ.get("TELA_RAM_HELPER_CONFIG", r"C:\ProgramData\TelaRamDisk\helper.json"))

_DEFAULT_CFG: dict[str, Any] = {
    "ram_weights_enabled": False,
    "ram_weights_plan": "auto",
    "ram_weights_reserve_gb": 0.0,
    "ram_weights_mount_root": "",
}

_APP: Any = None
_OFFICIAL_RUN_CMD: Any = None
_NATIVE_RUN_CMD_INSTALLED = False
_LAST_ERROR = ""
_STATE_CACHE: dict[str, Any] | None = None
_HISTORY_CACHE: dict[str, Any] | None = None
_IO_LOCK = threading.RLock()
_MANAGER_LOCK = threading.RLock()
_WARNED_WARM_STOP = False


def _log(msg: str) -> None:
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as lf:
            lf.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except OSError:
        pass


def _app() -> Any:
    return _APP


def _cfg() -> dict[str, Any]:
    try:
        loaded = _app().load_config()
    except Exception:
        loaded = {}
    out = dict(_DEFAULT_CFG)
    if isinstance(loaded, dict):
        for key in _DEFAULT_CFG:
            if key in loaded:
                out[key] = loaded[key]
    return out


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _cfg_plan_name(cfg: dict[str, Any]) -> str:
    raw = str(cfg.get("ram_weights_plan") or "auto").strip().lower()
    return raw if raw in ("auto", "te", "dit", "both") else "auto"


def _cfg_reserve(cfg: dict[str, Any], host: "HostMemory") -> tuple[int, str]:
    raw = cfg.get("ram_weights_reserve_gb")
    try:
        requested = float(raw or 0.0)
    except (TypeError, ValueError):
        requested = 0.0
    auto = max(_MIN_RESERVE, host.total_bytes // 8)
    if requested <= 0:
        return auto, "auto"
    val = max(_MIN_RESERVE, int(requested * _GIB))
    return val, "custom"


def _atomic_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with _IO_LOCK:
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)


def _read_json(path: Path, default: Any) -> Any:
    try:
        if path.is_file():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return default


# ---------------------------------------------------------------------------
# Host memory probe
# ---------------------------------------------------------------------------


@dataclass
class HostMemory:
    total_bytes: int
    available_bytes: int
    commit_total_bytes: int
    commit_limit_bytes: int

    @property
    def commit_available_bytes(self) -> int:
        return max(0, self.commit_limit_bytes - self.commit_total_bytes)


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


class _PERFORMANCE_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_ulong),
        ("CommitTotal", ctypes.c_size_t),
        ("CommitLimit", ctypes.c_size_t),
        ("CommitPeak", ctypes.c_size_t),
        ("PhysicalTotal", ctypes.c_size_t),
        ("PhysicalAvailable", ctypes.c_size_t),
        ("SystemCache", ctypes.c_size_t),
        ("KernelTotal", ctypes.c_size_t),
        ("KernelPaged", ctypes.c_size_t),
        ("KernelNonpaged", ctypes.c_size_t),
        ("PageSize", ctypes.c_size_t),
        ("HandleCount", ctypes.c_ulong),
        ("ProcessCount", ctypes.c_ulong),
        ("ThreadCount", ctypes.c_ulong),
    ]


def probe_host_memory() -> HostMemory:
    """Return physical and commit figures from Win32 (falls back to zeros)."""
    if os.name != "nt":
        total = 0
        available = 0
        try:
            page = os.sysconf("SC_PAGE_SIZE")
            total = int(os.sysconf("SC_PHYS_PAGES") * page)
            available = int(os.sysconf("SC_AVPHYS_PAGES") * page)
        except Exception:
            pass
        return HostMemory(total, available, 0, 0)
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        st = _MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(st)
        if not k32.GlobalMemoryStatusEx(ctypes.byref(st)):
            raise OSError(ctypes.get_last_error(), "GlobalMemoryStatusEx")
        total = int(st.ullTotalPhys)
        available = int(st.ullAvailPhys)
        commit_total = 0
        commit_limit = 0
        try:
            psapi = ctypes.WinDLL("psapi", use_last_error=True)
            pi = _PERFORMANCE_INFORMATION()
            pi.cb = ctypes.sizeof(pi)
            if psapi.GetPerformanceInfo(ctypes.byref(pi), ctypes.sizeof(pi)):
                ps = int(pi.PageSize or 4096)
                commit_total = int(pi.CommitTotal) * ps
                commit_limit = int(pi.CommitLimit) * ps
        except Exception:
            pass
        if commit_limit <= 0:
            commit_limit = int(st.ullTotalPageFile)
            commit_total = max(0, commit_limit - int(st.ullAvailPageFile))
        return HostMemory(total, available, commit_total, commit_limit)
    except Exception:
        return HostMemory(0, 0, 0, 0)


# ---------------------------------------------------------------------------
# Windows process sampling (native tela render peak)
# ---------------------------------------------------------------------------


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.c_ulong),
        ("cntUsage", ctypes.c_ulong),
        ("th32ProcessID", ctypes.c_ulong),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", ctypes.c_ulong),
        ("cntThreads", ctypes.c_ulong),
        ("th32ParentProcessID", ctypes.c_ulong),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", ctypes.c_ulong),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


class _PROCESS_MEMORY_COUNTERS_EX2(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_ulong),
        ("PageFaultCount", ctypes.c_ulong),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivateUsage", ctypes.c_size_t),
        ("PrivateWorkingSetSize", ctypes.c_size_t),
        ("SharedCommitUsage", ctypes.c_size_t),
    ]


def _process_pids(exe_name: str = "tela.exe") -> set[int]:
    if os.name != "nt":
        return set()
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        snap = k32.CreateToolhelp32Snapshot(0x00000002, 0)
        if snap == ctypes.c_void_p(-1).value:
            return set()
        out: set[int] = set()
        try:
            pe = _PROCESSENTRY32W()
            pe.dwSize = ctypes.sizeof(pe)
            if k32.Process32FirstW(snap, ctypes.byref(pe)):
                while True:
                    if str(pe.szExeFile).lower() == exe_name.lower():
                        out.add(int(pe.th32ProcessID))
                    pe.dwSize = ctypes.sizeof(pe)
                    if not k32.Process32NextW(snap, ctypes.byref(pe)):
                        break
        finally:
            if snap:
                k32.CloseHandle(snap)
        return out
    except Exception:
        return set()


def _open_process(pid: int) -> int | None:
    if os.name != "nt":
        return None
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = ctypes.c_void_p
        h = k32.OpenProcess(0x0400 | 0x0010, False, int(pid))
        return int(h) if h else None
    except Exception:
        return None


def _process_memory(handle: int) -> dict[str, int] | None:
    if os.name != "nt" or not handle:
        return None
    try:
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        pmc = _PROCESS_MEMORY_COUNTERS_EX2()
        pmc.cb = ctypes.sizeof(pmc)
        if not psapi.GetProcessMemoryInfo(ctypes.c_void_p(handle), ctypes.byref(pmc), ctypes.sizeof(pmc)):
            return None
        ws = int(pmc.WorkingSetSize)
        private_ws = int(getattr(pmc, "PrivateWorkingSetSize", 0) or 0)
        if private_ws <= 0:
            # On older systems fall back to the full working set; it is a
            # conservative (larger) physical estimate.
            private_ws = ws
        return {
            "ws": ws,
            "private_ws": private_ws,
            "shared_ws": max(0, ws - private_ws),
            "commit": int(pmc.PagefileUsage),
            "peak_ws": int(pmc.PeakWorkingSetSize),
            "peak_commit": int(pmc.PeakPagefileUsage),
        }
    except Exception:
        return None


class ProcessPeakMonitor:
    """Samples tela.exe processes that start while one native command runs."""

    def __init__(self, exe_name: str = "tela.exe", interval: float = 0.05) -> None:
        self.exe_name = exe_name
        self.interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._baseline: set[int] = set()
        self._handles: dict[int, int] = {}
        self._lock = threading.Lock()
        self.private_ws_peak = 0
        self.ws_peak = 0
        self.shared_ws_peak = 0
        self.commit_peak = 0
        self.samples = 0

    def start(self) -> None:
        self._baseline = _process_pids(self.exe_name)
        self._thread = threading.Thread(target=self._run, name="tela-ram-weights-monitor", daemon=True)
        self._thread.start()

    def _sample(self) -> None:
        if os.name != "nt":
            return
        pids = _process_pids(self.exe_name) - self._baseline
        for pid in pids:
            h = self._handles.get(pid)
            if not h:
                h = _open_process(pid)
                if h:
                    self._handles[pid] = h
            if not h:
                continue
            mem = _process_memory(h)
            if mem is None:
                try:
                    if os.name == "nt":
                        ctypes.WinDLL("kernel32").CloseHandle(ctypes.c_void_p(h))
                except Exception:
                    pass
                self._handles.pop(pid, None)
                continue
            with self._lock:
                self.samples += 1
                self.private_ws_peak = max(self.private_ws_peak, mem["private_ws"])
                self.ws_peak = max(self.ws_peak, mem["ws"])
                self.shared_ws_peak = max(self.shared_ws_peak, mem["shared_ws"])
                self.commit_peak = max(self.commit_peak, mem["commit"])

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self._sample()
            except Exception:
                pass
            self._stop.wait(self.interval)
        # Keep handles open; stop() closes them after one final sample in the
        # calling thread.  This avoids racing a process that exits mid-read.

    def stop(self) -> dict[str, int]:
        self._stop.set()
        self._sample()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        for h in self._handles.values():
            try:
                if os.name == "nt":
                    ctypes.WinDLL("kernel32").CloseHandle(ctypes.c_void_p(h))
            except Exception:
                pass
        self._handles.clear()
        with self._lock:
            return {
                "private_ws_peak": int(self.private_ws_peak),
                "ws_peak": int(self.ws_peak),
                "shared_ws_peak": int(self.shared_ws_peak),
                "commit_peak": int(self.commit_peak),
                "samples": int(self.samples),
            }


# ---------------------------------------------------------------------------
# Command parsing / rewriting
# ---------------------------------------------------------------------------


_ROLE_FLAGS = {
    "checkpoint": "--checkpoint",
    "text_encoder": "--text-encoder",
}
_ROLE_FOLDERS = {
    "checkpoint": ("diffusion_models",),
    "text_encoder": ("text_encoders", "text_encoder"),
}


def _is_tela_render(cmd: list[str]) -> bool:
    if len(cmd) < 2:
        return False
    exe = Path(str(cmd[0])).name.lower()
    return exe in ("tela.exe", "tela") and str(cmd[1]).lower() == "render"


def _flag_value(cmd: list[str], flag: str) -> str:
    val = ""
    i = 0
    while i < len(cmd):
        tok = str(cmd[i])
        if tok == flag and i + 1 < len(cmd):
            val = str(cmd[i + 1])
            i += 2
            continue
        if tok.startswith(flag + "="):
            val = tok[len(flag) + 1 :]
        i += 1
    return val


def _model_roots(app: Any, cfg: dict[str, Any], cmd: list[str], env: dict[str, str] | None, cwd: Path | None) -> list[Path]:
    explicit = _flag_value(cmd, "--models")
    if explicit:
        p = Path(explicit)
        if not p.is_absolute() and cwd:
            p = Path(cwd) / p
        return [p]
    merged = dict(os.environ)
    if env:
        for k, v in env.items():
            if v:
                merged[k] = v
            else:
                merged.pop(k, None)
    roots: list[Path] = []
    for raw in (
        merged.get("TELA_MODELS"),
        str(cfg.get("models_dir") or ""),
    ):
        if raw:
            p = Path(raw)
            if p not in roots:
                roots.append(p)
    extra = cfg.get("extra_models_dirs") or []
    if isinstance(extra, list):
        for raw in extra:
            if raw:
                p = Path(str(raw))
                if p not in roots:
                    roots.append(p)
    comfy = merged.get("COMFYUI_MODELS")
    if comfy and str(comfy).lower() not in ("off", "none"):
        p = Path(comfy)
        if p not in roots:
            roots.append(p)
    elif bool(cfg.get("comfyui_fallback", True)):
        home = Path.home()
        for cand in (home / "ComfyUI" / "models", home / "Documents" / "ComfyUI" / "models"):
            if cand.is_dir() and cand not in roots:
                roots.append(cand)
    return roots


def _resolve_model_file(spec: str, role: str, roots: list[Path], cwd: Path | None) -> Path | None:
    spec = str(spec or "").strip().strip('"')
    if not spec or spec.lower() in ("auto", "none", "off"):
        return None
    try:
        if os.path.isabs(spec) or ("/" in spec) or ("\\" in spec):
            p = Path(spec)
            if not p.is_absolute():
                p = Path(cwd or Path.cwd()) / p
            return p.resolve() if p.is_file() else None
        for root in roots:
            for folder in _ROLE_FOLDERS.get(role, ()):
                p = root / folder / spec
                if p.is_file():
                    return p.resolve()
    except OSError:
        return None
    return None


def _text_quant_from_cmd(cmd: list[str], cfg: dict[str, Any]) -> str:
    values: list[str] = []
    for i, tok in enumerate(cmd):
        if str(tok) == "--quant" and i + 1 < len(cmd):
            values.append(str(cmd[i + 1]))
        elif str(tok).startswith("--quant="):
            values.append(str(tok).split("=", 1)[1])
    for value in values:
        for part in value.split(","):
            if part.startswith("text="):
                return part[5:].strip().lower()
    raw = str(cfg.get("text_quant") or "auto").strip().lower()
    return raw


def _cache_dir(cfg: dict[str, Any], env: dict[str, str] | None) -> Path:
    merged = dict(os.environ)
    if env:
        merged.update({k: v for k, v in env.items() if v})
    raw = merged.get("TELA_CACHE") or ""
    if raw:
        return Path(raw)
    return ROOT / "cache"


def _text_encoder_reads_source(cfg: dict[str, Any], cmd: list[str], env: dict[str, str] | None, te_path: Path) -> tuple[bool, str]:
    """Best-effort read-set check for generated text quant caches.

    w4a8 / int8 read the checkpoint directly.  int4 and nvfp4 can use a generated
    cache under TELA_CACHE; when that cache exists we must not advertise the
    source file as a RAM-disk saving.
    """
    q = _text_quant_from_cmd(cmd, cfg)
    if q not in ("int4", "nvfp4", "nvfp4a8"):
        return True, ""
    try:
        cache = _cache_dir(cfg, env)
        stem = te_path.stem
        size = te_path.stat().st_size
        if q == "int4":
            pats = [f"{stem}_w4g32_v5_{size}*.bin"]
            folder = cache / "text-w4a16"
        else:
            pats = [f"{stem}_nvfp4_v1_{size}_*.bin"]
            folder = cache / "text-nvfp4-comfy"
        if folder.is_dir():
            for pat in pats:
                for _ in folder.glob(pat):
                    return False, f"{q} 存在生成缓存 {folder.name}，搬源文件无收益"
    except OSError:
        pass
    return True, ""


def _source_identity(path: Path) -> dict[str, Any]:
    st = path.stat()
    return {
        "path": str(path),
        "name": path.name,
        "size": int(st.st_size),
        "mtime_ns": int(st.st_mtime_ns),
    }


def collect_model_refs(cmd: list[str], cfg: dict[str, Any], env: dict[str, str] | None, cwd: Path | None) -> tuple[list[dict[str, Any]], list[Path]]:
    """Resolve the effective checkpoint/TE arguments of a render command."""
    app = _app()
    roots = _model_roots(app, cfg, cmd, env, cwd)
    out: list[dict[str, Any]] = []
    for role, flag in _ROLE_FLAGS.items():
        spec = _flag_value(cmd, flag)
        if not spec:
            continue
        path = _resolve_model_file(spec, role, roots, cwd)
        if path is None:
            continue
        ident = _source_identity(path)
        ident.update({"role": role, "spec": spec})
        out.append(ident)
    return out, roots


def _rewrite_render_command(cmd: list[str], mapping: dict[str, str]) -> list[str]:
    """Replace only explicit checkpoint/text-encoder values with RAM paths."""
    if not mapping:
        return list(cmd)
    out: list[str] = []
    i = 0
    while i < len(cmd):
        tok = str(cmd[i])
        handled = False
        for role, flag in _ROLE_FLAGS.items():
            ram = mapping.get(role)
            if not ram:
                continue
            if tok == flag and i + 1 < len(cmd):
                out.extend([tok, ram])
                i += 2
                handled = True
                break
            if tok.startswith(flag + "="):
                out.append(f"{flag}={ram}")
                i += 1
                handled = True
                break
        if not handled:
            out.append(tok)
            i += 1
    return out


def _normalized_command(cmd: list[str]) -> list[str]:
    """Drop prompt/seed/output arguments that must not create new baselines."""
    drop_with_value = {
        "--prompt",
        "--prompt-neg",
        "--seed",
        "--out",
        "-o",
        "--output",
        "--prompt-file",
    }
    out: list[str] = []
    i = 0
    while i < len(cmd):
        tok = str(cmd[i])
        key = tok.split("=", 1)[0] if tok.startswith("--") else tok
        if "." in key and key.startswith("--"):
            key = key.split(".", 1)[0]
        if key in drop_with_value:
            if "=" in tok:
                i += 1
            else:
                i += 2
            continue
        out.append(tok)
        i += 1
    return out


def command_signature(
    cmd: list[str],
    refs: list[dict[str, Any]],
    cfg: dict[str, Any],
    app: Any,
) -> str:
    exe = ""
    try:
        exe_path = Path(str(cmd[0]))
        st = exe_path.stat()
        exe = f"{exe_path.resolve()}|{st.st_size}|{st.st_mtime_ns}"
    except OSError:
        exe = str(cmd[0]) if cmd else ""
    payload = {
        "v": 1,
        "exe": exe,
        "models": [
            {
                "role": r["role"],
                "path": r["path"],
                "size": r["size"],
                "mtime_ns": r["mtime_ns"],
            }
            for r in sorted(refs, key=lambda x: x["role"])
        ],
        "argv": _normalized_command(cmd),
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


# ---------------------------------------------------------------------------
# History and planner
# ---------------------------------------------------------------------------


def _load_history() -> dict[str, Any]:
    global _HISTORY_CACHE
    with _IO_LOCK:
        if _HISTORY_CACHE is None:
            data = _read_json(HISTORY_FILE, {})
            _HISTORY_CACHE = data if isinstance(data, dict) else {}
        return _HISTORY_CACHE


def _save_history() -> None:
    if _HISTORY_CACHE is not None:
        _atomic_json(HISTORY_FILE, _HISTORY_CACHE)


def record_measurement(signature: str, peak: dict[str, int], models: list[dict[str, Any]], note: str = "") -> None:
    if not signature or not peak or int(peak.get("samples") or 0) <= 0:
        return
    hist = _load_history()
    old = hist.get(signature) if isinstance(hist.get(signature), dict) else {}
    entry = {
        "signature": signature,
        "private_ws_peak": max(int(old.get("private_ws_peak") or 0), int(peak.get("private_ws_peak") or 0)),
        "ws_peak": max(int(old.get("ws_peak") or 0), int(peak.get("ws_peak") or 0)),
        "shared_ws_peak": max(int(old.get("shared_ws_peak") or 0), int(peak.get("shared_ws_peak") or 0)),
        "commit_peak": max(int(old.get("commit_peak") or 0), int(peak.get("commit_peak") or 0)),
        "samples": int(peak.get("samples") or 0) + int(old.get("samples") or 0),
        "observations": int(old.get("observations") or 0) + 1,
        "updated_at": time.time(),
        "models": [
            {"role": r.get("role"), "name": r.get("name"), "path": r.get("path")}
            for r in models
        ],
        "note": note,
    }
    hist[signature] = entry
    _save_history()


def _stage_overhead(total_bytes: int) -> int:
    return min(_MAX_STAGE_OVERHEAD, max(256 * _MIB, int(math.ceil(total_bytes * 0.02))))


def _volume_bytes(files: list[dict[str, Any]]) -> int:
    total = sum(int(f.get("size") or 0) for f in files)
    return total + _stage_overhead(total)


@dataclass
class Plan:
    mode: str
    files: list[dict[str, Any]]
    volume_bytes: int
    measured_peak: int
    commit_peak: int
    reserve_bytes: int
    reason: str
    available_before: int
    available_after: int
    provider_kind: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "files": [{k: f.get(k) for k in ("role", "name", "spec", "size", "path")} for f in self.files],
            "volume_bytes": self.volume_bytes,
            "measured_peak": self.measured_peak,
            "commit_peak": self.commit_peak,
            "reserve_bytes": self.reserve_bytes,
            "reason": self.reason,
            "available_before": self.available_before,
            "available_after": self.available_after,
            "provider_kind": self.provider_kind,
        }


def _role_read_ok(role: str, ref: dict[str, Any], cfg: dict[str, Any], cmd: list[str], env: dict[str, str] | None) -> tuple[bool, str]:
    if role == "text_encoder":
        return _text_encoder_reads_source(cfg, cmd, env, Path(ref["path"]))
    return True, ""


def choose_plan(
    cfg: dict[str, Any],
    cmd: list[str],
    refs: list[dict[str, Any]],
    env: dict[str, str] | None,
    *,
    history_entry: dict[str, Any] | None,
    host: HostMemory,
    current_state: dict[str, Any] | None,
    provider_kind: str,
    provider_free_bytes: int | None = None,
) -> tuple[Plan | None, dict[str, Any]]:
    """Choose the largest measured, healthy subset for the current command."""
    diag: dict[str, Any] = {
        "mode": "none",
        "history": bool(history_entry),
        "reason": "",
        "candidates": [],
    }
    if not history_entry:
        diag["reason"] = "该命令配置还没有原生进程内存基线，本次先用磁盘轨并记录"
        return None, diag
    peak = int(history_entry.get("private_ws_peak") or 0)
    commit_peak = int(history_entry.get("commit_peak") or 0)
    if peak <= 0:
        diag["reason"] = "基线没有有效的私有工作集峰值"
        return None, diag
    host_available = int(host.available_bytes)
    release_bytes = 0
    current_kind = str((current_state or {}).get("provider_kind") or "")
    current_vol = int((current_state or {}).get("volume_bytes") or 0)
    if current_kind == "managed" and provider_kind == "managed" and current_vol > 0:
        release_bytes = current_vol
    reserve, reserve_source = _cfg_reserve(cfg, host)
    available_for_plan = host_available + release_bytes
    commit_free = host.commit_available_bytes
    header = {
        "peak": peak,
        "commit_peak": commit_peak,
        "reserve": reserve,
        "reserve_source": reserve_source,
        "available": host_available,
        "releasable": release_bytes,
        "provider": provider_kind,
    }

    by_role: dict[str, dict[str, Any]] = {}
    for ref in refs:
        role = str(ref.get("role") or "")
        if role in by_role:
            continue
        ok, why = _role_read_ok(role, ref, cfg, cmd, env)
        ref2 = dict(ref)
        ref2["stageable"] = ok
        if not ok:
            ref2["skip_reason"] = why
        by_role[role] = ref2

    preference = _cfg_plan_name(cfg)
    order: list[tuple[str, ...]]
    if preference == "both":
        order = [("checkpoint", "text_encoder")]
    elif preference == "te":
        order = [("text_encoder",)]
    elif preference == "dit":
        order = [("checkpoint",)]
    else:
        order = [("checkpoint", "text_encoder"), ("text_encoder",), ("checkpoint",)]

    def _candidate_roles(roles: tuple[str, ...]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for role in roles:
            ref = by_role.get(role)
            if not ref or not ref.get("stageable"):
                return []
            out.append(ref)
        return out

    for roles in order:
        files = _candidate_roles(roles)
        if not files:
            continue
        mode = "both" if len(files) == 2 else ("dit" if roles == ("checkpoint",) else "te")
        vol = _volume_bytes(files)
        cand = {
            "mode": mode,
            "volume_bytes": vol,
            "files": [f.get("name") for f in files],
        }
        if host_available < 0:
            cand["why"] = "主机内存探测失败"
            diag["candidates"].append(cand)
            continue
        if provider_kind == "existing":
            phys_need = peak + reserve
            if host_available < phys_need:
                cand["why"] = f"可用 {host_available/_GIB:.1f} GiB < 峰值 {peak/_GIB:.1f} + 保留 {reserve/_GIB:.1f}"
                diag["candidates"].append(cand)
                continue
            if provider_free_bytes is not None:
                free_eff = int(provider_free_bytes)
                if current_state and current_state.get("provider_kind") == "existing":
                    free_eff += sum(int(f.get("size") or 0) for f in (current_state.get("files") or []))
                if free_eff < vol:
                    cand["why"] = f"现有 RAM 盘可用空间不足：{free_eff/_GIB:.1f} < {vol/_GIB:.1f} GiB"
                    diag["candidates"].append(cand)
                    continue
        else:
            phys_need = vol + peak + reserve
            if available_for_plan < phys_need:
                cand["why"] = (
                    f"可用 {available_for_plan/_GIB:.1f} GiB（释放 {release_bytes/_GIB:.1f}）"
                    f" < RAM 卷 {vol/_GIB:.1f} + 峰值 {peak/_GIB:.1f} + 保留 {reserve/_GIB:.1f}"
                )
                diag["candidates"].append(cand)
                continue
        if commit_free > 0 and commit_peak > 0 and commit_free < commit_peak + max(2 * _GIB, reserve // 2):
            cand["why"] = "Commit 余量不足"
            diag["candidates"].append(cand)
            continue
        plan = Plan(
            mode=mode,
            files=files,
            volume_bytes=vol,
            measured_peak=peak,
            commit_peak=commit_peak,
            reserve_bytes=reserve,
            reason="ok",
            available_before=host_available,
            available_after=available_for_plan - vol if provider_kind == "managed" else host_available,
            provider_kind=provider_kind,
        )
        diag["mode"] = mode
        diag["reason"] = "healthy"
        diag["candidates"].append(cand)
        return plan, diag
    diag["reason"] = (
        "没有健康的 RAM 方案（" + "；".join(
            f"{c.get('mode')}: {c.get('why', '不可用')}" for c in diag["candidates"]
        ) + "）" if diag["candidates"] else "缺少可搬入 RAM 盘的权重文件"
    )
    return None, diag


# ---------------------------------------------------------------------------
# File copy / verification
# ---------------------------------------------------------------------------


class StageCancelled(RuntimeError):
    pass


def _same_file_identity(path: Path, src_size: int, src_mtime_ns: int) -> bool:
    try:
        st = path.stat()
        return int(st.st_size) == int(src_size) and int(st.st_mtime_ns) == int(src_mtime_ns)
    except OSError:
        return False


def _sample_equal(src: Path, dst: Path) -> bool:
    """Cheap integrity check: compare size, mtime and both ends of the file."""
    try:
        sst, dstt = src.stat(), dst.stat()
        if int(sst.st_size) != int(dstt.st_size) or int(sst.st_mtime_ns) != int(dstt.st_mtime_ns):
            return False
        if sst.st_size <= 0:
            return True
        take = min(1024 * 1024, sst.st_size)
        with open(src, "rb") as sf, open(dst, "rb") as df:
            if sf.read(take) != df.read(take):
                return False
            sf.seek(max(0, sst.st_size - take))
            df.seek(max(0, dstt.st_size - take))
            return sf.read(take) == df.read(take)
    except OSError:
        return False


def _copy_file_unbuffered(src: Path, dst: Path, progress: Callable[[int, int], None] | None = None,
                          is_cancelled: Callable[[], bool] | None = None) -> None:
    """Copy a file preserving its last-write time.

    Windows uses CopyFileExW and first attempts FILE_FLAG_NO_BUFFERING so the
    source read does not evict the ordinary file cache.  If the RAM-disk
    filesystem rejects unbuffered I/O, the copy is retried buffered.
    """
    tmp = dst.with_name(dst.name + ".part")
    tmp.unlink(missing_ok=True)
    if os.name != "nt":
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)
        if progress:
            progress(1, 1)
        return

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    CALLBACK = ctypes.WINFUNCTYPE(
        ctypes.c_ulong,
        ctypes.c_longlong,
        ctypes.c_longlong,
        ctypes.c_longlong,
        ctypes.c_longlong,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
    )
    cancel_flag = ctypes.c_int(0)
    state = {"last": 0.0, "cancelled": False}

    def _callback(total_file: int, total_transferred: int, stream_size: int,
                  stream_transferred: int, stream_number: int, reason: int,
                  hsrc: int, hdst: int, data: int) -> int:
        if is_cancelled and is_cancelled():
            state["cancelled"] = True
            cancel_flag.value = 1
            return 1
        now = time.monotonic()
        if progress and (now - float(state["last"] or 0.0)) >= 0.5:
            state["last"] = now
            try:
                progress(int(total_transferred), int(total_file))
            except Exception:
                pass
        return 0

    callback = CALLBACK(_callback)
    copy_ex = k32.CopyFileExW
    copy_ex.restype = ctypes.c_int
    copy_ex.argtypes = [
        ctypes.c_wchar_p, ctypes.c_wchar_p, CALLBACK, ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_int), ctypes.c_uint,
    ]

    def _attempt(flags: int) -> bool:
        tmp.unlink(missing_ok=True)
        cancel_flag.value = 0
        ok = copy_ex(str(src), str(tmp), callback, None, ctypes.byref(cancel_flag), flags)
        return bool(ok)

    try:
        # COPY_FILE_FAIL_IF_EXISTS promotes a visible error over a race.
        ok = _attempt(0x00000001 | 0x00001000)
        if not ok:
            err = ctypes.get_last_error()
            _log(f"unbuffered copy failed ({err}) for {src.name}; retrying buffered")
            ok = _attempt(0x00000001)
        if state["cancelled"] or (is_cancelled and is_cancelled()):
            tmp.unlink(missing_ok=True)
            raise StageCancelled("任务已取消")
        if not ok:
            err = ctypes.get_last_error()
            tmp.unlink(missing_ok=True)
            raise OSError(f"CopyFileExW 失败（win32 {err}）: {src} -> {dst}")
        # CopyFileEx preserves timestamps; force the exact value to protect
        # tela's filename+size+mtime cache keys against rounding.
        st = src.stat()
        try:
            os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))
        except OSError:
            pass
        if not _same_file_identity(tmp, int(st.st_size), int(st.st_mtime_ns)):
            tmp.unlink(missing_ok=True)
            raise OSError(f"复制后时间戳/大小不一致: {src}")
        os.replace(tmp, dst)
        if progress:
            progress(int(st.st_size), int(st.st_size))
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


# ---------------------------------------------------------------------------
# Providers
# ---------------------------------------------------------------------------


class ProviderError(RuntimeError):
    pass


@dataclass
class ProviderStatus:
    available: bool
    kind: str
    root: str = ""
    mounted: bool = False
    volume_bytes: int = 0
    free_bytes: int | None = None
    label: str = ""
    preallocated: bool = False
    error: str = ""

    @property
    def subdir(self) -> str:
        if not self.root:
            return ""
        return str(Path(self.root) / _STAGE_SUBDIR)

    def as_dict(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "kind": self.kind,
            "root": self.root,
            "mounted": self.mounted,
            "volume_bytes": self.volume_bytes,
            "free_bytes": self.free_bytes,
            "label": self.label,
            "preallocated": self.preallocated,
            "error": self.error,
        }


def _helper_info() -> dict[str, Any]:
    if not _HELPER_INFO.is_file():
        raise ProviderError(f"管理员助手未安装（找不到 {_HELPER_INFO}）")
    try:
        data = json.loads(_HELPER_INFO.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not data.get("port"):
            raise ValueError("helper config malformed")
        return data
    except Exception as exc:
        raise ProviderError(f"管理员助手配置不可读：{exc}") from exc


def _used_drive_letters() -> list[str]:
    """Letters visible to this user session, including persistent network maps.

    The elevated helper cannot see the user's mapped network drives through
    GetLogicalDrives (UAC creates a separate network logon).  The client sends
    both the session-visible drives and HKCU\\Network so the helper never
    shadows a user's network drive with a RAM disk.
    """
    letters: set[str] = set()
    if os.name != "nt":
        return []
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        mask = int(k32.GetLogicalDrives())
        for i in range(26):
            if mask & (1 << i):
                letters.add(chr(ord("A") + i))
    except Exception:
        pass
    if winreg is not None:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Network") as key:
                i = 0
                while True:
                    try:
                        sub = winreg.EnumKey(key, i)
                    except OSError:
                        break
                    i += 1
                    sub = str(sub).strip().upper()
                    if sub and sub[0] >= "A" and sub[0] <= "Z":
                        letters.add(sub[0])
        except OSError:
            pass
    return sorted(letters)


def _helper_call(op: str, **kwargs: Any) -> dict[str, Any]:
    if os.name != "nt":
        raise ProviderError("RAM 盘助手仅支持 Windows")
    info = _helper_info()
    token_raw = info.get("token")
    if not token_raw:
        raise ProviderError("管理员助手缺少认证令牌")
    host = str(info.get("host") or "127.0.0.1")
    port = int(info.get("port") or 0)
    if not port:
        raise ProviderError("管理员助手端口无效")
    if op == "mount":
        kwargs.setdefault("avoid_letters", _used_drive_letters())
    req = {"token": str(token_raw), "op": op, **kwargs}
    sock = None
    try:
        sock = socket.create_connection((host, port), timeout=8)
        sock.settimeout(190 if op == "mount" else 20)
        sock.sendall((json.dumps(req, ensure_ascii=False) + "\n").encode("utf-8"))
        buf = bytearray()
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            buf.extend(chunk)
            if b"\n" in chunk:
                break
        line = bytes(buf).split(b"\n", 1)[0].decode("utf-8", errors="replace").strip()
        if not line:
            raise ProviderError("管理员助手没有响应")
        resp = json.loads(line)
        return resp if isinstance(resp, dict) else {"ok": False, "error": "管理员助手返回格式错误"}
    except ProviderError:
        raise
    except Exception as exc:
        raise ProviderError(f"连接管理员助手失败：{exc}") from exc
    finally:
        try:
            if sock is not None:
                sock.close()
        except Exception:
            pass


class Provider:
    kind = ""
    preallocated = False

    def status(self) -> ProviderStatus:  # pragma: no cover - abstract
        raise NotImplementedError

    def mount(self, size_bytes: int) -> ProviderStatus:  # pragma: no cover - abstract
        raise NotImplementedError

    def unmount(self) -> None:  # pragma: no cover - abstract
        raise NotImplementedError


class ExistingProvider(Provider):
    kind = "existing"
    preallocated = True

    def __init__(self, root: str) -> None:
        self.root = str(root or "").strip()

    def status(self) -> ProviderStatus:
        if not self.root:
            return ProviderStatus(False, self.kind, error="未配置已挂载 RAM 盘目录")
        p = Path(self.root)
        try:
            if not p.is_dir():
                return ProviderStatus(False, self.kind, root=str(p), error=f"RAM 盘目录不存在：{p}")
            usage = shutil.disk_usage(p)
            return ProviderStatus(
                True, self.kind, root=str(p), mounted=True,
                volume_bytes=int(usage.total), free_bytes=int(usage.free),
                preallocated=True,
            )
        except OSError as exc:
            return ProviderStatus(False, self.kind, root=str(p), error=f"无法读取 RAM 盘目录：{exc}")

    def mount(self, size_bytes: int) -> ProviderStatus:
        st = self.status()
        if not st.available:
            raise ProviderError(st.error or "RAM 盘不可用")
        if st.free_bytes is not None and int(st.free_bytes) < int(size_bytes):
            raise ProviderError(
                f"现有 RAM 盘空间不足：可用 {(st.free_bytes or 0) / _GIB:.1f} GiB，"
                f"需要 {size_bytes / _GIB:.1f} GiB"
            )
        return st

    def unmount(self) -> None:
        # The user owns this volume.  The manager only removes its own staged
        # directory; it never unmounts an externally managed RAM disk.
        return None


class ManagedProvider(Provider):
    kind = "managed"
    preallocated = False

    def status(self) -> ProviderStatus:
        try:
            resp = _helper_call("status")
        except ProviderError as exc:
            return ProviderStatus(False, self.kind, error=str(exc))
        if not resp.get("ok"):
            return ProviderStatus(False, self.kind, error=str(resp.get("error") or "管理员助手不可用"))
        root = str(resp.get("root") or "")
        mounted = bool(resp.get("mounted")) and bool(root) and Path(root).is_dir()
        return ProviderStatus(
            True, self.kind, root=root, mounted=mounted,
            volume_bytes=int(resp.get("size_bytes") or 0),
            free_bytes=int(resp["free_bytes"]) if resp.get("free_bytes") is not None else None,
            label=str(resp.get("label") or "TelaRamWeights"),
            error="",
        )

    def mount(self, size_bytes: int) -> ProviderStatus:
        try:
            resp = _helper_call("mount", size_bytes=int(size_bytes))
        except ProviderError as exc:
            raise ProviderError(str(exc)) from exc
        if not resp.get("ok"):
            raise ProviderError(str(resp.get("error") or "管理员助手挂载失败"))
        root = str(resp.get("root") or "")
        if not root or not Path(root).is_dir():
            raise ProviderError("管理员助手返回了无效的 RAM 盘目录")
        return ProviderStatus(
            True, self.kind, root=root, mounted=True,
            volume_bytes=int(resp.get("size_bytes") or size_bytes),
            free_bytes=int(resp["free_bytes"]) if resp.get("free_bytes") is not None else None,
            label=str(resp.get("label") or "TelaRamWeights"),
        )

    def unmount(self) -> None:
        try:
            resp = _helper_call("unmount")
        except ProviderError as exc:
            raise ProviderError(str(exc)) from exc
        if not resp.get("ok"):
            raise ProviderError(str(resp.get("error") or "管理员助手卸载失败"))


def provider_for(cfg: dict[str, Any]) -> Provider:
    root = str(cfg.get("ram_weights_mount_root") or "").strip()
    if root:
        return ExistingProvider(root)
    return ManagedProvider()


# ---------------------------------------------------------------------------
# Working-set manager
# ---------------------------------------------------------------------------


def _state_load() -> dict[str, Any] | None:
    global _STATE_CACHE
    with _IO_LOCK:
        if _STATE_CACHE is None:
            data = _read_json(STATE_FILE, None)
            _STATE_CACHE = data if isinstance(data, dict) else None
        return _STATE_CACHE


def _state_save(state: dict[str, Any] | None) -> None:
    global _STATE_CACHE
    with _IO_LOCK:
        _STATE_CACHE = state
        if state is None:
            try:
                STATE_FILE.unlink(missing_ok=True)
            except OSError:
                pass
        else:
            _atomic_json(STATE_FILE, state)


def _rm_tree_checked(path: Path, root: Path) -> None:
    """Remove only our own staging directory beneath a provider root."""
    try:
        root_r = root.resolve()
        target = path.resolve()
        if target == root_r or root_r not in target.parents:
            return
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
    except OSError:
        pass


def _release_state(state: dict[str, Any] | None, cfg: dict[str, Any] | None = None) -> tuple[bool, str]:
    """Release the current working set (managed: unmount, existing: remove files)."""
    if not state:
        return True, ""
    kind = str(state.get("provider_kind") or "")
    subdir = Path(str(state.get("stage_dir") or ""))
    if not str(subdir):
        _state_save(None)
        return True, ""
    if kind == "managed":
        try:
            ManagedProvider().unmount()
        except ProviderError as exc:
            # Do not hide a busy unmount; leave the state for a later retry.
            return False, str(exc)
        try:
            if subdir.is_dir():
                shutil.rmtree(subdir, ignore_errors=True)
        except OSError:
            pass
        _state_save(None)
        return True, ""
    # Existing/preallocated volume: never unmount it.  Remove only the staging
    # directory we created.
    try:
        root = subdir.parent
        _rm_tree_checked(subdir, root)
    except Exception:
        pass
    _state_save(None)
    return True, ""


def _current_matching(state: dict[str, Any] | None, plan: Plan, provider: Provider) -> bool:
    if not state:
        return False
    if str(state.get("provider_kind") or "") != provider.kind:
        return False
    try:
        pst = provider.status()
        if not pst.available or not pst.root:
            return False
        if os.path.normcase(str(Path(str(state.get("root") or "")))) != os.path.normcase(str(Path(pst.root))):
            return False
    except Exception:
        return False
    sfiles = state.get("files") if isinstance(state.get("files"), list) else []
    if len(sfiles) != len(plan.files):
        return False
    by_role = {str(f.get("role")): f for f in sfiles}
    for want in plan.files:
        got = by_role.get(str(want.get("role")))
        if not got:
            return False
        if str(got.get("source_path") or "") != str(want.get("path") or ""):
            return False
        if int(got.get("source_size") or 0) != int(want.get("size") or 0):
            return False
        if int(got.get("source_mtime_ns") or 0) != int(want.get("mtime_ns") or 0):
            return False
    for f in sfiles:
        rp = Path(str(f.get("ram_path") or ""))
        if not _same_file_identity(rp, int(f.get("source_size") or 0), int(f.get("source_mtime_ns") or 0)):
            return False
    return True


def _stage_files(plan: Plan, provider: Provider, tasks: Any, is_cancelled: Callable[[], bool] | None = None) -> dict[str, Any]:
    """Materialize the working set under the provider's staging subdirectory."""
    st = provider.mount(plan.volume_bytes)
    if not st.available or not st.root:
        raise ProviderError(st.error or "RAM 盘不可用")
    stage_dir = Path(st.root) / _STAGE_SUBDIR
    try:
        stage_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ProviderError(f"无法创建 RAM 盘工作目录：{exc}") from exc
    state_files: list[dict[str, Any]] = []
    total = sum(int(f.get("size") or 0) for f in plan.files) or 1
    done = 0
    started = time.monotonic()
    last_paint = 0.0
    for f in plan.files:
        role = str(f.get("role") or "")
        src = Path(str(f.get("path") or ""))
        dst = stage_dir / ("diffusion_models" if role == "checkpoint" else "text_encoders") / src.name
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            sst = src.stat()
        except OSError as exc:
            raise ProviderError(f"源权重不可读：{src}: {exc}") from exc

        def _progress(written: int, total_file: int) -> None:
            nonlocal done, last_paint
            now = time.monotonic()
            if now - last_paint < 1.0 and written < total_file:
                return
            last_paint = now
            overall = (done + written) / total
            pct = max(0, min(100, int(overall * 100)))
            try:
                tasks.log(
                    f"[内存盘权重] 装载 {src.name} {written / _GIB:.1f}/{total_file / _GIB:.1f} GiB"
                    f"（总进度 {pct}% · {time.monotonic() - started:.0f}s）"
                )
                tasks.update_hud([
                    "░▒▓█ RAM 权重缓存 · 正在装载",
                    f"stage     {src.name[:48]} {written / _GIB:.1f}/{total_file / _GIB:.1f} GiB · {pct}%",
                    f"info      官方原生 CLI 将直接从内存盘读取权重",
                ])
            except Exception:
                pass

        if is_cancelled and is_cancelled():
            raise StageCancelled("任务已取消")
        _copy_file_unbuffered(src, dst, _progress, is_cancelled)
        try:
            sst2 = src.stat()
        except OSError as exc:
            raise ProviderError(f"复制过程中源权重消失：{src}") from exc
        if int(sst2.st_size) != int(sst.st_size) or int(sst2.st_mtime_ns) != int(sst.st_mtime_ns):
            raise ProviderError(f"复制过程中源权重发生变化：{src}")
        if not _sample_equal(src, dst):
            raise ProviderError(f"复制校验失败：{src} -> {dst}")
        done += int(sst.st_size)
        state_files.append({
            "role": role,
            "name": src.name,
            "source_path": str(src),
            "source_size": int(sst.st_size),
            "source_mtime_ns": int(sst.st_mtime_ns),
            "ram_path": str(dst),
            "ram_size": int(dst.stat().st_size),
        })
    state = {
        "version": 1,
        "provider_kind": provider.kind,
        "root": st.root,
        "stage_dir": str(stage_dir),
        "volume_bytes": int(plan.volume_bytes),
        "plan_mode": plan.mode,
        "files": state_files,
        "created_at": time.time(),
        "pid": os.getpid(),
    }
    _state_save(state)
    return state


class Prepared:
    def __init__(self, cmd: list[str], state: dict[str, Any] | None, plan: Plan | None,
                 diag: dict[str, Any], signature: str, refs: list[dict[str, Any]],
                 should_measure: bool, reason: str = "") -> None:
        self.cmd = cmd
        self.state = state
        self.plan = plan
        self.diag = diag
        self.signature = signature
        self.refs = refs
        self.should_measure = should_measure
        self.reason = reason


def _release_for_disk(cfg: dict[str, Any]) -> None:
    state = _state_load()
    if state and str(state.get("provider_kind") or "") == "managed":
        ok, why = _release_state(state, cfg)
        if not ok:
            _log(f"释放 RAM 工作集失败（将使用磁盘）：{why}")


def prepare_command(
    tasks: Any,
    cmd: list[str],
    cwd: Path | None,
    env: dict[str, str] | None,
    cfg: dict[str, Any],
    is_cancelled: Callable[[], bool] | None = None,
) -> Prepared:
    """Decide and stage before the native process.  Never raises for expected
    'no RAM plan' cases; the caller runs the original command from disk."""
    if not _is_tela_render(cmd):
        return Prepared(list(cmd), None, None, {"reason": "not a tela render"}, "", [], False)
    app = _app()
    refs, _roots = collect_model_refs(cmd, cfg, env, cwd)
    signature = command_signature(cmd, refs, cfg, app)
    history = _load_history()
    entry = history.get(signature) if isinstance(history.get(signature), dict) else None
    current = _state_load()
    provider = provider_for(cfg)
    pstatus = provider.status()
    diag: dict[str, Any] = {"provider": pstatus.as_dict(), "refs": [
        {"role": r.get("role"), "name": r.get("name"), "spec": r.get("spec"), "size": r.get("size")}
        for r in refs
    ]}
    if not pstatus.available:
        _release_for_disk(cfg)
        return Prepared(list(cmd), current, None, diag, signature, refs, True,
                         reason=pstatus.error or "RAM 盘 provider 未就绪，使用磁盘轨并记录基线")
    host = probe_host_memory()
    plan, pdiag = choose_plan(
        cfg, cmd, refs, env,
        history_entry=entry,
        host=host,
        current_state=current,
        provider_kind=provider.kind,
        provider_free_bytes=pstatus.free_bytes,
    )
    diag.update(pdiag)
    diag["host"] = {
        "total": host.total_bytes,
        "available": host.available_bytes,
        "commit_limit": host.commit_limit_bytes,
        "commit_available": host.commit_available_bytes,
    }
    if plan is None:
        # Free a managed RAM volume before falling back to disk.  An existing
        # externally mounted disk stays mounted (it is already reserved).
        _release_for_disk(cfg)
        return Prepared(list(cmd), None, None, diag, signature, refs, True, reason=str(pdiag.get("reason") or ""))

    # If the same set is already present and valid, just reuse it.
    current_ok = _current_matching(current, plan, provider)
    if current_ok:
        mapping = {str(f.get("role")): str(f.get("ram_path")) for f in (current or {}).get("files", [])}
        return Prepared(_rewrite_render_command(cmd, mapping), current, plan, diag, signature, refs, True)

    # Replace/clear the old working set.
    if current:
        ok, why = _release_state(current, cfg)
        if not ok:
            # A busy unmount means another render/process still owns it.  Do
            # not reuse and do not stage a second disk.
            return Prepared(list(cmd), current, None, diag, signature, refs, True,
                             reason=f"旧 RAM 工作集无法释放：{why}")
    try:
        state = _stage_files(plan, provider, tasks, is_cancelled)
    except StageCancelled:
        try:
            _release_state(_state_load(), cfg)
        except Exception:
            pass
        raise
    except Exception as exc:
        try:
            _release_state(_state_load(), cfg)
        except Exception:
            pass
        diag["stage_error"] = str(exc)
        _log(f"stage failed: {exc}")
        return Prepared(list(cmd), None, None, diag, signature, refs, True,
                         reason=f"RAM 盘装载失败，回退磁盘：{exc}")

    # Re-check memory after the volume is actually reserved.  This catches
    # other applications taking memory between planning and staging.
    host2 = probe_host_memory()
    need = int(plan.measured_peak) + int(plan.reserve_bytes)
    if host2.available_bytes < need:
        _release_state(state, cfg)
        diag["post_mount_available"] = host2.available_bytes
        return Prepared(list(cmd), None, None, diag, signature, refs, True,
                         reason=(
                             f"装载后可用内存偏低：{host2.available_bytes/_GIB:.1f} GiB"
                             f" < 峰值+保留 {need/_GIB:.1f} GiB，已回退磁盘"
                         ))
    mapping = {str(f.get("role")): str(f.get("ram_path")) for f in state.get("files", [])}
    if not mapping:
        _release_state(state, cfg)
        return Prepared(list(cmd), None, None, diag, signature, refs, True, reason="没有可用的 RAM 映射")
    for role, ram in mapping.items():
        if not Path(ram).is_file():
            _release_state(state, cfg)
            return Prepared(list(cmd), None, None, diag, signature, refs, True,
                             reason=f"RAM 文件不存在：{ram}")
    return Prepared(_rewrite_render_command(cmd, mapping), state, plan, diag, signature, refs, True)


# ---------------------------------------------------------------------------
# Config / status / lifecycle
# ---------------------------------------------------------------------------


_LAST_DECISION: dict[str, Any] = {}
_LAST_ERROR = ""


def _busy(app: Any = None) -> bool:
    app = app or _app()
    try:
        tasks = getattr(app, "TASKS", None)
        if tasks is not None and bool(getattr(tasks, "running", False)):
            return True
        hist = getattr(tasks, "history", None)
        # A task's process handles are also a reliable busy signal.
        if tasks is not None and getattr(tasks, "proc", None) is not None:
            return True
    except Exception:
        pass
    return False


def _stop_warm_daemon() -> None:
    global _WARNED_WARM_STOP
    try:
        from studio import warm_engine as we  # type: ignore
        if we._daemon_alive():
            we.stop(free=True, quiet=True)
            _WARNED_WARM_STOP = True
            _log("native RAM mode active: stopped resident warm daemon")
    except Exception as exc:
        _log(f"could not stop warm daemon: {exc}")


def _save_ram_config(changes: dict[str, Any]) -> dict[str, Any]:
    app = _app()
    cfg = app.load_config()
    for k in ("ram_weights_enabled", "ram_weights_plan", "ram_weights_reserve_gb", "ram_weights_mount_root"):
        if k not in changes:
            continue
        if k == "ram_weights_enabled":
            cfg[k] = bool(changes[k])
        elif k == "ram_weights_plan":
            raw = str(changes[k] or "auto").strip().lower()
            if raw not in ("auto", "te", "dit", "both"):
                raise ValueError("ram_weights_plan must be auto|te|dit|both")
            cfg[k] = raw
        elif k == "ram_weights_reserve_gb":
            try:
                val = float(changes[k] or 0.0)
            except (TypeError, ValueError):
                raise ValueError("ram_weights_reserve_gb must be a number")
            cfg[k] = 0.0 if val <= 0 else max(4.0, round(val, 1))
        elif k == "ram_weights_mount_root":
            cfg[k] = str(changes[k] or "").strip()
    # Native RAM and the resident serve engine are mutually exclusive resource
    # owners.  Native is the deliberate primary path, so disable warm use.
    if bool(cfg.get("ram_weights_enabled")):
        cfg["warm_engine_use"] = False
    app.save_config(cfg)
    return cfg


def set_enabled(enabled: bool) -> dict[str, Any]:
    if _busy():
        return {"ok": False, "error": "当前有任务在运行，等生成结束后再切换 RAM 权重模式。"}
    with _MANAGER_LOCK:
        if _busy():
            return {"ok": False, "error": "当前有任务在运行，等生成结束后再切换 RAM 权重模式。"}
        if enabled:
            _stop_warm_daemon()
            _save_ram_config({"ram_weights_enabled": True})
            return {"ok": True, "message": "已启用 RAM 权重缓存：首个未校准的渲染配置会先走磁盘并记录峰值，之后按余量自动装载。"}
        else:
            state = _state_load()
            if state:
                ok, why = _release_state(state, _cfg())
                if not ok:
                    return {"ok": False, "error": f"停用前卸载 RAM 盘失败：{why}"}
            _save_ram_config({"ram_weights_enabled": False})
            return {"ok": True, "message": "已关闭 RAM 权重缓存；后续任务使用官方原生 CLI 的磁盘路径。"}


def unload_working_set() -> dict[str, Any]:
    if _busy():
        return {"ok": False, "error": "当前有任务在运行，任务结束后再卸载 RAM 权重。"}
    with _MANAGER_LOCK:
        if _busy():
            return {"ok": False, "error": "当前有任务在运行，任务结束后再卸载 RAM 权重。"}
        state = _state_load()
        if not state:
            return {"ok": True, "message": "当前没有已装载的 RAM 工作集。"}
        ok, why = _release_state(state, _cfg())
        if not ok:
            return {"ok": False, "error": f"卸载失败：{why}"}
        return {"ok": True, "message": "RAM 权重工作集已卸载。"}


def _cleanup_at_exit() -> None:
    try:
        with _MANAGER_LOCK:
            state = _state_load()
            if state:
                _release_state(state, _cfg())
    except Exception:
        pass


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = ctypes.c_void_p
        h = k32.OpenProcess(0x1000, False, int(pid))
        if not h:
            return False
        try:
            code = ctypes.c_ulong(0)
            ok = k32.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
            return bool(ok) and int(code.value) == 259
        finally:
            k32.CloseHandle(ctypes.c_void_p(h))
    except Exception:
        return False


def _cleanup_orphan_state() -> None:
    """Release a managed RAM volume left by a dead Studio process."""
    try:
        state = _state_load()
        if not state:
            return
        pid = int(state.get("pid") or 0)
        if pid and pid != os.getpid() and _pid_alive(pid):
            return
        if _busy():
            return
        with _MANAGER_LOCK:
            if _busy():
                return
            ok, why = _release_state(state, _cfg())
            if not ok:
                _log(f"orphan cleanup failed: {why}")
    except Exception as exc:
        _log(f"orphan cleanup error: {exc}")


def _ui_status() -> dict[str, Any]:
    cfg = _cfg()
    provider = provider_for(cfg)
    pst = provider.status()
    host = probe_host_memory()
    state = _state_load()
    history = _load_history()
    reserve, reserve_src = _cfg_reserve(cfg, host)
    files = []
    valid = False
    if state:
        valid = True
        for f in state.get("files") or []:
            rp = str(f.get("ram_path") or "")
            ok = _same_file_identity(Path(rp), int(f.get("source_size") or 0), int(f.get("source_mtime_ns") or 0))
            valid = valid and ok
            files.append({
                "role": f.get("role"),
                "name": f.get("name"),
                "size": f.get("source_size"),
                "ram_path": rp,
                "valid": ok,
            })
    warm_alive = False
    try:
        from studio import warm_engine as we  # type: ignore
        warm_alive = bool(we._daemon_alive())
    except Exception:
        pass
    recent_measurements: list[dict[str, Any]] = []
    try:
        ordered = sorted(
            history.values(),
            key=lambda e: float((e or {}).get("updated_at") or 0),
            reverse=True,
        )[:5]
        for e in ordered:
            if not isinstance(e, dict):
                continue
            recent_measurements.append({
                "private_ws_peak": int(e.get("private_ws_peak") or 0),
                "ws_peak": int(e.get("ws_peak") or 0),
                "shared_ws_peak": int(e.get("shared_ws_peak") or 0),
                "commit_peak": int(e.get("commit_peak") or 0),
                "samples": int(e.get("samples") or 0),
                "updated_at": e.get("updated_at"),
                "note": e.get("note"),
                "models": e.get("models") or [],
            })
    except Exception:
        pass
    return {
        "ok": True,
        "enabled": _truthy(cfg.get("ram_weights_enabled")),
        "plan": _cfg_plan_name(cfg),
        "reserve_gb": round(reserve / _GIB, 2),
        "reserve_source": reserve_src,
        "mount_root": str(cfg.get("ram_weights_mount_root") or ""),
        "host": {
            "total": host.total_bytes,
            "available": host.available_bytes,
            "commit_limit": host.commit_limit_bytes,
            "commit_available": host.commit_available_bytes,
        },
        "provider": pst.as_dict(),
        "working_set": {
            "present": bool(state),
            "valid": bool(valid),
            "provider_kind": (state or {}).get("provider_kind"),
            "root": (state or {}).get("root"),
            "volume_bytes": (state or {}).get("volume_bytes"),
            "plan_mode": (state or {}).get("plan_mode"),
            "created_at": (state or {}).get("created_at"),
            "files": files,
        },
        "history_entries": len(history),
        "measurements": recent_measurements,
        "last_decision": dict(_LAST_DECISION),
        "last_error": _LAST_ERROR,
        "warm_daemon_alive": warm_alive,
        "busy": _busy(),
    }


def _register_http_routes(api: Any) -> None:
    if getattr(api, "_ram_weights_routes", False):
        return

    @api.get("/api/ram-weights/status")
    def ram_weights_status():
        try:
            return _ui_status()
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    @api.post("/api/ram-weights/set")
    def ram_weights_set(payload: dict[str, Any] | None = None):
        payload = payload or {}
        try:
            if "enabled" in payload:
                res = set_enabled(bool(payload.get("enabled")))
                if not res.get("ok"):
                    return res
            return {"ok": True, **_ui_status()}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    @api.post("/api/ram-weights/plan")
    def ram_weights_plan(payload: dict[str, Any] | None = None):
        payload = payload or {}
        try:
            if _busy():
                return {"ok": False, "error": "当前有任务在运行，等生成结束后再修改 RAM 权重选项。"}
            with _MANAGER_LOCK:
                changes: dict[str, Any] = {}
                if "plan" in payload:
                    changes["ram_weights_plan"] = payload.get("plan")
                if "reserve_gb" in payload:
                    changes["ram_weights_reserve_gb"] = payload.get("reserve_gb")
                if "mount_root" in payload:
                    changes["ram_weights_mount_root"] = payload.get("mount_root")
                if changes:
                    old_root = str(_cfg().get("ram_weights_mount_root") or "")
                    new_root = str(changes.get("ram_weights_mount_root", old_root) or "").strip()
                    if "ram_weights_mount_root" in changes and new_root != old_root:
                        state = _state_load()
                        if state:
                            ok, why = _release_state(state, _cfg())
                            if not ok:
                                return {"ok": False, "error": f"更换 RAM 盘目录前无法卸载旧工作集：{why}"}
                    _save_ram_config(changes)
            return {"ok": True, **_ui_status()}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    @api.post("/api/ram-weights/unload")
    def ram_weights_unload():
        try:
            res = unload_working_set()
            if not res.get("ok"):
                return res
            return {**res, **_ui_status()}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    try:
        setattr(api, "_ram_weights_routes", True)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Studio command hook
# ---------------------------------------------------------------------------


def capture_native(app: Any) -> None:
    """Remember the untouched official run_cmd before warm_engine wraps it."""
    global _OFFICIAL_RUN_CMD, _APP
    _APP = app
    if _OFFICIAL_RUN_CMD is None:
        _OFFICIAL_RUN_CMD = getattr(getattr(app, "TaskManager", None), "run_cmd", None)


def _log_decision(tasks: Any, decision: str, plan: dict[str, Any] | None = None) -> None:
    try:
        tasks.log(f"[内存盘权重] {decision}")
    except Exception:
        pass
    _log(decision)


def _run_native(
    manager: Any,
    cmd: list[str],
    cwd: Path | None,
    env: dict[str, str] | None,
    capture_tela_hud: bool,
    official: Any,
    run_state: dict[str, Any] | None = None,
) -> int:
    global _LAST_DECISION, _LAST_ERROR
    if not _truthy(_cfg().get("ram_weights_enabled")):
        raise RuntimeError("native RAM mode not enabled")
    _stop_warm_daemon()
    if not _is_tela_render(cmd):
        return official(manager, cmd, cwd, env, capture_tela_hud)

    with _MANAGER_LOCK:
        prep: Prepared | None = None
        cfg = _cfg()
        try:
            prep = prepare_command(
                manager, list(cmd), cwd, env, cfg,
                is_cancelled=lambda: bool(getattr(manager, "cancel_flag", False)),
            )
        except StageCancelled as exc:
            _LAST_ERROR = str(exc)
            raise RuntimeError("任务已取消") from exc
        except Exception as exc:  # noqa: BLE001 - never block the official render
            _LAST_ERROR = str(exc)
            _log(f"prepare error, falling back to disk: {exc}")
            try:
                _release_for_disk(cfg)
            except Exception:
                pass
            prep = None
        model_refs = prep.refs if prep else []
        if prep and prep.plan:
            mapped_names = ", ".join(
                f"{f.get('role')}={f.get('name')}" for f in prep.plan.files
            )
            _LAST_DECISION = {
                "at": time.time(),
                "mode": prep.plan.mode,
                "volume_bytes": prep.plan.volume_bytes,
                "measured_peak": prep.plan.measured_peak,
                "reserve_bytes": prep.plan.reserve_bytes,
                "files": [f.get("name") for f in prep.plan.files],
                "mapped": mapped_names,
                "why": "used",
            }
            _log_decision(
                manager,
                f"本次 DiT/TE 使用 RAM 盘：{prep.plan.mode}，卷 {prep.plan.volume_bytes/_GIB:.1f} GiB，"
                f"实测主机峰值 {prep.plan.measured_peak/_GIB:.1f} GiB，保留 {prep.plan.reserve_bytes/_GIB:.1f} GiB"
                + (f"；{mapped_names}" if mapped_names else ""),
            )
        else:
            why = (prep.reason if prep else _LAST_ERROR) or "未满足 RAM 轨条件"
            _LAST_DECISION = {"at": time.time(), "mode": "disk", "why": why}
            _log_decision(manager, f"本次使用磁盘轨：{why}")
        exec_cmd = prep.cmd if prep else list(cmd)
        sig = prep.signature if prep else ""
        monitor = ProcessPeakMonitor("tela.exe") if model_refs else None
        if monitor is not None:
            try:
                monitor.start()
            except Exception as exc:
                _log(f"process monitor start failed: {exc}")
                monitor = None
        peak: dict[str, int] = {}
        if run_state is not None:
            run_state["started"] = True
        try:
            rc = official(manager, exec_cmd, cwd, env, capture_tela_hud)
        finally:
            if monitor is not None:
                try:
                    peak = monitor.stop()
                except Exception:
                    peak = {}
        if rc == 0 and prep and sig and model_refs and peak.get("samples", 0) > 0:
            try:
                note = "ram" if (prep.plan is not None) else "disk"
                record_measurement(sig, peak, model_refs, note)
                _log_decision(
                    manager,
                    f"已记录原生内存基线：私有工作集峰值 {peak['private_ws_peak']/_GIB:.2f} GiB，"
                    f"提交峰值 {peak['commit_peak']/_GIB:.2f} GiB（{note}，{peak['samples']} 次采样）",
                )
            except Exception as exc:
                _log(f"record measurement failed: {exc}")
        return rc


def install(app: Any) -> None:
    """Wrap TaskManager.run_cmd with native RAM priority (loaded after warm)."""
    global _APP, _NATIVE_RUN_CMD_INSTALLED, _OFFICIAL_RUN_CMD
    _APP = app
    if _OFFICIAL_RUN_CMD is None:
        # When installed standalone in tests, the current function is official.
        _OFFICIAL_RUN_CMD = getattr(getattr(app, "TaskManager", None), "run_cmd", None)
    if _NATIVE_RUN_CMD_INSTALLED or not callable(_OFFICIAL_RUN_CMD):
        return
    inner = getattr(app.TaskManager, "run_cmd", None)

    def run_cmd(self, cmd, cwd=None, env=None, capture_tela_hud=False):
        try:
            enabled = _truthy(_cfg().get("ram_weights_enabled"))
        except Exception:
            enabled = False
        if not enabled:
            # Preserve the existing warm / official behavior exactly.
            if callable(inner):
                return inner(self, cmd, cwd, env, capture_tela_hud)
            return _OFFICIAL_RUN_CMD(self, cmd, cwd, env, capture_tela_hud)
        run_state = {"started": False}
        try:
            return _run_native(self, list(cmd or []), cwd, env, capture_tela_hud, _OFFICIAL_RUN_CMD, run_state)
        except Exception as exc:  # noqa: BLE001 - only fall back if the official process never started
            if run_state.get("started"):
                raise
            global _LAST_ERROR
            _LAST_ERROR = str(exc)
            try:
                self.log(f"[内存盘权重] 启动前异常，回退官方原生命令：{exc}")
            except Exception:
                pass
            return _OFFICIAL_RUN_CMD(self, cmd, cwd, env, capture_tela_hud)

    app.TaskManager.run_cmd = run_cmd
    _NATIVE_RUN_CMD_INSTALLED = True
    try:
        api = getattr(app, "app", None)
        if api is not None:
            _register_http_routes(api)
    except Exception as exc:
        _log(f"route registration failed: {exc}")
    atexit.register(_cleanup_at_exit)
    _log(
        "native RAM weights initialized: " +
        ("enabled" if _truthy(_cfg().get("ram_weights_enabled")) else "disabled") +
        " (no tela serve / no patched tela runtime)"
    )
    try:
        _cleanup_orphan_state()
    except Exception as exc:
        _log(f"startup orphan cleanup error: {exc}")
