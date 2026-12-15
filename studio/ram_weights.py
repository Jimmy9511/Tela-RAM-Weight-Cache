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
* Measurements are grouped into model families (runtime + model/quant/LoRA +
  memory-affecting pipeline flags).  Source media, size and frame count are a
  payload envelope: once a family has a baseline covering the current payload
  (same or smaller frames / pixel-frames / reference pixels), its worst measured
  peak is reused without another disk calibration.  Larger payloads still
  calibrate once on disk before they can be cached.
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
import re
import shutil
import socket
import subprocess
import sys
import tempfile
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
MIGRATIONS_FILE = Path(os.environ.get("TELA_RAM_WEIGHTS_MIGRATIONS_FILE") or (_RUNTIME_DIR / "ram-weights-migrations.json"))
LOG_FILE = Path(os.environ.get("TELA_RAM_WEIGHTS_LOG") or (_RUNTIME_DIR / "ram-weights.log"))

_MIB = 1024 * 1024
_GIB = 1024 * _MIB
_MIN_RESERVE = 4 * _GIB
_MAX_STAGE_OVERHEAD = 1024 * _MIB
_STAGE_SUBDIR = "tela_ram_weights"
_HELPER_INFO = Path(os.environ.get("TELA_RAM_HELPER_CONFIG", r"C:\ProgramData\TelaRamDisk\helper.json"))
# Bumped when the normalised command signature changes shape.  Baselines keyed
# by an older version are kept for audit but are never matched again.
SIGNATURE_VERSION = 2
# Family / payload metadata are additive to the exact signature.  Bumping these
# versions invalidates family-envelope reuse only; exact matches keep working.
FAMILY_VERSION = 1
PAYLOAD_VERSION = 1
ENRICHMENT_FILE = Path(
    os.environ.get("TELA_RAM_WEIGHTS_ENRICHMENT_FILE")
    or (_RUNTIME_DIR / "ram-weights-enrichment.json")
)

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


_DROP_WITH_VALUE = {
    "--prompt",
    "--prompt-neg",
    "--seed",
    "--out",
    "-o",
    "--output",
    "--prompt-file",
}
_PATH_VALUE_FLAGS = {
    "--ref",
    "--ref-mask",
    "--first-frame",
    "--last-frame",
    "--canvas",
    "--mask",
    "--audio",
    "--input",
    "-i",
    "--control",
    "--controlnet",
    "--latent-upscaler",
    "--dial",
    "--shots",
}
_SHOT_NON_MEMORY_KEYS = {"prompt", "prompt_neg", "seed"}
_MEDIA_EXTS = {
    ".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v",
    ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif",
    ".wav", ".mp3", ".flac", ".m4a", ".ogg",
}
_IMAGE_MEDIA_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
_VIDEO_MEDIA_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".ts", ".mts"}
_AUDIO_MEDIA_EXTS = {".wav", ".mp3", ".flac", ".m4a", ".ogg", ".aac", ".opus"}

# Family envelope: values of these flags are payload, not identity.  Two runs
# that only change the source media, output size/frame count or audio mode belong
# to the same model family and can share a conservative measured peak.
_FAMILY_SHAPE_FLAGS = {"--size", "--frames", "--duration"}
_FAMILY_MEDIA_FLAGS = {
    "--ref",
    "--ref-mask",
    "--first-frame",
    "--last-frame",
    "--canvas",
    "--mask",
    "--control",
    "--controlnet",
    "--control-media",
    "--input",
    "-i",
}
_FAMILY_AUDIO_FLAG = "--audio"
# Sampling schedule knobs do not change the resident host footprint; keeping
# them out of the family key avoids recalibration when only steps/knots change.
_FAMILY_DROP_FLAGS = {"--steps", "--sampler", "--knots", "--shift"}
_FAMILY_FRAMES_TOLERANCE = 1.05
_FAMILY_PIXELS_TOLERANCE = 1.05
_FAMILY_REF_PIXELS_TOLERANCE = 1.10
_FAMILY_AUDIO_UPLIFT = 1 * _GIB
_FAMILY_EXCESS_UPLIFT = 1.5
# Adding/removing tela's second (latent-upscaler) pass does not change the
# checkpoint / TE / LoRA working set, but it raises the measured host peak
# (observed 1.13x on a 0.1 MP short clip and roughly 1.3-1.4x on 1.5 MP
# workloads).  When only a single-stage baseline is available for a two-stage
# run, use a deliberately conservative uplift; a real two-stage baseline is
# always preferred when present, and a too-tight health line still falls back
# to disk calibration.
_STAGE2_UPLIFT = 1.8
_STAGE2_MIN_EXTRA = 2 * _GIB
# A workspace that is already mounted does not need to be re-charged (or
# unmounted/re-copied) just because host memory moved by a few hundred MiB after
# staging.  Reusing it may give up at most this much of the configured reserve,
# never going below _MIN_RESERVE.
_LOADED_REUSE_TOLERANCE = 1 * _GIB


def _norm_abs(path: str | Path) -> str:
    try:
        return os.path.normcase(os.path.abspath(str(path)))
    except (OSError, ValueError):
        return os.path.normcase(str(path))


def _tela_io_roots(app: Any = None) -> list[Path]:
    """Directories Studio uses for per-run scratch CLI files."""
    roots: list[Path] = []
    seen: set[str] = set()

    def _add(candidate: Any) -> None:
        try:
            p = Path(str(candidate))
        except (TypeError, ValueError):
            return
        key = _norm_abs(p)
        if key not in seen:
            seen.add(key)
            roots.append(p)

    app = app if app is not None else _app()
    fn = getattr(app, "_safe_tela_io_dir", None)
    if callable(fn):
        try:
            _add(fn())
        except Exception:
            pass
    _add(ROOT / "outputs" / "cache")
    _add(Path(tempfile.gettempdir()) / "tela_studio_io")
    _add(Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "tela_studio_io")
    return roots


def _is_ephemeral_path(path: str | Path, roots: list[Path]) -> bool:
    raw = str(path or "").strip().strip('"')
    if not raw:
        return False
    target = _norm_abs(raw)
    for root in roots:
        base = _norm_abs(root)
        if target == base or target.startswith(base + os.sep):
            return True
    return False


def _split_ephemeral_suffix(value: str) -> tuple[str, str]:
    """Split ``path[:modifiers]`` without breaking a Windows drive colon."""
    raw = str(value or "")
    start = 2 if (len(raw) >= 2 and raw[1] == ":" and raw[0].isalpha()) else 0
    idx = raw.find(":", start)
    if idx < 0:
        return raw, ""
    return raw[:idx], raw[idx:]


def _probe_media_meta(path: Path, app: Any) -> dict[str, Any]:
    probe = getattr(app, "probe_media_file", None) if app is not None else None
    if callable(probe):
        try:
            meta = probe(path)
            if isinstance(meta, dict):
                return meta
        except Exception:
            pass
    return {}


def _media_descriptor(kind: str, path: Path, app: Any) -> str:
    """Stable identity for a generated per-run video (guide / inpaint pad)."""
    meta = _probe_media_meta(path, app)

    def _num(key: str) -> float:
        try:
            return float(meta.get(key) or 0.0)
        except (TypeError, ValueError):
            return 0.0

    dur = round(_num("duration"), 2)
    frames = int(_num("nb_frames"))
    width = int(_num("width"))
    height = int(_num("height"))
    if frames <= 0 and dur > 0:
        fps = _num("fps") or 24.0
        if fps > 0:
            frames = int(round(dur * fps))
    if dur > 0 or frames > 0:
        return f"@ephemeral:{kind}:{dur:.2f}s:{frames}f:{width}x{height}"
    # No probe: identical ffmpeg arguments normally give an identical byte
    # size, while mtime would change on every run.
    try:
        size = path.stat().st_size
    except OSError:
        size = 0
    return f"@ephemeral:{kind}:unprobed:{size}B"


def _ephemeral_kind(path: Path) -> str:
    name = path.name.lower()
    if path.stem.lower().endswith("_stage2_tmp"):
        return "stage2"
    if name.startswith("guide_"):
        return "guide"
    if name.startswith("inpaint_canvas_"):
        return "inpaint-canvas"
    if name.startswith("inpaint_mask_"):
        return "inpaint-mask"
    return ""


def _ephemeral_file_descriptor(path: Path, app: Any) -> str:
    kind = _ephemeral_kind(path)
    if kind:
        return _media_descriptor(kind, path, app)
    if path.suffix.lower() in _MEDIA_EXTS:
        meta = _probe_media_meta(path, app)
        try:
            has_shape = (
                float(meta.get("duration") or 0.0) > 0
                or int(meta.get("nb_frames") or 0) > 0
                or int(meta.get("width") or 0) > 0
            )
        except (TypeError, ValueError):
            has_shape = False
        if has_shape:
            return _media_descriptor("media", path, app)
    # Staged non-ASCII inputs are hardlinks/copies that preserve the source
    # mtime, so size+mtime is both stable across runs and sensitive to a
    # replaced source file.
    try:
        st = path.stat()
        return f"@ephemeral:file:{st.st_size}:{st.st_mtime_ns}"
    except OSError:
        return f"@ephemeral:file:{path.name}"


def _clean_shot_payload(obj: Any, app: Any, roots: list[Path]) -> Any:
    if isinstance(obj, dict):
        return {
            str(k): _clean_shot_payload(v, app, roots)
            for k, v in obj.items()
            if str(k) not in _SHOT_NON_MEMORY_KEYS
        }
    if isinstance(obj, list):
        return [_clean_shot_payload(v, app, roots) for v in obj]
    if isinstance(obj, str):
        return _normalize_ephemeral_value("--ref", obj, app, roots)
    return obj


def _shots_descriptor(path: Path, app: Any, roots: list[Path]) -> str:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        try:
            st = path.stat()
            return f"ephemeral:shots:raw:{st.st_size}:{st.st_mtime_ns}"
        except OSError:
            return "ephemeral:shots:raw"
    cleaned = _clean_shot_payload(data, app, roots)
    try:
        blob = json.dumps(cleaned, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        blob = repr(cleaned)
    digest = hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]
    return f"ephemeral:shots:{digest}"


def _normalize_ephemeral_value(flag: str, value: str, app: Any, roots: list[Path]) -> str:
    raw = str(value or "")
    if not raw:
        return raw
    if flag == "--shots":
        target = raw[1:] if raw.startswith("@") else raw
        base, _suffix = _split_ephemeral_suffix(target)
        if _is_ephemeral_path(base, roots) or base.lower().endswith("_shots.json"):
            desc = _shots_descriptor(Path(base), app, roots)
            return ("@" if raw.startswith("@") else "") + desc
        return raw
    base, suffix = _split_ephemeral_suffix(raw)
    if not base:
        return raw
    # Chained post-upscale pass 2 uses <-i <out>_stage2_tmp.mp4>; the pass-1
    # output stem is auto-named with a timestamp, so normalise by media shape
    # regardless of where Studio wrote it.
    if flag in ("-i", "--input") and _ephemeral_kind(Path(base)) == "stage2":
        return _media_descriptor("stage2", Path(base), app) + suffix
    if not _is_ephemeral_path(base, roots):
        return raw
    return _ephemeral_file_descriptor(Path(base), app) + suffix


def _strip_upscaler_seed(value: str) -> str:
    """Standalone SeedVR2 embeds a resolved random :seed=N in --upscaler."""
    return re.sub(r":seed=-?\d+", "", str(value or ""))


def _normalized_command(
    cmd: list[str],
    *,
    app: Any = None,
    io_roots: list[Path] | None = None,
) -> list[str]:
    """Drop prompt/seed/output arguments and normalise per-run scratch paths.

    A baseline is a host-memory prediction, so it must depend only on the
    stable render configuration (runtime, models, quantisation, size, frames,
    window, references, ...).  Studio creates fresh scratch names for every
    run (swap guide video, prompt files, inpaint padding files, storyboard JSON,
    staged non-ASCII inputs); those must never create a new baseline.
    """
    roots = io_roots if io_roots is not None else _tela_io_roots(app)
    out: list[str] = []
    i = 0
    while i < len(cmd):
        tok = str(cmd[i])
        key = tok.split("=", 1)[0] if tok.startswith("--") else tok
        if "." in key and key.startswith("--"):
            key = key.split(".", 1)[0]
        if key in _DROP_WITH_VALUE:
            if "=" in tok:
                i += 1
            else:
                i += 2
            continue
        if tok.startswith("--") and "=" in tok:
            flag, val = tok.split("=", 1)
            flag_key = flag.split(".", 1)[0]
            if flag_key == "--upscaler":
                out.append(f"{flag}={_strip_upscaler_seed(val)}")
                i += 1
                continue
            if flag_key in _PATH_VALUE_FLAGS:
                out.append(f"{flag}={_normalize_ephemeral_value(flag_key, val, app, roots)}")
                i += 1
                continue
        if tok == "--upscaler" and i + 1 < len(cmd):
            out.extend([tok, _strip_upscaler_seed(str(cmd[i + 1]))])
            i += 2
            continue
        if tok in _PATH_VALUE_FLAGS and i + 1 < len(cmd):
            out.append(tok)
            out.append(_normalize_ephemeral_value(tok, str(cmd[i + 1]), app, roots))
            i += 2
            continue
        out.append(tok)
        i += 1
    return out


def _looks_like_path_value(value: str) -> bool:
    s = str(value or "").strip().strip('"')
    if not s:
        return False
    low = s.lower()
    if low.startswith("@ephemeral:"):
        return True
    if s.startswith("@"):
        return False
    if os.path.isabs(s) or "/" in s or "\\" in s:
        return True
    return Path(s).suffix.lower() in _MEDIA_EXTS


def _media_kind_of_value(value: str) -> str:
    raw = str(value or "").strip().strip('"')
    low = raw.lower()
    if low.startswith("@ephemeral:"):
        parts = raw.split(":")
        kind = parts[1].lower() if len(parts) > 1 else ""
        if kind in ("guide", "stage2", "inpaint-canvas"):
            return "video"
        if kind in ("inpaint-mask",):
            return "image"
    base, _suffix = _split_ephemeral_suffix(raw)
    ext = Path(base).suffix.lower()
    if ext in _IMAGE_MEDIA_EXTS:
        return "image"
    if ext in _VIDEO_MEDIA_EXTS:
        return "video"
    if ext in _AUDIO_MEDIA_EXTS:
        return "audio"
    return "file"


def _family_media_token(raw: str) -> str:
    """Reduce a media/input value to shape-independent kind + modifiers.

    ``--ref F:\\out\\guide_<timestamp>.mp4`` and ``--ref F:\\out\\img.png:0.6mp``
    become ``@media:video`` and ``@media:image:0.6mp``.  The file path and the
    media duration/dimensions are payload (see ``payload_descriptor``), while
    the kind and explicit modifiers still affect the render configuration.
    """
    value = str(raw or "").strip().strip('"')
    if not value:
        return ""
    if value.lower().startswith("@ephemeral:"):
        return f"@media:{_media_kind_of_value(value)}"
    base, suffix = _split_ephemeral_suffix(value)
    if not _looks_like_path_value(value):
        return f"@media:mode:{base}{suffix}"
    return f"@media:{_media_kind_of_value(value)}{suffix}"


def _family_command(
    cmd: list[str],
    *,
    app: Any = None,
    io_roots: list[Path] | None = None,
) -> list[str]:
    """Normalised argv that identifies a model family, not one payload.

    Media paths, output shape/frame count and audio mode are replaced with
    placeholders; everything else after prompt/seed/output removal stays exact
    (models, quantisation, LoRA, CUDA graph, VRAM budget, latent upscaler,
    control/refmod features, ...).
    """
    norm = _normalized_command(cmd, app=app, io_roots=io_roots)
    out: list[str] = []
    i = 0
    while i < len(norm):
        tok = str(norm[i])
        if tok.startswith("--") and "=" in tok:
            flag, value = tok.split("=", 1)
            key = flag.split(".", 1)[0]
            if key in _FAMILY_DROP_FLAGS:
                i += 1
                continue
            if key in _FAMILY_SHAPE_FLAGS:
                out.append(f"{flag}=@shape")
                i += 1
                continue
            if key == _FAMILY_AUDIO_FLAG:
                out.append(f"{flag}=@audio")
                i += 1
                continue
            if key in _FAMILY_MEDIA_FLAGS:
                out.append(f"{flag}={_family_media_token(value)}")
                i += 1
                continue
            out.append(tok)
            i += 1
            continue
        key = tok.split(".", 1)[0] if tok.startswith("--") else tok
        if key in _FAMILY_DROP_FLAGS and i + 1 < len(norm):
            i += 2
            continue
        if tok in _FAMILY_SHAPE_FLAGS and i + 1 < len(norm):
            out.extend([tok, "@shape"])
            i += 2
            continue
        if tok == _FAMILY_AUDIO_FLAG and i + 1 < len(norm):
            out.extend([tok, "@audio"])
            i += 2
            continue
        if tok in _FAMILY_MEDIA_FLAGS and i + 1 < len(norm):
            out.extend([tok, _family_media_token(str(norm[i + 1]))])
            i += 2
            continue
        out.append(tok)
        i += 1
    return out


def _iter_flag_values(cmd: list[str], flags: set[str]) -> list[tuple[str, str]]:
    """Return ``(flag, value)`` for raw command tokens, both ``--f v`` and ``--f=v``."""
    out: list[tuple[str, str]] = []
    i = 0
    while i < len(cmd):
        tok = str(cmd[i])
        if tok.startswith("--") and "=" in tok:
            flag, value = tok.split("=", 1)
            key = flag.split(".", 1)[0]
            if key in flags:
                out.append((key, value))
            i += 1
            continue
        key = tok.split(".", 1)[0] if tok.startswith("--") else tok
        if key in flags and i + 1 < len(cmd):
            out.append((key, str(cmd[i + 1])))
            i += 2
            continue
        i += 1
    return out


def _exe_identity(cmd: list[str]) -> str:
    try:
        exe_path = Path(str(cmd[0]))
        st = exe_path.stat()
        return f"{exe_path.resolve()}|{st.st_size}|{st.st_mtime_ns}"
    except OSError:
        return str(cmd[0]) if cmd else ""


def _model_identities(refs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "role": r["role"],
            "path": r["path"],
            "size": r["size"],
            "mtime_ns": r["mtime_ns"],
        }
        for r in sorted(refs, key=lambda x: x["role"])
    ]


def family_key(
    cmd: list[str],
    refs: list[dict[str, Any]],
    cfg: dict[str, Any],
    app: Any,
) -> str:
    """Stable key for the model/pipeline family that determines host memory."""
    roots = _tela_io_roots(app)
    payload = {
        "v": FAMILY_VERSION,
        "exe": _exe_identity(cmd),
        "models": _model_identities(refs),
        "argv": _family_command(cmd, app=app, io_roots=roots),
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _strip_latent_upscaler(cmd: list[str]) -> list[str]:
    """Return argv with tela's optional second-stage flag removed."""
    out: list[str] = []
    i = 0
    while i < len(cmd):
        tok = str(cmd[i])
        if tok == "--latent-upscaler":
            i += 2
            continue
        if tok.startswith("--latent-upscaler="):
            i += 1
            continue
        out.append(tok)
        i += 1
    return out


def base_family_key(
    cmd: list[str],
    refs: list[dict[str, Any]],
    cfg: dict[str, Any],
    app: Any,
) -> str:
    """Family key with the one-pass / two-pass switch removed.

    A single-stage command has ``base_family == family``.  A two-stage command
    gets the same base key as its single-stage sibling, which lets the planner
    reuse the existing working set and a conservative peak estimate when only
    the other stage's baseline exists (instead of treating the stage toggle as
    a model-weight switch and forcing a disk calibration).
    """
    return family_key(_strip_latent_upscaler(cmd), refs, cfg, app)


def payload_descriptor(
    cmd: list[str],
    app: Any = None,
    io_roots: list[Path] | None = None,
) -> dict[str, Any]:
    """Describe this render's memory-relevant payload (shape, frames, media).

    This is deliberately independent of user file names: swapping in a new
    reference image/video of the same or smaller shape does not require a new
    calibration once a family baseline covers the envelope.
    """
    app = app if app is not None else _app()
    flags = set(_FAMILY_MEDIA_FLAGS) | {_FAMILY_AUDIO_FLAG} | set(_FAMILY_SHAPE_FLAGS)
    size: tuple[int, int] | None = None
    explicit_frames = 0
    duration = 0.0
    video_dims: tuple[int, int] | None = None
    video_frames = 0
    video_pixels = 0
    image_pixels = 0
    image_dims: tuple[int, int] | None = None
    audio_mode = ""

    for flag, raw in _iter_flag_values(cmd, flags):
        value = str(raw or "").strip().strip('"')
        if flag == "--size":
            m = re.match(r"^\s*(\d+)\s*[xX*]\s*(\d+)\s*$", value)
            if m:
                size = (int(m.group(1)), int(m.group(2)))
            continue
        if flag == "--frames":
            try:
                explicit_frames = max(0, int(float(value)))
            except (TypeError, ValueError):
                pass
            continue
        if flag == "--duration":
            try:
                duration = max(0.0, float(value))
            except (TypeError, ValueError):
                pass
            continue
        if flag == _FAMILY_AUDIO_FLAG:
            if _looks_like_path_value(value):
                audio_mode = "file"
            else:
                audio_mode = value.lower() or "auto"
            continue
        if not _looks_like_path_value(value):
            continue
        base, _suffix = _split_ephemeral_suffix(value)
        if base.lower().startswith("@ephemeral:") or base.startswith("@"):
            continue
        meta = _probe_media_meta(Path(base), app)
        if not isinstance(meta, dict) or not meta:
            continue
        try:
            w = int(meta.get("width") or 0)
            h = int(meta.get("height") or 0)
        except (TypeError, ValueError):
            w = h = 0
        if w <= 0 or h <= 0:
            continue
        kind = _media_kind_of_value(value)
        nf = 0
        try:
            nf = int(meta.get("nb_frames") or 0)
        except (TypeError, ValueError):
            nf = 0
        if nf <= 0:
            try:
                dur = float(meta.get("duration") or 0.0)
                fps = float(meta.get("fps") or 24.0)
                if dur > 0 and fps > 0:
                    nf = int(round(dur * fps))
            except (TypeError, ValueError):
                nf = 0
        is_video = kind == "video" or nf > 0 or float(meta.get("duration") or 0.0) > 0.0
        if is_video and nf > 0:
            if video_dims is None:
                video_dims = (w, h)
            video_frames = max(video_frames, nf)
            video_pixels = max(video_pixels, w * h * nf)
        else:
            image_pixels += w * h
            if image_dims is None:
                image_dims = (w, h)

    latent_spec = ""
    stage2 = False
    latent_values = [str(v) for _flag, v in _iter_flag_values(cmd, {"--latent-upscaler"})]
    if latent_values:
        latent_spec = latent_values[-1].strip().strip('"')
        stage2 = bool(latent_spec and latent_spec.lower() not in ("off", "none", "false", "0"))
    scale = 1.0
    if stage2:
        m = re.search(r"(?::|^)x(\d+(?:\.\d+)?)", latent_spec)
        if m:
            try:
                scale = max(1.0, float(m.group(1)))
            except (TypeError, ValueError):
                pass

    if explicit_frames > 0:
        frames_for_mem = max(explicit_frames, video_frames)
    elif video_frames > 0:
        frames_for_mem = video_frames
    elif duration > 0:
        frames_for_mem = max(1, int(round(duration * 24.0)))
    else:
        frames_for_mem = 1

    if size is not None:
        base_dims = size
    elif video_dims is not None:
        base_dims = video_dims
    elif image_dims is not None:
        base_dims = image_dims
    else:
        base_dims = (0, 0)
    w, h = base_dims
    base_pixels = w * h
    pixel_frames = max(base_pixels * frames_for_mem, video_pixels) if base_pixels > 0 else video_pixels
    complete = bool(base_pixels > 0 and frames_for_mem > 0)
    return {
        "v": PAYLOAD_VERSION,
        "width": int(w),
        "height": int(h),
        "frames": int(frames_for_mem),
        "pixel_frames": int(pixel_frames),
        "ref_pixels": int(image_pixels),
        "scale": round(scale, 4),
        "scaled_pixel_frames": int(round(pixel_frames * scale * scale)),
        "audio": audio_mode,
        "stage2": bool(stage2),
        "latent_spec": latent_spec,
        "complete": bool(complete),
    }


def _payload_stage2(payload: Any) -> bool:
    """Whether this payload includes tela's second (latent-upscaler) pass."""
    if not isinstance(payload, dict):
        return False
    explicit = payload.get("stage2")
    if isinstance(explicit, bool):
        return explicit
    try:
        return float(payload.get("scale") or 1.0) > 1.0001
    except (TypeError, ValueError):
        return False


def _payload_scale(payload: Any) -> float:
    if not isinstance(payload, dict):
        return 1.0
    try:
        return max(1.0, float(payload.get("scale") or 1.0))
    except (TypeError, ValueError):
        return 1.0


def _payload_summary(payload: Any) -> str:
    if not isinstance(payload, dict):
        return ""
    try:
        w = int(payload.get("width") or 0)
        h = int(payload.get("height") or 0)
        frames = int(payload.get("frames") or 0)
        pixels = int(payload.get("pixel_frames") or 0)
    except (TypeError, ValueError):
        return ""
    parts: list[str] = []
    if frames:
        parts.append(f"{frames}f")
    if w and h:
        parts.append(f"{w * h / 1_000_000:.2f}MP")
    if pixels:
        parts.append(f"像素帧 {pixels / 1_000_000:.0f}M")
    audio = str(payload.get("audio") or "")
    if audio:
        parts.append(f"audio={audio}")
    if _payload_stage2(payload):
        parts.append(f"二采×{_payload_scale(payload):g}")
    return " · ".join(parts)


def _payload_envelope(payloads: list[dict[str, Any]]) -> dict[str, Any]:
    env: dict[str, Any] = {"v": PAYLOAD_VERSION, "complete": True}
    valid = [p for p in payloads if isinstance(p, dict)]
    # Use the largest-payload sample as the representative shape; taking the max
    # width and max height independently would invent a shape that was never
    # measured (e.g. 1856x1056 instead of 1408x1056 / 1856x800).
    rep = max(valid, key=lambda p: int(p.get("pixel_frames") or 0)) if valid else {}
    env["width"] = int(rep.get("width") or 0)
    env["height"] = int(rep.get("height") or 0)
    for key in ("frames", "pixel_frames", "ref_pixels"):
        vals = []
        for p in valid:
            try:
                vals.append(int(p.get(key) or 0))
            except (TypeError, ValueError):
                pass
        env[key] = max(vals) if vals else 0
    scales = []
    for p in valid:
        try:
            scales.append(float(p.get("scale") or 0.0))
        except (TypeError, ValueError):
            pass
    env["scale"] = max(scales) if scales else 0.0
    env["stage2"] = any(_payload_stage2(p) for p in valid)
    return env


def _payload_excess(current: Any, baseline: Any) -> float | None:
    """Return the fractional payload excess if ``baseline`` covers ``current``.

    Coverage requires the same payload version and complete descriptors.
    Frames and pixel-frames may grow by 5%, reference-image pixels by 10%; the
    caller adds a proportional safety uplift for any excess.  ``None`` means the
    baseline is too small and the render must calibrate on disk first.
    """
    if not isinstance(current, dict) or not isinstance(baseline, dict):
        return None
    try:
        if int(current.get("v") or 0) != PAYLOAD_VERSION or int(baseline.get("v") or 0) != PAYLOAD_VERSION:
            return None
    except (TypeError, ValueError):
        return None
    if not current.get("complete") or not baseline.get("complete"):
        return None
    try:
        cf = int(current.get("frames") or 0)
        cb = int(baseline.get("frames") or 0)
        cpf = int(current.get("pixel_frames") or 0)
        cbp = int(baseline.get("pixel_frames") or 0)
        cr = int(current.get("ref_pixels") or 0)
        br = int(baseline.get("ref_pixels") or 0)
    except (TypeError, ValueError):
        return None
    if cf <= 0 or cb <= 0 or cpf <= 0 or cbp <= 0:
        return None
    if cf > cb * _FAMILY_FRAMES_TOLERANCE:
        return None
    if cpf > cbp * _FAMILY_PIXELS_TOLERANCE:
        return None
    if cr > br and (br <= 0 or cr > br * _FAMILY_REF_PIXELS_TOLERANCE):
        return None
    excess = max(
        0.0,
        cf / cb - 1.0,
        cpf / cbp - 1.0,
        (cr / br - 1.0) if br > 0 else 0.0,
    )
    return excess


def _stage2_factor(current: Any, baseline: Any) -> float:
    """Uplift when only a single-stage (or smaller-scale) baseline covers a two-stage run.

    Two-stage adds a latent-upscaler pass at ``scale`` (default 1.5x) and reuses
    the same DiT; measured overhead is 1.13x on a 0.1 MP clip and around
    1.3-1.4x on 1.5 MP workloads.  Use a conservative 1.8x (minimum +2 GiB) so
    the stage toggle does not force a disk recalibration; a real two-stage
    baseline is preferred and selected first when one exists.
    """
    if not _payload_stage2(current):
        return 1.0
    cs = _payload_scale(current)
    bs = _payload_scale(baseline)
    if _payload_stage2(baseline) and cs <= bs * _FAMILY_PIXELS_TOLERANCE:
        return 1.0
    factor = _STAGE2_UPLIFT
    if cs > 1.5:
        factor *= (cs / 1.5) ** 2
    return factor


def _family_baselines(
    history: dict[str, Any],
    family: str,
    *,
    exclude_sig: str = "",
) -> list[tuple[str, dict[str, Any]]]:
    if not family:
        return []
    out: list[tuple[str, dict[str, Any]]] = []
    for sig, entry in history.items():
        if sig == exclude_sig or not isinstance(entry, dict):
            continue
        if int(entry.get("signature_version") or 0) < SIGNATURE_VERSION:
            continue
        if str(entry.get("family") or "") != family:
            continue
        out.append((sig, entry))
    return out


def _stage_sibling_baselines(
    history: dict[str, Any],
    base_family: str,
    *,
    exclude_sig: str = "",
) -> list[tuple[str, dict[str, Any]]]:
    """Baselines for the same checkpoint/TE/LoRA/pipeline with one/two-pass folded.

    New entries store ``base_family`` explicitly.  Older single-stage entries
    (recorded before this field existed) have ``family == base_family`` because
    their command has no ``--latent-upscaler``; they are matched through the
    ``family`` comparison, so the single-stage -> two-stage switch works without
    a migration.
    """
    if not base_family:
        return []
    out: list[tuple[str, dict[str, Any]]] = []
    for sig, entry in history.items():
        if sig == exclude_sig or not isinstance(entry, dict):
            continue
        if int(entry.get("signature_version") or 0) < SIGNATURE_VERSION:
            continue
        if str(entry.get("family") or "") == base_family or str(entry.get("base_family") or "") == base_family:
            out.append((sig, entry))
    return out


def _select_baselines(
    candidates: list[tuple[str, dict[str, Any]]],
    payload: dict[str, Any],
    *,
    allow_stage_uplift: bool = False,
) -> dict[str, Any] | None:
    """Pick a conservative peak from covering baselines.

    Same-audio baselines are preferred; audio mismatch adds 1 GiB.  Payload
    excess inside the 5%/10% tolerance adds a 1.5x proportional uplift.  For
    stage-sibling matching, a same-stage baseline is preferred; if only a
    single-stage baseline covers a two-stage run, the stage uplift is applied.
    The worst adjusted estimate among the selected baselines is used.
    """
    if not candidates or not isinstance(payload, dict):
        return None
    current_stage = _payload_stage2(payload)
    current_scale = _payload_scale(payload)
    estimates: list[dict[str, Any]] = []
    for sig, entry in candidates:
        base_payload = entry.get("payload")
        excess = _payload_excess(payload, base_payload)
        if excess is None:
            continue
        peak = int(entry.get("private_ws_peak") or 0)
        commit_peak = int(entry.get("commit_peak") or 0)
        if peak <= 0:
            continue
        uplift_peak = int(math.ceil(peak * excess * _FAMILY_EXCESS_UPLIFT)) if excess > 0 else 0
        uplift_commit = int(math.ceil(commit_peak * excess * _FAMILY_EXCESS_UPLIFT)) if excess > 0 and commit_peak > 0 else 0
        adj_peak = peak + uplift_peak
        adj_commit = commit_peak + uplift_commit
        base_stage = _payload_stage2(base_payload)
        base_scale = _payload_scale(base_payload)
        stage_factor = _stage2_factor(payload, base_payload) if allow_stage_uplift else 1.0
        if stage_factor > 1.0:
            adj_peak = max(int(math.ceil(adj_peak * stage_factor)), adj_peak + _STAGE2_MIN_EXTRA)
            if adj_commit > 0:
                adj_commit = max(int(math.ceil(adj_commit * stage_factor)), adj_commit + _STAGE2_MIN_EXTRA)
        current_audio = str(payload.get("audio") or "")
        base_audio = str((base_payload or {}).get("audio") or "") if isinstance(base_payload, dict) else ""
        audio_diff = bool(current_audio and base_audio and current_audio != base_audio)
        estimates.append({
            "signature": sig,
            "peak": adj_peak,
            "commit_peak": adj_commit,
            "base_peak": peak,
            "base_commit_peak": commit_peak,
            "payload_excess": round(excess, 4),
            "audio_diff": audio_diff,
            "base_payload": base_payload,
            "base_stage2": base_stage,
            "base_scale": base_scale,
            "stage_factor": round(stage_factor, 4),
            "note": entry.get("note") or "",
        })
    if not estimates:
        return None
    stage_pool = estimates
    if allow_stage_uplift:
        if current_stage:
            same_stage = [
                x for x in estimates
                if x["base_stage2"] and current_scale <= x["base_scale"] * _FAMILY_PIXELS_TOLERANCE
            ]
        else:
            same_stage = [x for x in estimates if not x["base_stage2"]]
        if same_stage:
            stage_pool = same_stage
    same_audio = [x for x in stage_pool if not x["audio_diff"]]
    chosen = same_audio if same_audio else stage_pool
    audio_uplift = 0 if same_audio else _FAMILY_AUDIO_UPLIFT
    if audio_uplift:
        for item in chosen:
            item["peak"] += audio_uplift
            item["commit_peak"] += audio_uplift
    best = max(chosen, key=lambda x: (x["peak"], x["commit_peak"]))
    envelope = _payload_envelope([x.get("base_payload") for x in chosen if isinstance(x.get("base_payload"), dict)])
    return {
        "version": FAMILY_VERSION,
        "baselines": len(chosen),
        "same_family": len(candidates),
        "peak": int(best["peak"]),
        "commit_peak": int(max(x["commit_peak"] for x in chosen)),
        "base_peak": int(best["base_peak"]),
        "audio_uplift": bool(audio_uplift),
        "audio_diff_only": bool(not same_audio),
        "stage_uplift": bool(any(x["stage_factor"] > 1.0 for x in chosen)),
        "stage_factor": float(max(x["stage_factor"] for x in chosen)),
        "envelope": envelope,
        "envelope_summary": _payload_summary(envelope),
        "current_summary": _payload_summary(payload),
        "sources": [
            {
                "signature": x["signature"],
                "base_peak": int(x["base_peak"]),
                "peak": int(x["peak"]),
                "payload_excess": x["payload_excess"],
                "audio_diff": x["audio_diff"],
                "stage_factor": x["stage_factor"],
                "base_stage2": x["base_stage2"],
                "base_scale": x["base_scale"],
            }
            for x in chosen
        ],
    }


def choose_family_baseline(
    history: dict[str, Any],
    family: str,
    payload: dict[str, Any],
    *,
    exclude_sig: str = "",
) -> dict[str, Any] | None:
    candidates = _family_baselines(history, family, exclude_sig=exclude_sig)
    info = _select_baselines(candidates, payload, allow_stage_uplift=False)
    if info is not None:
        info["key"] = family
    return info


def choose_stage_sibling_baseline(
    history: dict[str, Any],
    base_family: str,
    payload: dict[str, Any],
    *,
    exclude_sig: str = "",
) -> dict[str, Any] | None:
    """Reuse a one-pass/two-pass sibling baseline for the same base weights."""
    candidates = _stage_sibling_baselines(history, base_family, exclude_sig=exclude_sig)
    info = _select_baselines(candidates, payload, allow_stage_uplift=True)
    if info is not None:
        info["key"] = base_family
    return info


def command_signature(
    cmd: list[str],
    refs: list[dict[str, Any]],
    cfg: dict[str, Any],
    app: Any,
) -> str:
    exe = _exe_identity(cmd)
    roots = _tela_io_roots(app)
    payload = {
        "v": SIGNATURE_VERSION,
        "exe": exe,
        "models": _model_identities(refs),
        "argv": _normalized_command(cmd, app=app, io_roots=roots),
    }
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


# ---------------------------------------------------------------------------
# History and planner
# ---------------------------------------------------------------------------


def _apply_history_migrations(hist: dict[str, Any]) -> int:
    """Re-key baselines whose legacy signature included per-run scratch names.

    The optional mappings file is written when a signature-version upgrade can
    be tied to concrete commands (e.g. the older swap baselines whose only
    varying token was the per-run guide video name).  Applying a mapping merges
    the old measurement into the canonical key and drops the legacy entry, so
    the operation is idempotent.
    """
    data = _read_json(MIGRATIONS_FILE, {})
    if not isinstance(data, dict):
        return 0
    try:
        if int(data.get("version") or 0) != SIGNATURE_VERSION:
            return 0
    except (TypeError, ValueError):
        return 0
    mappings = data.get("mappings")
    if not isinstance(mappings, dict):
        return 0
    applied = 0
    for old_sig, spec in mappings.items():
        if not isinstance(spec, dict):
            continue
        new_sig = str(spec.get("new_signature") or "").strip()
        old = hist.get(old_sig)
        if not new_sig or not isinstance(old, dict) or old_sig == new_sig:
            continue
        target = hist.get(new_sig) if isinstance(hist.get(new_sig), dict) else {}
        hist[new_sig] = {
            "signature": new_sig,
            "signature_version": SIGNATURE_VERSION,
            "private_ws_peak": max(int(old.get("private_ws_peak") or 0), int(target.get("private_ws_peak") or 0)),
            "ws_peak": max(int(old.get("ws_peak") or 0), int(target.get("ws_peak") or 0)),
            "shared_ws_peak": max(int(old.get("shared_ws_peak") or 0), int(target.get("shared_ws_peak") or 0)),
            "commit_peak": max(int(old.get("commit_peak") or 0), int(target.get("commit_peak") or 0)),
            "samples": int(old.get("samples") or 0) + int(target.get("samples") or 0),
            "observations": int(old.get("observations") or 0) + int(target.get("observations") or 0),
            "updated_at": max(float(old.get("updated_at") or 0), float(target.get("updated_at") or 0)),
            "models": old.get("models") or target.get("models") or [],
            "note": old.get("note") or target.get("note") or "",
            "migrated_from": old_sig,
            "migrated_at": time.time(),
        }
        hist.pop(old_sig, None)
        applied += 1
    return applied


def _apply_history_enrichment(hist: dict[str, Any]) -> int:
    """Attach family/payload metadata to historical exact-match baselines.

    The optional ``ram-weights-enrichment.json`` file maps existing v2
    signatures (collected before family metadata existed) to their measured
    family key and payload descriptor.  It is local migration data: it never
    creates peaks, only describes what an existing baseline measured, and it is
    applied idempotently.  Entries without metadata keep working through exact
    signature matches.
    """
    data = _read_json(ENRICHMENT_FILE, {})
    if not isinstance(data, dict):
        return 0
    try:
        if int(data.get("family_version") or 0) != FAMILY_VERSION:
            return 0
    except (TypeError, ValueError):
        return 0
    entries = data.get("entries")
    if not isinstance(entries, dict):
        return 0
    applied = 0
    for sig, spec in entries.items():
        current = hist.get(sig)
        if not isinstance(current, dict) or not isinstance(spec, dict):
            continue
        entry_applied = False
        family = str(spec.get("family") or "").strip()
        if family and not str(current.get("family") or ""):
            current["family"] = family
            current["family_version"] = FAMILY_VERSION
            entry_applied = True
        payload = spec.get("payload")
        if isinstance(payload, dict) and isinstance(payload.get("v"), int) and payload.get("v") == PAYLOAD_VERSION:
            if not isinstance(current.get("payload"), dict):
                current["payload"] = dict(payload)
                current["payload_version"] = PAYLOAD_VERSION
                entry_applied = True
        if entry_applied:
            applied += 1
    return applied


def _load_history() -> dict[str, Any]:
    global _HISTORY_CACHE
    with _IO_LOCK:
        if _HISTORY_CACHE is None:
            data = _read_json(HISTORY_FILE, {})
            hist = data if isinstance(data, dict) else {}
            migrated = _apply_history_migrations(hist)
            enriched = _apply_history_enrichment(hist)
            _HISTORY_CACHE = hist
            if migrated or enriched:
                try:
                    if migrated:
                        backup = HISTORY_FILE.with_name(HISTORY_FILE.stem + ".pre-migration.json")
                        if HISTORY_FILE.is_file() and not backup.exists():
                            shutil.copy2(HISTORY_FILE, backup)
                    if enriched:
                        backup2 = HISTORY_FILE.with_name(HISTORY_FILE.stem + ".pre-enrichment.json")
                        if HISTORY_FILE.is_file() and not backup2.exists():
                            shutil.copy2(HISTORY_FILE, backup2)
                except OSError:
                    pass
                _save_history()
                try:
                    if migrated:
                        _log(f"已迁移 {migrated} 条旧版 RAM 基线（临时文件名不再参与配置键）")
                    if enriched:
                        _log(f"已补充 {enriched} 条历史基线的同模型族/负载元数据")
                except Exception:
                    pass
        return _HISTORY_CACHE


def _save_history() -> None:
    if _HISTORY_CACHE is not None:
        _atomic_json(HISTORY_FILE, _HISTORY_CACHE)


def record_measurement(
    signature: str,
    peak: dict[str, int],
    models: list[dict[str, Any]],
    note: str = "",
    *,
    family: str = "",
    base_family: str = "",
    payload: dict[str, Any] | None = None,
) -> None:
    if not signature or not peak or int(peak.get("samples") or 0) <= 0:
        return
    hist = _load_history()
    old = hist.get(signature) if isinstance(hist.get(signature), dict) else {}
    entry = {
        "signature": signature,
        "signature_version": SIGNATURE_VERSION,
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
    family = str(family or old.get("family") or "").strip()
    if family:
        entry["family"] = family
        entry["family_version"] = FAMILY_VERSION
    base_family = str(base_family or old.get("base_family") or "").strip()
    if base_family:
        entry["base_family"] = base_family
    payload_obj = payload if isinstance(payload, dict) else old.get("payload")
    if isinstance(payload_obj, dict) and payload_obj:
        entry["payload"] = payload_obj
        entry["payload_version"] = PAYLOAD_VERSION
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
        "preferred_mode": "both",
    }
    if not history_entry:
        diag["reason"] = (
            "该命令配置还没有原生进程内存基线，本次先走磁盘轨校准并记录；"
            "下次相同配置或同模型族包络内的负载会自动尝试装载"
        )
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
    preference = _cfg_plan_name(cfg)
    preferred_mode = "both" if preference in ("auto", "both") else preference
    commit_headroom = max(2 * _GIB, reserve // 2)
    diag.update({
        "preferred_mode": preferred_mode,
        "peak": peak,
        "reserve": reserve,
        "reserve_source": reserve_source,
        "available": host_available,
        "releasable": release_bytes,
        "commit_available": commit_free,
        "commit_peak": commit_peak,
        "commit_headroom": commit_headroom,
        "provider_kind": provider_kind,
    })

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
        loaded = bool(
            current_state
            and current_kind == provider_kind
            and _state_matches_files(current_state, files)
        )
        reserve_eff = reserve
        loaded_reuse = False
        if loaded and host_available >= 0 and host_available < peak + reserve:
            relaxed_floor = max(_MIN_RESERVE, reserve - _LOADED_REUSE_TOLERANCE)
            if host_available - peak >= relaxed_floor:
                reserve_eff = int(host_available - peak)
                loaded_reuse = True
        cand = {
            "mode": mode,
            "volume_bytes": vol,
            "files": [f.get("name") for f in files],
            "peak": peak,
            "reserve": reserve_eff,
            "loaded": loaded,
            "loaded_reuse": loaded_reuse,
            "available": host_available if provider_kind == "existing" else available_for_plan,
        }
        if provider_kind == "existing":
            required = peak + reserve_eff
        else:
            required = vol + peak + reserve_eff
        cand["required"] = required
        cand["shortfall"] = max(0, required - int(cand["available"]))
        commit_required = (commit_peak + commit_headroom) if commit_peak > 0 else 0
        cand["commit_available"] = commit_free
        cand["commit_peak"] = commit_peak
        cand["commit_headroom"] = commit_headroom
        cand["commit_required"] = commit_required
        cand["commit_shortfall"] = max(0, commit_required - commit_free) if commit_free > 0 else 0
        if host_available < 0:
            cand["why"] = "主机内存探测失败"
            diag["candidates"].append(cand)
            continue
        if provider_kind == "existing":
            phys_need = peak + reserve_eff
            if host_available < phys_need:
                cand["why"] = f"可用 {host_available/_GIB:.1f} GiB < 峰值 {peak/_GIB:.1f} + 保留 {reserve_eff/_GIB:.1f}"
                diag["candidates"].append(cand)
                continue
            if provider_free_bytes is not None:
                free_eff = int(provider_free_bytes)
                if current_state and current_state.get("provider_kind") == "existing":
                    free_eff += sum(int(f.get("size") or 0) for f in (current_state.get("files") or []))
                cand["provider_free"] = free_eff
                if free_eff < vol:
                    cand["why"] = f"现有 RAM 盘可用空间不足：{free_eff/_GIB:.1f} < {vol/_GIB:.1f} GiB"
                    diag["candidates"].append(cand)
                    continue
        else:
            phys_need = vol + peak + reserve_eff
            if available_for_plan < phys_need:
                cand["why"] = (
                    f"可用 {available_for_plan/_GIB:.1f} GiB（释放 {release_bytes/_GIB:.1f}）"
                    f" < RAM 卷 {vol/_GIB:.1f} + 峰值 {peak/_GIB:.1f} + 保留 {reserve_eff/_GIB:.1f}"
                )
                diag["candidates"].append(cand)
                continue
        if commit_free > 0 and commit_peak > 0 and commit_free < commit_peak + commit_headroom:
            cand["why"] = (
                f"Commit 余量不足：Commit 可用 {commit_free/_GIB:.1f} GiB"
                f" < 提交峰值 {commit_peak/_GIB:.1f} + 安全余量 {commit_headroom/_GIB:.1f} GiB"
                f"（差 {max(0, commit_required - commit_free)/_GIB:.1f} GiB）"
            )
            diag["candidates"].append(cand)
            continue
        plan = Plan(
            mode=mode,
            files=files,
            volume_bytes=vol,
            measured_peak=peak,
            commit_peak=commit_peak,
            reserve_bytes=reserve_eff,
            reason="ok",
            # For an already-mounted managed workspace the volume is part of
            # host_available's opposite side: compare vol+peak+reserve against
            # available_for_plan (host_available + current volume), then show
            # the post-reuse free memory in available_after.
            available_before=(
                available_for_plan
                if provider_kind == "managed" and loaded
                else host_available
            ),
            available_after=available_for_plan - vol if provider_kind == "managed" else host_available,
            provider_kind=provider_kind,
        )
        diag["mode"] = mode
        diag["reason"] = "healthy"
        diag["loaded_reuse"] = loaded_reuse
        diag["reserve_effective"] = reserve_eff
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
        # OSFMount can reject the normal dismount and then take ~35 s for the
        # forced dismount; a 20 s client timeout used to make a successful
        # release look like "连接管理员助手失败：timed out".
        sock.settimeout({"mount": 190, "unmount": 150}.get(op, 20))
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


def _state_matches_files(state: dict[str, Any] | None, files: list[dict[str, Any]]) -> bool:
    """True when ``state`` already holds exactly these staged source files.

    Does not touch the provider; callers that also need the volume/root to be
    present combine this with ``provider.status()`` (see ``_current_matching``).
    """
    if not isinstance(state, dict) or not isinstance(files, list):
        return False
    if str(state.get("provider_kind") or "") not in ("managed", "existing"):
        return False
    sfiles = state.get("files") if isinstance(state.get("files"), list) else []
    if len(sfiles) != len(files):
        return False
    by_role = {str(f.get("role")): f for f in sfiles}
    for want in files:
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
    return _state_matches_files(state, plan.files)


def _stage_files(plan: Plan, provider: Provider, tasks: Any, is_cancelled: Callable[[], bool] | None = None) -> dict[str, Any]:
    """Materialize the working set under the provider's staging subdirectory."""
    st = provider.mount(plan.volume_bytes)
    try:
        return _stage_files_after_mount(plan, provider, tasks, st, is_cancelled)
    except BaseException:
        # A mounted RAM volume reserves its full size in RAM.  Never leave it
        # behind when staging fails before a state file exists (for example
        # the staging directory cannot be created because of integrity labels).
        try:
            provider.unmount()
            _log("stage failed after mount; RAM volume unmounted")
        except Exception as exc:
            _log(f"stage failed after mount; unmount failed: {exc}")
        raise


def _stage_files_after_mount(
    plan: Plan, provider: Provider, tasks: Any, st: ProviderStatus,
    is_cancelled: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    if not st.available or not st.root:
        raise ProviderError(st.error or "RAM 盘不可用")
    stage_dir = Path(st.root) / _STAGE_SUBDIR
    try:
        stage_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ProviderError(
            f"无法创建 RAM 盘工作目录：{exc}"
            "（RAM 卷带 Medium 完整性标签；若 Studio 以 Low 完整性运行会被拒绝写入，"
            "请从资源管理器启动 Studio，或运行 scripts\\fix-integrity.ps1 -Apply）"
        ) from exc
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
                 should_measure: bool, reason: str = "",
                 family: str = "", base_family: str = "",
                 payload: dict[str, Any] | None = None) -> None:
        self.cmd = cmd
        self.state = state
        self.plan = plan
        self.diag = diag
        self.signature = signature
        self.refs = refs
        self.should_measure = should_measure
        self.reason = reason
        self.family = family
        self.base_family = base_family
        self.payload = payload or {}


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
    family = family_key(cmd, refs, cfg, app)
    base_family = base_family_key(cmd, refs, cfg, app)
    payload = payload_descriptor(cmd, app=app)
    history = _load_history()
    entry = history.get(signature) if isinstance(history.get(signature), dict) else None
    current = _state_load()
    provider = provider_for(cfg)
    pstatus = provider.status()
    other_current = sum(
        1 for key, item in history.items()
        if key != signature and isinstance(item, dict)
        and int(item.get("signature_version") or 0) >= SIGNATURE_VERSION
    )
    legacy_total = sum(
        1 for key, item in history.items()
        if not (isinstance(item, dict) and int(item.get("signature_version") or 0) >= SIGNATURE_VERSION)
    )
    all_family = _family_baselines(history, family, exclude_sig=signature)
    family_total = len(all_family)
    same_family_env = _payload_envelope([
        e.get("payload") for _sig, e in all_family if isinstance(e.get("payload"), dict)
    ])
    all_siblings = _stage_sibling_baselines(history, base_family, exclude_sig=signature)
    sibling_total = len(all_siblings)
    sibling_env = _payload_envelope([
        e.get("payload") for _sig, e in all_siblings if isinstance(e.get("payload"), dict)
    ])
    family_info: dict[str, Any] | None = None
    match = "exact" if entry is not None else "none"
    if entry is None:
        family_info = choose_family_baseline(history, family, payload, exclude_sig=signature)
        if family_info is not None:
            match = "family"
        else:
            # Switching one-pass <-> two-pass (--latent-upscaler) does not
            # change the staged weights.  Reuse the sibling-stage baseline
            # (with a conservative uplift when adding the second pass) instead
            # of treating the toggle as a model-family switch.
            family_info = choose_stage_sibling_baseline(
                history, base_family, payload, exclude_sig=signature,
            )
            if family_info is not None:
                match = "stage"
    plan_entry: dict[str, Any] | None = entry
    if plan_entry is None and family_info is not None:
        plan_entry = {
            "private_ws_peak": int(family_info.get("peak") or 0),
            "commit_peak": int(family_info.get("commit_peak") or 0),
            "family": family,
            "payload": family_info.get("envelope") or {},
        }
    diag: dict[str, Any] = {
        "provider": pstatus.as_dict(),
        "history": bool(entry) or bool(family_info),
        "calibration": entry is None and bool(refs),
        "match": match,
        "base_family": base_family,
        "payload": payload,
        "payload_summary": _payload_summary(payload),
        "family": {
            "key": family,
            "base_family": base_family,
            "version": FAMILY_VERSION,
            "match": match,
            "same_family": family_total,
            "same_base_family": sibling_total,
            "baselines": int(family_info.get("baselines") or 0) if family_info else 0,
            "peak": int(family_info.get("peak") or 0) if family_info else 0,
            "commit_peak": int(family_info.get("commit_peak") or 0) if family_info else 0,
            "audio_uplift": bool(family_info.get("audio_uplift")) if family_info else False,
            "stage_uplift": bool(family_info.get("stage_uplift")) if family_info else False,
            "stage_factor": float(family_info.get("stage_factor") or 1.0) if family_info else 1.0,
            "envelope": (
                family_info.get("envelope") if family_info
                else (sibling_env if sibling_total else same_family_env)
            ),
            "envelope_summary": (
                family_info.get("envelope_summary") if family_info
                else _payload_summary(sibling_env if sibling_total else same_family_env)
            ),
            "current_summary": _payload_summary(payload),
            "sources": family_info.get("sources") if family_info else [],
            "reason": "",
        },
        "other_current": other_current,
        "legacy_total": legacy_total,
        "refs": [
            {"role": r.get("role"), "name": r.get("name"), "spec": r.get("spec"), "size": r.get("size")}
            for r in refs
        ],
    }

    def _make(
        cmd_out: list[str],
        state: dict[str, Any] | None,
        plan: Plan | None,
        should_measure: bool,
        reason: str = "",
    ) -> Prepared:
        return Prepared(
            cmd_out, state, plan, diag, signature, refs, should_measure, reason,
            family=family, base_family=base_family, payload=payload,
        )

    if not pstatus.available:
        _release_for_disk(cfg)
        reason = pstatus.error or "RAM 盘 provider 未就绪，使用磁盘轨并记录基线"
        diag["family"]["reason"] = reason
        return _make(list(cmd), current, None, True, reason=reason)
    host = probe_host_memory()
    plan, pdiag = choose_plan(
        cfg, cmd, refs, env,
        history_entry=plan_entry,
        host=host,
        current_state=current,
        provider_kind=provider.kind,
        provider_free_bytes=pstatus.free_bytes,
    )
    if plan is None:
        extras: list[str] = []
        if other_current:
            extras.append(f"已有 {other_current} 组其他配置的可用基线")
        if legacy_total:
            extras.append(f"旧版基线 {legacy_total} 组不再参与匹配")
        reason = str(pdiag.get("reason") or "")
        if family_info is not None:
            if match == "stage":
                reason = (
                    f"同权重族已有 {int(family_info.get('baselines') or 0)} 组跨一采/二采基线，"
                    f"但本次未通过内存/Commit 门控（{reason}）；先磁盘校准本配置"
                )
            else:
                reason = (
                    f"同模型族已有 {int(family_info.get('baselines') or 0)} 组覆盖本次负载的基线，"
                    f"但本次未通过内存/Commit 门控（{reason}）；先磁盘校准本配置"
                )
        elif sibling_total > 0:
            reason = (
                f"同权重族已有 {sibling_total} 组一采/二采基线，但本次负载超出已校准包络"
                f"（本次 {_payload_summary(payload)}；同权重族已覆盖 {_payload_summary(sibling_env)}）；"
                "先磁盘校准并记录，下次同权重族包络内负载可复用"
            )
        elif family_total > 0:
            reason = (
                f"同模型族已有 {family_total} 组基线，但本次负载超出已校准包络"
                f"（本次 {_payload_summary(payload)}；同族已覆盖 {_payload_summary(same_family_env)}）；"
                "先磁盘校准并记录，下次同族包络内负载可复用"
            )
        if extras:
            reason = f"{reason}（{'；'.join(extras)}）"
        pdiag = dict(pdiag)
        pdiag["reason"] = reason
        diag["family"]["reason"] = reason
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
        return _make(list(cmd), None, None, True, reason=str(pdiag.get("reason") or ""))

    # If the same set is already present and valid, just reuse it.
    current_ok = _current_matching(current, plan, provider)
    if current_ok:
        mapping = {str(f.get("role")): str(f.get("ram_path")) for f in (current or {}).get("files", [])}
        return _make(_rewrite_render_command(cmd, mapping), current, plan, True)

    # Replace/clear the old working set.
    if current:
        ok, why = _release_state(current, cfg)
        if not ok:
            # A busy unmount means another render/process still owns it.  Do
            # not reuse and do not stage a second disk.
            reason = f"旧 RAM 工作集无法释放：{why}"
            diag["family"]["reason"] = reason
            return _make(list(cmd), current, None, True, reason=reason)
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
        reason = f"RAM 盘装载失败，回退磁盘：{exc}"
        diag["family"]["reason"] = reason
        return _make(list(cmd), None, None, True, reason=reason)

    # Re-check memory after the volume is actually reserved.  This catches
    # other applications taking memory between planning and staging.
    host2 = probe_host_memory()
    need = int(plan.measured_peak) + int(plan.reserve_bytes)
    if host2.available_bytes < need:
        _release_state(state, cfg)
        diag["post_mount_available"] = host2.available_bytes
        reason = (
            f"装载后可用内存偏低：{host2.available_bytes/_GIB:.1f} GiB"
            f" < 峰值+保留 {need/_GIB:.1f} GiB，已回退磁盘"
        )
        diag["family"]["reason"] = reason
        return _make(list(cmd), None, None, True, reason=reason)
    mapping = {str(f.get("role")): str(f.get("ram_path")) for f in state.get("files", [])}
    if not mapping:
        _release_state(state, cfg)
        reason = "没有可用的 RAM 映射"
        diag["family"]["reason"] = reason
        return _make(list(cmd), None, None, True, reason=reason)
    for role, ram in mapping.items():
        if not Path(ram).is_file():
            _release_state(state, cfg)
            reason = f"RAM 文件不存在：{ram}"
            diag["family"]["reason"] = reason
            return _make(list(cmd), None, None, True, reason=reason)
    return _make(_rewrite_render_command(cmd, mapping), state, plan, True)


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
    global _LAST_DECISION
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
            _LAST_DECISION = {
                "at": time.time(),
                "mode": "disabled",
                "state": "disabled",
                "why": "RAM 权重缓存已关闭；后续任务使用官方原生 CLI 的磁盘路径",
            }
            return {"ok": True, "message": "已关闭 RAM 权重缓存；后续任务使用官方原生 CLI 的磁盘路径。"}


def unload_working_set() -> dict[str, Any]:
    global _LAST_DECISION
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
        _LAST_DECISION = {
            "at": time.time(),
            "mode": "unloaded",
            "state": "unloaded",
            "why": "RAM 工作集已手动卸载；下次相同配置会重新装载",
        }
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
    history_current = 0
    history_legacy = 0
    history_families: set[str] = set()
    history_exact_only = 0
    for item in history.values():
        if isinstance(item, dict) and int(item.get("signature_version") or 0) >= SIGNATURE_VERSION:
            history_current += 1
            family = str(item.get("family") or "").strip()
            if family:
                history_families.add(family)
            else:
                history_exact_only += 1
        else:
            history_legacy += 1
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
                "signature_version": int(e.get("signature_version") or 0),
                "family": str(e.get("family") or ""),
                "payload": e.get("payload") if isinstance(e.get("payload"), dict) else None,
                "payload_summary": _payload_summary(e.get("payload")),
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
        "history_current": history_current,
        "history_legacy": history_legacy,
        "history_families": len(history_families),
        "history_exact_only": history_exact_only,
        "signature_version": SIGNATURE_VERSION,
        "family_version": FAMILY_VERSION,
        "payload_version": PAYLOAD_VERSION,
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


def _provider_available(prep: "Prepared | None") -> tuple[bool, str]:
    if prep is None:
        return True, ""
    prov = (prep.diag or {}).get("provider")
    if isinstance(prov, dict):
        return bool(prov.get("available")), str(prov.get("error") or "")
    return True, ""


def _memory_decision(prep: "Prepared | None") -> dict[str, Any]:
    """Structured memory numbers for the status panel."""
    d = (prep.diag if prep is not None else {}) or {}
    cands = [c for c in (d.get("candidates") or []) if isinstance(c, dict)]
    host = d.get("host") or {}
    memory: dict[str, Any] = {
        "preferred_mode": d.get("preferred_mode") or "",
        "available": int(d.get("available") or host.get("available") or 0),
        "releasable": int(d.get("releasable") or 0),
        "peak": int(d.get("peak") or 0),
        "reserve": int(d.get("reserve") or 0),
        "commit_available": int(d.get("commit_available") or host.get("commit_available") or 0),
        "commit_peak": int(d.get("commit_peak") or 0),
        "commit_headroom": int(d.get("commit_headroom") or 0),
        "rejected": [],
    }
    if prep is not None and prep.plan is not None:
        pl = prep.plan
        memory.update({
            "mode": pl.mode,
            "provider_kind": pl.provider_kind,
            "volume": int(pl.volume_bytes),
            "peak": int(pl.measured_peak),
            "reserve": int(pl.reserve_bytes),
            "available": int(pl.available_before),
            "available_after": int(pl.available_after),
            "required": int(
                pl.measured_peak + pl.reserve_bytes
                + (pl.volume_bytes if pl.provider_kind == "managed" else 0)
            ),
            "shortfall": 0,
        })
    elif cands:
        pref = memory["preferred_mode"]
        main = next((c for c in cands if c.get("mode") == pref), cands[0])
        memory.update({
            "mode": main.get("mode"),
            "provider_kind": d.get("provider_kind") or "",
            "volume": int(main.get("volume_bytes") or 0),
            "peak": int(main.get("peak") or 0),
            "reserve": int(main.get("reserve") or 0),
            "available": int(main.get("available") or 0),
            "required": int(main.get("required") or 0),
            "shortfall": int(main.get("shortfall") or 0),
            "commit_required": int(main.get("commit_required") or 0),
            "commit_shortfall": int(main.get("commit_shortfall") or 0),
            "provider_free": main.get("provider_free"),
        })
    chosen_mode = prep.plan.mode if (prep is not None and prep.plan is not None) else None
    for c in cands:
        why = str(c.get("why") or "").strip()
        if not why or c.get("mode") == chosen_mode:
            continue
        memory["rejected"].append({
            "mode": c.get("mode"),
            "why": why,
            "volume": int(c.get("volume_bytes") or 0),
            "peak": int(c.get("peak") or 0),
            "reserve": int(c.get("reserve") or 0),
            "available": int(c.get("available") or 0),
            "required": int(c.get("required") or 0),
            "shortfall": int(c.get("shortfall") or 0),
            "commit_available": int(c.get("commit_available") or 0),
            "commit_required": int(c.get("commit_required") or 0),
            "commit_shortfall": int(c.get("commit_shortfall") or 0),
        })
    return memory


def _classify_disk_state(prep: "Prepared | None") -> str:
    if prep is None:
        return "pre_start_error"
    d = prep.diag or {}
    if not d.get("refs"):
        return "not_applicable"
    prov = d.get("provider")
    if isinstance(prov, dict) and prov.get("available") is False:
        return "provider_unavailable"
    if d.get("calibration"):
        return "calibrating"
    if d.get("stage_error"):
        return "stage_failed"
    if d.get("post_mount_available") is not None:
        return "post_mount_low_memory"
    reason = str(prep.reason or "")
    if "无法释放" in reason or "没有可用的 RAM 映射" in reason or "RAM 文件不存在" in reason:
        return "stage_failed"
    cands = [c for c in (d.get("candidates") or []) if isinstance(c, dict)]
    if cands and all("Commit" in str(c.get("why") or "") for c in cands):
        return "commit_short"
    return "not_fit"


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
        if prep is not None:
            _LAST_ERROR = ""
        model_refs = prep.refs if prep else []
        if prep and prep.plan:
            mapped_names = ", ".join(
                f"{f.get('role')}={f.get('name')}" for f in prep.plan.files
            )
            prov_ok, prov_err = _provider_available(prep)
            d = prep.diag or {}
            match = str(d.get("match") or "exact")
            family = d.get("family") if isinstance(d.get("family"), dict) else {}
            if match == "family":
                why = (
                    f"沿用同模型族 {int(family.get('baselines') or 0)} 组基线"
                    f"（保守峰值 {prep.plan.measured_peak/_GIB:.2f} GiB；"
                    f"同族包络 {family.get('envelope_summary') or '-'}；"
                    f"本次负载 {family.get('current_summary') or '-'}）"
                )
                if family.get("audio_uplift"):
                    why += "；含跨音频模式安全余量 1 GiB"
            elif match == "stage":
                why = (
                    f"沿用同权重族跨一采/二采基线 {int(family.get('baselines') or 0)} 组"
                    f"（保守峰值 {prep.plan.measured_peak/_GIB:.2f} GiB；"
                    f"包络 {family.get('envelope_summary') or '-'}；"
                    f"本次负载 {family.get('current_summary') or '-'}）"
                )
                if family.get("stage_uplift"):
                    why += f"；含二采安全余量 ×{float(family.get('stage_factor') or 1.0):g}"
                if family.get("audio_uplift"):
                    why += "；含跨音频模式安全余量 1 GiB"
            elif match == "exact":
                why = "命中同配置精确基线"
            else:
                why = "used"
            loaded_reuse = bool(d.get("loaded_reuse"))
            reserve_eff = int(d.get("reserve_effective") or prep.plan.reserve_bytes)
            if loaded_reuse:
                why += f"；复用已装载工作集（保留量收紧至 {reserve_eff/_GIB:.2f} GiB）"
            _LAST_DECISION = {
                "at": time.time(),
                "mode": prep.plan.mode,
                "state": "ram_running",
                "volume_bytes": prep.plan.volume_bytes,
                "measured_peak": prep.plan.measured_peak,
                "reserve_bytes": prep.plan.reserve_bytes,
                "reserve_effective": reserve_eff,
                "loaded_reuse": loaded_reuse,
                "files": [f.get("name") for f in prep.plan.files],
                "mapped": mapped_names,
                "why": why,
                "match": match,
                "base_family": d.get("base_family") or "",
                "family": family,
                "payload": prep.payload,
                "payload_summary": _payload_summary(prep.payload),
                "preferred_mode": (prep.diag or {}).get("preferred_mode") or prep.plan.mode,
                "memory": _memory_decision(prep),
                "provider_available": prov_ok,
            }
            match_label = (
                f"同模型族基线（{int(family.get('baselines') or 0)} 组）"
                if match == "family"
                else (
                    f"同权重族跨阶段基线（{int(family.get('baselines') or 0)} 组）"
                    if match == "stage"
                    else ("同配置基线" if match == "exact" else "基线")
                )
            )
            _log_decision(
                manager,
                f"本次 DiT/TE 使用 RAM 盘：{prep.plan.mode}，卷 {prep.plan.volume_bytes/_GIB:.1f} GiB，"
                f"实测主机峰值 {prep.plan.measured_peak/_GIB:.1f} GiB，保留 {prep.plan.reserve_bytes/_GIB:.1f} GiB"
                + f"；匹配：{match_label}"
                + (f"；{mapped_names}" if mapped_names else ""),
            )
            if not prov_ok and prov_err:
                _log(f"provider warning after selection: {prov_err}")
        else:
            why = (prep.reason if prep else _LAST_ERROR) or "未满足 RAM 轨条件"
            calibrating = bool(prep and prep.plan is None and prep.diag.get("calibration"))
            prov_ok, prov_err = _provider_available(prep)
            decision: dict[str, Any] = {
                "at": time.time(),
                "mode": "calibrate" if calibrating else "disk",
                "state": _classify_disk_state(prep),
                "why": why,
                "calibration": calibrating,
                "provider_available": prov_ok,
            }
            if prep is not None:
                d = prep.diag or {}
                decision["match"] = str(d.get("match") or "none")
                decision["base_family"] = d.get("base_family") or ""
                decision["family"] = d.get("family") if isinstance(d.get("family"), dict) else {}
                decision["payload"] = prep.payload
                decision["payload_summary"] = _payload_summary(prep.payload)
                decision["preferred_mode"] = d.get("preferred_mode") or ""
                decision["memory"] = _memory_decision(prep)
                if d.get("candidates"):
                    decision["candidates"] = d.get("candidates")
                if calibrating:
                    decision["baseline"] = {
                        "signature": prep.signature,
                        "signature_version": SIGNATURE_VERSION,
                        "recorded": False,
                        "other_current": int(d.get("other_current") or 0),
                        "legacy_total": int(d.get("legacy_total") or 0),
                    }
            if prov_err:
                decision["provider_error"] = prov_err
            _LAST_DECISION = decision
            if calibrating:
                fam = decision.get("family") or {}
                if decision.get("match") == "stage":
                    tag = "同权重族跨阶段基线未通过内存/Commit 门控"
                elif decision.get("match") == "family":
                    tag = "同族基线未通过内存/Commit 门控"
                elif int(fam.get("same_base_family") or 0) > 0:
                    tag = "新负载超出同权重族已校准包络"
                elif int(fam.get("same_family") or 0) > 0:
                    tag = "新负载超出同族已校准包络"
                else:
                    tag = "新配置校准"
                _log_decision(manager, f"本次使用磁盘轨（{tag}）：{why}")
            else:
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
        if rc != 0:
            cancelled = bool(getattr(manager, "cancel_flag", False))
            if prep is not None and prep.plan is not None:
                state = "ram_failed"
                _log_decision(
                    manager,
                    f"RAM 权重已装载，但 tela 渲染{'被取消' if cancelled else '失败'}（exit {rc}）；基线未更新",
                )
            elif prep is not None and prep.diag.get("calibration"):
                state = "calibration_failed"
                if cancelled:
                    _log_decision(manager, f"校准渲染被取消（exit {rc}），未记录基线；下次同配置仍需校准")
                else:
                    _log_decision(manager, f"校准渲染失败（exit {rc}），未记录基线；下次同配置仍需校准")
            elif prep is None:
                state = "pre_start_error"
            else:
                state = str(_LAST_DECISION.get("state") or "disk_failed")
            _LAST_DECISION = {
                **_LAST_DECISION,
                "state": state,
                "ok": False,
                "exit_code": int(rc),
                "cancelled": bool(cancelled),
                "finished_at": time.time(),
                "recorded": False,
            }
            return rc
        recorded = False
        if prep and sig and model_refs and peak.get("samples", 0) > 0:
            try:
                note = "ram" if (prep.plan is not None) else "disk"
                record_measurement(
                    sig, peak, model_refs, note,
                    family=prep.family, base_family=prep.base_family, payload=prep.payload,
                )
                _log_decision(
                    manager,
                    f"已记录原生内存基线：私有工作集峰值 {peak['private_ws_peak']/_GIB:.2f} GiB，"
                    f"提交峰值 {peak['commit_peak']/_GIB:.2f} GiB（{note}，{peak['samples']} 次采样）",
                )
                recorded = True
                if prep.plan is None and prep.diag.get("calibration"):
                    prov_ok, prov_err = _provider_available(prep)
                    why = (
                        f"已记录该配置基线：私有工作集峰值 {peak['private_ws_peak']/_GIB:.2f} GiB、"
                        f"提交峰值 {peak['commit_peak']/_GIB:.2f} GiB；"
                        "下次相同配置、同模型族包络或一采/二采阶段切换将按余量自动尝试装载"
                    )
                    if not prov_ok:
                        why += f"（RAM 盘当前不可用：{prov_err or 'Provider 未就绪'}；修复前仍走磁盘）"
                    d = prep.diag or {}
                    _LAST_DECISION = {
                        "at": time.time(),
                        "mode": "baseline",
                        "state": "calibration_recorded",
                        "why": why,
                        "calibration": True,
                        "recorded": True,
                        "measured_peak": peak["private_ws_peak"],
                        "commit_peak": peak["commit_peak"],
                        "samples": peak["samples"],
                        "exit_code": 0,
                        "ok": True,
                        "finished_at": time.time(),
                        "provider_available": prov_ok,
                        "preferred_mode": d.get("preferred_mode") or "",
                        "match": d.get("match") or "none",
                        "base_family": d.get("base_family") or "",
                        "family": d.get("family") if isinstance(d.get("family"), dict) else {},
                        "payload": prep.payload,
                        "payload_summary": _payload_summary(prep.payload),
                        "memory": _memory_decision(prep),
                        "baseline": {
                            "signature": sig,
                            "signature_version": SIGNATURE_VERSION,
                            "recorded": True,
                            "other_current": int(d.get("other_current") or 0),
                            "legacy_total": int(d.get("legacy_total") or 0),
                        },
                    }
                else:
                    _LAST_DECISION = {
                        **_LAST_DECISION,
                        "recorded": True,
                        "recorded_peak": peak["private_ws_peak"],
                        "recorded_note": note,
                        "recorded_at": time.time(),
                        "exit_code": 0,
                        "ok": True,
                        "finished_at": time.time(),
                    }
                    if prep.plan is not None:
                        _LAST_DECISION["state"] = "ram_ok"
            except Exception as exc:
                _log(f"record measurement failed: {exc}")
        if not recorded:
            if prep is not None and prep.plan is not None:
                _LAST_DECISION = {
                    **_LAST_DECISION,
                    "state": "ram_ok",
                    "ok": True,
                    "exit_code": 0,
                    "finished_at": time.time(),
                    "recorded": False,
                }
            elif prep is not None and prep.diag.get("calibration"):
                base_why = str(_LAST_DECISION.get("why") or "").rstrip("；; ")
                _LAST_DECISION = {
                    **_LAST_DECISION,
                    "state": "calibration_failed",
                    "ok": True,
                    "exit_code": 0,
                    "finished_at": time.time(),
                    "recorded": False,
                    "why": f"{base_why}；未采到 tela 进程样本，基线未记录",
                }
            else:
                _LAST_DECISION = {
                    **_LAST_DECISION,
                    "ok": True,
                    "exit_code": 0,
                    "finished_at": time.time(),
                    "recorded": False,
                }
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
