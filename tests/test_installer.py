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


if __name__ == "__main__":
    test_stock_order()
    test_warm_order()
    test_ui_order_and_idempotence()
    print("3 installer tests passed")
