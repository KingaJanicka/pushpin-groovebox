"""Shared pytest fixtures for the pushpin-groovebox test suite.

The ``Mode`` classes are tightly coupled to the hardware (a Push 2 controller
exposed through ``self.app.push``) and to a large ``PyshaApp`` instance passed in
as ``app``.  None of that is available in a unit-test environment, so this module
provides light-weight mock stand-ins:

* ``push``    - a ``MagicMock`` standing in for the Push 2 hardware wrapper.
* ``app``     - a ``MagicMock`` standing in for ``PyshaApp`` with the attributes
                and sub-modes the Mode classes touch most often pre-configured to
                sensible, assertable values.

Tests can freely override any return value, e.g.::

    app.instrument_selection_mode.get_current_instrument_short_name.return_value = "BASS"

Because the real ``Mode`` classes keep a lot of *class-level* mutable state
(e.g. ``MelodicMode.notes_being_played = []``), the ``reset_mode_state`` autouse
fixture clears those between tests so one test can't leak into the next.
"""

import sys
import os
from unittest.mock import MagicMock

# app.py imports jack, which finds libjack with ctypes.util.find_library. On an
# Apple Silicon Mac Homebrew keeps it in /opt/homebrew/lib, which that doesn't
# search, and macOS drops DYLD_* variables set in a shell before they reach us
# (through pyenv's shim). find_library reads the variable when it's called, so
# setting it here, before any test imports app, is enough.
if sys.platform == "darwin" and os.path.isdir("/opt/homebrew/lib"):
    _fallback = os.environ.get("DYLD_FALLBACK_LIBRARY_PATH", "")
    if "/opt/homebrew/lib" not in _fallback.split(":"):
        os.environ["DYLD_FALLBACK_LIBRARY_PATH"] = ":".join(
            p for p in ("/opt/homebrew/lib", _fallback) if p
        )

import inspect

import pytest

# Make sure the project root is importable regardless of where pytest is invoked
# from (mirrors the `pythonpath = .` setting in pytest.ini as a belt-and-braces).
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import definitions  # noqa: E402  (import after sys.path tweak)


# A representative instrument-info dict, matching the shape produced by
# InstrumentSelectionMode.create_instruments().
DEFAULT_INSTRUMENT_INFO = {
    "instrument_name": "Test Synth",
    "instrument_short_name": "INST1",
    "midi_channel": 1,
    "osc_in_port": 7000,
    "osc_out_port": 7001,
    "color": definitions.CYAN,
    "n_banks": 1,
    "bank_names": None,
    "default_layout": definitions.LAYOUT_MELODIC,
    "illuminate_local_notes": True,
    "instrument_index": 0,
}


@pytest.fixture
def push():
    """Mock Push 2 hardware wrapper (``app.push``)."""
    return MagicMock(name="push")


@pytest.fixture
def app(push):
    """Mock PyshaApp configured with the attributes the Mode classes use."""
    app = MagicMock(name="app")
    app.push = push

    # Plain flags the modes flip.
    app.pads_need_update = False
    app.buttons_need_update = False
    app.notes_midi_in = None
    app.steps_held = []

    # Instrument selection sub-mode - the most widely consumed dependency.
    ism = app.instrument_selection_mode
    ism.get_current_instrument_color.return_value = definitions.CYAN
    ism.get_current_instrument_info.return_value = dict(DEFAULT_INSTRUMENT_INFO)
    ism.get_current_instrument_short_name.return_value = "INST1"
    ism.get_all_distinct_instrument_short_names.return_value = ["INST1", "INST2"]

    # Metronome sequencer sub-mode (transport state used by PLAY button handlers).
    app.metro_sequencer_mode.sequencer_is_playing = False

    # Shift not held (a MagicMock attribute would read as held)
    app.shift_held = False
    app.shift_combo_used = False

    yield app

    # Modes queue coroutines on app.queue for the main loop. A test that
    # doesn't run them leaves them unawaited, and Python warns about each one
    # whenever it is collected (in some later test). Close them here.
    close_queued_coroutines(app.queue)


def close_queued_coroutines(queue):
    """Close every coroutine still waiting on ``queue``: a list, or the app
    mock's own queue (whose append() calls hold them)."""
    if isinstance(queue, list):
        waiting = list(queue)
    else:
        waiting = [arg for call in getattr(getattr(queue, "append", None), "call_args_list", [])
                   for arg in call.args]
    for item in waiting:
        if inspect.iscoroutine(item):
            item.close()


@pytest.fixture(autouse=True)
def surge_state_in_tmp(tmp_path, monkeypatch):
    """Slot saves write Audio In sidecars into the Surge state folder: keep
    them out of the real one."""
    try:
        from modes.preset_selection_mode import PresetSelectionMode
    except Exception:
        return
    monkeypatch.setattr(PresetSelectionMode, "surge_state_folder", str(tmp_path / "surge_state"))


@pytest.fixture(autouse=True)
def reset_mode_state():
    """Reset class-level mutable state on Mode classes between tests.

    Several Mode classes declare mutable containers at *class* scope (a latent
    bug we may address later under "reduce bug density"). Until then, clear them
    so tests are independent.
    """
    yield

    # The mono2k engines' shared process registry (engine.py) is module state too.
    try:
        import engine

        engine.reset_m2k_shared()
    except Exception:
        pass

    # Imported lazily so that conftest import never fails if a module is absent.
    try:
        from modes.melodic_mode import MelodicMode

        MelodicMode.notes_being_played = []
    except Exception:
        pass
