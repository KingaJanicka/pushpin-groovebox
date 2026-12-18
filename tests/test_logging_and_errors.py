"""Messages go through logging, and errors aren't swallowed (issue 217)."""
import ast
import logging
import pathlib
import subprocess
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
# Scripts run on their own (not through the app's logging) may print
PRINTS_ALLOWED = {"updater.py"}       # run.sh runs it before the app starts
SKIP_DIRS = ("tests/", "web/", "archive/", "patch_tool/", "tools/", "engines/")


def app_sources():
    files = subprocess.check_output(["git", "ls-files", "*.py"], cwd=ROOT, text=True).split()
    return [f for f in files if not f.startswith(SKIP_DIRS)]


def calls(tree, predicate):
    return [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Call) and predicate(n.func)]


def test_app_code_logs_instead_of_printing():
    found = {}
    for path in app_sources():
        if path in PRINTS_ALLOWED:
            continue
        tree = ast.parse((ROOT / path).read_text())
        lines = calls(tree, lambda f: isinstance(f, ast.Name) and f.id == "print")
        lines += calls(tree, lambda f: isinstance(f, ast.Attribute) and f.attr == "print_exc")
        if lines:
            found[path] = lines
    assert found == {}


def test_no_bare_except():
    found = {}
    for path in app_sources():
        tree = ast.parse((ROOT / path).read_text())
        lines = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.ExceptHandler) and n.type is None]
        if lines:
            found[path] = lines
    assert found == {}


def test_no_except_exception_that_only_passes():
    found = {}
    for path in app_sources():
        tree = ast.parse((ROOT / path).read_text())
        for n in ast.walk(tree):
            if (isinstance(n, ast.ExceptHandler) and isinstance(n.type, ast.Name)
                    and n.type.id in ("Exception", "BaseException")
                    and len(n.body) == 1 and isinstance(n.body[0], ast.Pass)):
                found.setdefault(path, []).append(n.lineno)
    assert found == {}


def test_a_drawing_error_is_logged_once(caplog):
    from modes.osc_device import log_draw_failure_once
    device = SimpleNamespace(label="Filters")
    for _ in range(3):
        try:
            raise RuntimeError("bad control")
        except RuntimeError:
            log_draw_failure_once(device, "the other page's controls")
    records = [r for r in caplog.records if "drawing" in r.getMessage()]
    assert len(records) == 1
    assert "Filters" in records[0].getMessage() and records[0].exc_info


@pytest.mark.parametrize("module, cls", [
    ("modes.clip_selection_mode", "ClipSelectionMode"),
    ("modes.preset_selection_mode", "PresetSelectionMode"),
])
def test_one_track_failing_to_refresh_doesnt_stop_the_others(app, mocker, caplog, module, cls):
    import importlib
    mode_class = getattr(importlib.import_module(module), cls)
    mocker.patch.object(mode_class, "initialize")
    mode = mode_class(app, settings=None)
    mode.save_all_presets_to_state = MagicMock()
    broken, fine = MagicMock(), MagicMock()
    broken.update_current_devices.side_effect = RuntimeError("no devices")
    app.instruments = {"T1": broken, "T2": fine}
    mode.deactivate()
    fine.update_current_devices.assert_called_once()
    assert "could not refresh T1's devices" in caplog.text


def test_a_mod_destination_label_skips_controls_without_an_address(app):
    from modes.mod_matrix_device import ModMatrixDevice
    matrix = ModMatrixDevice.__new__(ModMatrixDevice)
    matrix.app = app
    spacer = SimpleNamespace(label="")                       # no address at all
    knob = SimpleNamespace(label="Cutoff", address="/cutoff")
    app.osc_mode.get_current_instrument_devices.return_value = [SimpleNamespace(controls=[spacer, knob])]
    assert matrix.get_mod_dest_label("/cutoff") == "Cutoff"
