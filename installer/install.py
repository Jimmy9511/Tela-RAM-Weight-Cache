#!/usr/bin/env python3
"""Install the RAM Weight Cache add-on into a Tela-H3-Studio tree.

This is the RAM-only Studio integration layer.  It intentionally does not
install helper services, OSFMount, tela, model weights, or the optional warm
serve add-on.  It is tested against a stock Tela-H3-Studio v0.5.1 tree and
also preserves an existing warm-engine wrapper if that add-on is already
present.  Other Studio versions with the same __main__ / topbar anchors may
work but are not validated by this release.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

VERSION = "0.2.1"
PKG = Path(__file__).resolve().parent.parent

CAPTURE_MARK = "# [ram-weights patch] capture"
INSTALL_MARK = "# [ram-weights patch] native tela CLI"
WARM_MARK = "[warm-engine patch]"
CHIP_MARK = 'id="rwChip"'
PANEL_MARK = "NATIVE RAM WEIGHT CACHE PANEL"
# Studio v0.5.1 has an early ``if __name__ == "__main__": sys.modules[...]``
# bootstrap guard near the top and the real ``main()`` guard at the end.  Match
# the guard that actually calls main(), otherwise the RAM hooks are inserted at
# the top of the file before TaskManager exists and silently do nothing.
MAIN_RE = re.compile(r"(?m)^if __name__ == [\"']__main__[\"']:[ \t]*\r?\n[ \t]*main\(\)")

RUNTIME_SCRIPTS = [
    "ramdisk_helper.ps1",
    "install-ram-weights-helper.ps1",
    "uninstall-ram-weights-helper.ps1",
    "ram-weights.ps1",
]
TEST_SCRIPTS = [
    "ram-weights-selftest.py",
    "ram-weights-helper-selftest.py",
    "ram-weights-native-hook-selftest.py",
    "ram-weights-panel-selftest.js",
]


def read_preserve(path: Path) -> tuple[str, bool]:
    raw = path.read_bytes()
    return raw.decode("utf-8-sig"), raw.startswith(b"\xef\xbb\xbf")


def write_preserve(path: Path, text: str, bom: bool) -> None:
    data = text.encode("utf-8")
    path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + data)


def newline_of(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def as_target_nl(snippet: str, nl: str) -> str:
    return snippet.replace("\r\n", "\n").replace("\r", "\n").replace("\n", nl)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def backup_file(root: Path, backup: Path, path: Path) -> None:
    rel = path.relative_to(root)
    dst = backup / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, dst)


def append_block_before(text: str, pos: int, block: str, nl: str) -> str:
    block = block.strip("\r\n")
    prefix = text[:pos]
    if prefix and not prefix.endswith(nl):
        prefix += nl
    return prefix + block + nl + nl + text[pos:]


def warm_start(text: str) -> int | None:
    lines = text.splitlines(keepends=True)
    idx = None
    for i, line in enumerate(lines):
        if WARM_MARK in line:
            idx = i
            break
    if idx is None:
        return None
    j = idx
    while j > 0 and lines[j - 1].lstrip().startswith("#"):
        j -= 1
    return sum(len(line) for line in lines[:j])


def insert_capture(text: str, warm: bool, capture: str, nl: str) -> str:
    main = MAIN_RE.search(text)
    if not main:
        raise RuntimeError("cannot find Studio's __main__ guard")
    if not warm:
        return append_block_before(text, main.start(), capture, nl)
    pos = warm_start(text)
    if pos is None:
        raise RuntimeError("cannot locate the warm-engine banner")
    return append_block_before(text, pos, capture, nl)


def patch_app(app_text: str, capture: str, install: str, nl: str) -> str:
    capture = as_target_nl(capture, nl)
    install = as_target_nl(install, nl)
    has_capture = CAPTURE_MARK in app_text
    has_install = INSTALL_MARK in app_text
    if has_capture and has_install:
        return app_text
    main = MAIN_RE.search(app_text)
    if not main:
        raise RuntimeError("Studio app.py has no __main__ guard")
    warm = WARM_MARK in app_text
    text = app_text
    if not has_capture and not has_install:
        if not warm:
            combined = capture.strip("\r\n") + nl + nl + install.strip("\r\n")
            return append_block_before(text, main.start(), combined, nl)
        text = insert_capture(text, True, capture, nl)
        main = MAIN_RE.search(text)
        assert main is not None
        return append_block_before(text, main.start(), install, nl)
    if not has_capture:
        if warm:
            text = insert_capture(text, True, capture, nl)
        else:
            pos = text.find("# [ram-weights patch] native tela CLI")
            if pos < 0:
                raise RuntimeError("cannot locate the existing RAM install block")
            text = append_block_before(text, pos, capture, nl)
        return text
    # Capture exists, install is missing: append the install block before main.
    main = MAIN_RE.search(text)
    assert main is not None
    return append_block_before(text, main.start(), install, nl)


def _chip_span(text: str) -> tuple[int, int] | None:
    pos = text.find(CHIP_MARK)
    if pos < 0:
        return None
    start = text.rfind("<button", 0, pos)
    if start < 0:
        return None
    line_start = text.rfind("\n", 0, start) + 1
    if text[line_start:start].strip(" \t") == "":
        start = line_start
    end = text.find("</button>", pos)
    if end < 0:
        return None
    return start, end + len("</button>")


def _panel_span(text: str) -> tuple[int, int] | None:
    pos = text.find(PANEL_MARK)
    if pos < 0:
        return None
    start = text.rfind("<!--", 0, pos)
    if start < 0:
        return None
    end = text.find("</script>", pos)
    if end < 0:
        return None
    return start, end + len("</script>")


def patch_index(index_text: str, chip: str, panel: str, nl: str) -> str:
    """Insert the RAM chip/panel, or replace an older release's copy in place."""
    text = index_text
    chip_text = as_target_nl(chip, nl).strip("\r\n")
    panel_text = as_target_nl(panel, nl).strip("\r\n")
    span = _chip_span(text)
    if span is not None:
        if text[span[0]:span[1]] != chip_text:
            text = text[:span[0]] + chip_text + text[span[1]:]
    else:
        warm_chip = 'id="weChip"'
        if warm_chip in text:
            anchor = text.find(warm_chip)
        else:
            anchor = text.find('onclick="openModal(\'modelsModal\')"')
        if anchor < 0:
            raise RuntimeError("cannot find the topbar GPU chip anchor")
        end = text.find("</button>", anchor)
        if end < 0:
            raise RuntimeError("cannot find the end of the chip anchor")
        insert_at = end + len("</button>")
        text = text[:insert_at] + nl + chip_text + text[insert_at:]
    span = _panel_span(text)
    if span is not None:
        if text[span[0]:span[1]] != panel_text:
            text = text[:span[0]] + panel_text + text[span[1]:]
    else:
        body = text.rfind("</body>")
        if body < 0:
            raise RuntimeError("cannot find </body> in index.html")
        text = text[:body] + nl + panel_text + nl + text[body:]
    return text


def remove_exact(text: str, block: str, nl: str, *,
                 strip_before: bool = False, strip_after: int = 0) -> tuple[str, bool]:
    """Remove an inserted block, including the blank-line padding it added.

    ``append_block_before`` inserts ``block + nl + nl``; the UI insertions add a
    newline before the chip/panel and one after the panel.  Consuming that
    padding makes uninstall restore the original file exactly (instead of
    leaving stray blank lines).
    """
    b = as_target_nl(block, nl).strip("\r\n")
    idx = text.find(b)
    if idx < 0:
        return text, False
    start, end = idx, idx + len(b)
    if strip_before and text[max(0, start - len(nl)):start] == nl:
        start -= len(nl)
    for _ in range(strip_after):
        if text.startswith(nl, end):
            end += len(nl)
    return text[:start] + text[end:], True


def remove_index_ui(text: str, nl: str) -> tuple[str, bool, bool]:
    """Remove the RAM panel and chip regardless of which release inserted them."""
    panel_ok = chip_ok = False
    span = _panel_span(text)
    if span is not None:
        start, end = span
        if text[max(0, start - len(nl)):start] == nl:
            start -= len(nl)
        if text.startswith(nl, end):
            end += len(nl)
        text = text[:start] + text[end:]
        panel_ok = True
    span = _chip_span(text)
    if span is not None:
        start, end = span
        if text[max(0, start - len(nl)):start] == nl:
            start -= len(nl)
        text = text[:start] + text[end:]
        chip_ok = True
    return text, chip_ok, panel_ok


def uninstall(root: Path, app: Path, index: Path, app_text: str, index_text: str,
              capture: str, install: str, chip: str, panel: str) -> list[str]:
    nl = newline_of(app_text)
    warnings: list[str] = []
    new_app = app_text
    for name, block in (("capture", capture), ("install", install)):
        new_app, ok = remove_exact(new_app, block, nl, strip_after=2)
        if not ok:
            warnings.append(f"app.py: {name} block was not found exactly")
    inlinew = newline_of(index_text)
    new_index, chip_ok, panel_ok = remove_index_ui(index_text, inlinew)
    if not chip_ok:
        warnings.append("index.html: RAM chip was not found exactly")
    if not panel_ok:
        warnings.append("index.html: RAM panel was not found exactly")
    write_preserve(app, new_app, app.read_bytes().startswith(b"\xef\xbb\xbf"))
    write_preserve(index, new_index, index.read_bytes().startswith(b"\xef\xbb\xbf"))

    module = root / "studio" / "ram_weights.py"
    pkg_module = PKG / "studio" / "ram_weights.py"
    if module.exists():
        if sha256(module) == sha256(pkg_module):
            module.unlink()
            print("removed studio/ram_weights.py")
        else:
            warnings.append("studio/ram_weights.py differs from this release and was kept")
    for name in TEST_SCRIPTS:
        dst = root / "scripts" / name
        src = PKG / "tests" / name
        if dst.exists() and src.exists() and sha256(dst) == sha256(src):
            dst.unlink()
    for name in RUNTIME_SCRIPTS:
        dst = root / "scripts" / name
        src = PKG / "scripts" / name
        if dst.exists() and src.exists() and sha256(dst) == sha256(src):
            print(f"kept scripts/{name}; remove it after uninstalling the helper task")
        elif dst.exists():
            warnings.append(f"scripts/{name} differs from this release and was kept")
    return warnings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--studio-root", default=os.environ.get("TELA_ROOT", ""),
                    help="Tela-H3-Studio root (contains studio/app.py)")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--with-tests", action="store_true",
                    help="also copy the four RAM self-test scripts into <root>/scripts")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    root = Path(args.studio_root).expanduser() if args.studio_root else Path.cwd()
    root = root.resolve()
    app = root / "studio" / "app.py"
    index = root / "studio" / "static" / "index.html"
    module_dst = root / "studio" / "ram_weights.py"
    for p in (app, index):
        if not p.is_file():
            print(f"ERROR: {p} not found; pass --studio-root", file=sys.stderr)
            return 2
    if not (root / "studio").is_dir():
        print("ERROR: studio directory not found", file=sys.stderr)
        return 2
    capture = (PKG / "patch" / "app_ram_capture.pyfrag").read_text(encoding="utf-8")
    install = (PKG / "patch" / "app_ram_install.pyfrag").read_text(encoding="utf-8")
    chip = (PKG / "patch" / "ram_chip.htmlfrag").read_text(encoding="utf-8")
    panel = (PKG / "patch" / "ram_panel.htmlfrag").read_text(encoding="utf-8")
    app_text, app_bom = read_preserve(app)
    index_text, index_bom = read_preserve(index)
    nl_app, nl_index = newline_of(app_text), newline_of(index_text)

    if args.uninstall:
        if args.dry_run:
            print("would remove RAM hooks and UI from", root)
            return 0
        warnings = uninstall(root, app, index, app_text, index_text,
                             capture, install, chip, panel)
        for w in warnings:
            print("WARN:", w)
        print("RAM Studio patch uninstalled. Run scripts/uninstall-ram-weights-helper.ps1")
        print("as administrator to remove the helper task, then uninstall OSFMount yourself.")
        return 1 if warnings else 0

    already = (CAPTURE_MARK in app_text and INSTALL_MARK in app_text
               and CHIP_MARK in index_text and PANEL_MARK in index_text)
    if already:
        print("RAM hooks already present; refreshing module, runtime scripts and optional tests.")
    new_app = patch_app(app_text, capture, install, nl_app)
    new_index = patch_index(index_text, chip, panel, nl_index)
    try:
        compile(new_app, str(app), "exec")
    except SyntaxError as exc:
        print(f"ERROR: generated app.py would not compile: {exc}", file=sys.stderr)
        return 1
    if args.dry_run:
        print("would patch", app)
        print("would patch", index)
        print("would install studio/ram_weights.py")
        print("would copy runtime scripts to", root / "scripts")
        if args.with_tests:
            print("would copy tests to", root / "scripts")
        return 0

    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = root / "_backup" / f"tela-ram-weights-{stamp}"
    copies: list[tuple[Path, Path]] = [(PKG / "studio" / "ram_weights.py", module_dst)]
    for name in RUNTIME_SCRIPTS:
        copies.append((PKG / "scripts" / name, root / "scripts" / name))
    if args.with_tests:
        for name in TEST_SCRIPTS:
            copies.append((PKG / "tests" / name, root / "scripts" / name))
    for src, dst in copies:
        if not src.is_file():
            print(f"ERROR: package asset missing: {src}", file=sys.stderr)
            return 1
    changed = [app, index] + [dst for _, dst in copies if dst.exists()]
    backup.mkdir(parents=True, exist_ok=True)
    for p in sorted(set(changed)):
        if p.is_file():
            backup_file(root, backup, p)
    write_preserve(app, new_app, app_bom)
    write_preserve(index, new_index, index_bom)
    for src, dst in copies:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    meta = {
        "package": "Tela-RAM-Weight-Cache",
        "version": VERSION,
        "studio_root": str(root),
        "installed_at": stamp,
        "files": [str(p.relative_to(root)) for p in sorted(set(changed))],
        "warm_engine_present": WARM_MARK in app_text,
    }
    (backup / "install.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Installed Tela RAM Weight Cache {VERSION} into {root}")
    print(f"Backup: {backup}")
    print("Next steps:")
    print(r"  1. As administrator: powershell -ExecutionPolicy Bypass -File " + str(root / "scripts" / "install-ram-weights-helper.ps1"))
    print("  2. Restart Studio and open the RAM Weight Cache chip in the top bar.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
