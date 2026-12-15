"""Pure-function tests for the RAM-only Studio installer (no GPU, no driver)."""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("ram_installer", ROOT / "installer" / "install.py")
inst = importlib.util.module_from_spec(spec)
assert spec and spec.loader
spec.loader.exec_module(inst)

capture = (ROOT / "patch" / "app_ram_capture.pyfrag").read_text(encoding="utf-8")
install = (ROOT / "patch" / "app_ram_install.pyfrag").read_text(encoding="utf-8")
chip = (ROOT / "patch" / "ram_chip.htmlfrag").read_text(encoding="utf-8")
panel = (ROOT / "patch" / "ram_panel.htmlfrag").read_text(encoding="utf-8")


def test_stock_order():
    app = 'import sys\n\ndef main():\n    pass\n\nif __name__ == "__main__":\n    main()\n'
    out = inst.patch_app(app, capture, install, "\n")
    assert out.count(inst.CAPTURE_MARK) == 1
    assert out.count(inst.INSTALL_MARK) == 1
    assert out.find(inst.CAPTURE_MARK) < out.find(inst.INSTALL_MARK) < out.find("if __name__")
    assert inst.patch_app(out, capture, install, "\n") == out


def test_warm_order():
    app = (
        'import sys\n\ndef main():\n    pass\n\n'
        '# ==============================================================================\n'
        '# [warm-engine patch] optional warm engine\n'
        '# ==============================================================================\n'
        'try:\n'
        '    from studio import warm_engine as _warm_engine\n'
        '    _warm_engine.install(sys.modules[__name__])\n'
        'except Exception:\n'
        '    pass\n\n'
        'if __name__ == "__main__":\n'
        '    main()\n'
    )
    out = inst.patch_app(app, capture, install, "\n")
    assert out.find(inst.CAPTURE_MARK) < out.find("[warm-engine patch]")
    assert out.find("_warm_engine.install") < out.find(inst.INSTALL_MARK)
    assert out.find(inst.INSTALL_MARK) < out.find("if __name__")
    assert inst.patch_app(out, capture, install, "\n") == out


def test_v051_dual_main_guard():
    # Studio v0.5.1 has an early __main__ bootstrap guard and the real main()
    # guard at the end.  Hooks must go before the final main() guard, where
    # TaskManager already exists.
    app = (
        'import sys\n'
        'if __name__ == "__main__":\n'
        '    sys.modules["studio.app"] = sys.modules[__name__]\n'
        '\n'
        'class TaskManager:\n'
        '    def run_cmd(self):\n'
        '        pass\n'
        '\n'
        'def main():\n'
        '    pass\n'
        '\n'
        'if __name__ == "__main__":\n'
        '    main()\n'
    )
    out = inst.patch_app(app, capture, install, "\n")
    assert out.count(inst.CAPTURE_MARK) == 1
    assert out.count(inst.INSTALL_MARK) == 1
    assert out.find(inst.CAPTURE_MARK) > out.find('sys.modules["studio.app"]')
    assert out.find(inst.CAPTURE_MARK) < out.find(inst.INSTALL_MARK) < out.rfind("if __name__")
    assert inst.patch_app(out, capture, install, "\n") == out


def test_ui_order_and_idempotence():
    html = (
        '    <button class="gpu-chip" id="weChip">warm</button>\n'
        '    <button class="gpu-chip" onclick="somethingElse()">other</button>\n'
        '  </div>\n'
        '</body>\n</html>\n'
    )
    out = inst.patch_index(html, chip, panel, "\n")
    assert out.count(inst.CHIP_MARK) == 1
    assert out.count(inst.PANEL_MARK) == 1
    assert out.find('id="weChip"') < out.find(inst.CHIP_MARK)
    assert out.find(inst.PANEL_MARK) < out.find("</body>")
    assert inst.patch_index(out, chip, panel, "\n") == out


def test_upgrade_replaces_old_ui():
    old_panel = (
        "<!-- ============================================================================\n"
        "     NATIVE RAM WEIGHT CACHE PANEL (patch: studio/ram_weights.py)\n"
        "     OLD PANEL\n"
        "     ============================================================================ -->\n"
        "<script>var API = '/api/ram-weights';</script>\n"
    )
    html = (
        '    <button class="gpu-chip" onclick="openModal(\'modelsModal\')">gpu</button>\n'
        '    <button class="gpu-chip" id="rwChip">OLD CHIP</button>\n'
        '  </div>\n'
        + old_panel +
        '</body>\n</html>\n'
    )
    out = inst.patch_index(html, chip, panel, "\n")
    assert "OLD CHIP" not in out
    assert "OLD PANEL" not in out
    assert out.count(inst.CHIP_MARK) == 1
    assert out.count(inst.PANEL_MARK) == 1
    assert chip.strip("\n") in out
    assert panel.strip("\r\n") in out
    assert inst.patch_index(out, chip, panel, "\n") == out


def test_remove_index_ui_restores_original():
    base = (
        '    <button class="gpu-chip" onclick="openModal(\'modelsModal\')">gpu</button>\n'
        '  </div>\n'
        '</body>\n'
    )
    patched = inst.patch_index(base, chip, panel, "\n")
    removed, chip_ok, panel_ok = inst.remove_index_ui(patched, "\n")
    assert chip_ok and panel_ok
    assert removed == base, repr(removed)


if __name__ == "__main__":
    test_stock_order()
    test_warm_order()
    test_v051_dual_main_guard()
    test_ui_order_and_idempotence()
    test_upgrade_replaces_old_ui()
    test_remove_index_ui_restores_original()
    print("6 installer tests passed")
