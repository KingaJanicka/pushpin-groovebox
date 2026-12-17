"""Waiting for Surge without freezing the Push (issue 186).

Handlers that waited for Surge with time.sleep() held up the main loop: the
display stopped drawing and the pads stopped answering. They now queue a
coroutine on app.queue that awaits asyncio.sleep().
"""
import ast
import asyncio
import pathlib
from unittest.mock import AsyncMock, MagicMock, call

import pytest

from modes.menu_mode import MenuMode
from modes.mod_matrix_device import ModMatrixDevice
from modes.preset_selection_mode import PresetSelectionMode

ROOT = pathlib.Path(__file__).resolve().parent.parent

# Runs on a thread of its own (WifiMode.start_job), so its sleep blocks nothing
SLEEPS_OFF_THE_LOOP = {"modes/wifi_mode.py"}
# Not used by the app (see the dead-code issue)
DEAD = {"modes/ddrm_tone_selector_mode.py", "modes/sequencer_mode.py", "modes/trig_edit_mode.py"}


def time_sleep_calls(path):
    tree = ast.parse(path.read_text())
    return [
        node.lineno for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute) and node.func.attr == "sleep"
        and isinstance(node.func.value, ast.Name) and node.func.value.id == "time"
    ]


def test_no_mode_sleeps_on_the_main_loop():
    offenders = {}
    for path in sorted((ROOT / "modes").glob("*.py")):
        name = path.relative_to(ROOT).as_posix()
        if name in SLEEPS_OFF_THE_LOOP | DEAD:
            continue
        lines = time_sleep_calls(path)
        if lines:
            offenders[name] = lines
    assert offenders == {}


def run_queued(app):
    """Run everything queued on ``app.queue`` (and what that queues) to the end."""
    async def drain():
        while app.queue:
            await app.queue.pop(0)
    asyncio.run(drain())


@pytest.fixture
def no_wait(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleep)
    return sleep


# --- loading a browsed Surge preset into a slot --------------------------------

@pytest.fixture
def presets(app, mocker, tmp_path):
    mocker.patch.object(PresetSelectionMode, "initialize")
    mode = PresetSelectionMode(app, settings=None)
    mode.presets_filename = str(tmp_path / "presets.json")
    mode.surge_state_folder = str(tmp_path / "surge_state")
    track = MagicMock(name="T1")
    track.current_devices = []
    app.instruments = {"T1": track}
    app.queue = []
    mode.presets = {"T1": ["Factory/Init"] * 8}
    mode.last_pad_in_column_pressed = {"T1": (2, 0)}
    mode.browser_active = True
    mode.current_address = "User/Bass"
    return mode, track


def test_picking_a_surge_preset_returns_at_once_and_queues_the_load(presets, no_wait):
    mode, track = presets
    assert mode.set_pad_preset_slot((2, 0)) is True
    track.send_message.assert_not_called()            # nothing sent (or waited) yet
    assert mode.presets["T1"][2] == "User/Bass"        # the slot's name shows at once
    assert len(mode.app.queue) == 1
    mode.app.queue.pop().close()


def test_the_queued_load_loads_saves_then_refreshes(presets, no_wait):
    mode, track = presets
    mode.set_pad_preset_slot((2, 0))
    run_queued(mode.app)
    sends = [c.args for c in track.send_message.call_args_list]
    assert sends == [("/patch/load", "User/Bass"),
                     ("/patch/save", f"{mode.surge_state_folder}/T1_2")]
    track.query_slots.assert_called_once()
    track.update_current_devices.assert_called_once()
    assert no_wait.await_count >= 2


def test_releasing_the_pad_doesnt_refresh_before_the_load(presets, no_wait):
    mode, track = presets
    mode.app.osc_mode.get_current_instrument.return_value = track
    mode.app.steps_held = [0]
    mode.update_pads = lambda: None                    # (paints all 8 tracks' columns)
    mode.on_pad_released(None, (2, 0), 0)
    assert len(mode.app.queue) == 1                    # only the load (which refreshes after)
    track.query_slots.assert_not_called()
    mode.app.queue.pop().close()


def test_missing_slot_states_are_made_without_blocking(presets, no_wait, tmp_path):
    mode, track = presets
    (tmp_path / "surge_state").mkdir()
    for slot in range(8):
        if slot != 5:
            (tmp_path / "surge_state" / f"T1_{slot}.fxp").write_text("")
    import definitions
    definitions_folder = definitions.SURGE_STATE_FOLDER
    definitions.SURGE_STATE_FOLDER = str(tmp_path / "surge_state")
    try:
        asyncio.run(mode.init_surge_preset_state())
    finally:
        definitions.SURGE_STATE_FOLDER = definitions_folder
    sends = [c.args for c in track.send_message.call_args_list]
    assert sends == [("/patch/load", "Factory/Init"),
                     ("/patch/save", f"{tmp_path}/surge_state/T1_5")]
    assert no_wait.await_count == 2


# --- the ADD DEVICE menu -----------------------------------------------------------

def test_closing_the_menu_refreshes_the_page_off_the_handler(app, no_wait):
    app.queue = []
    instrument = app.osc_mode.get_current_instrument.return_value
    device = app.osc_mode.get_current_instrument_device.return_value
    mode = MenuMode(app, settings=None, send_osc_func=app.send_osc)

    mode.deactivate()
    instrument.query_slots.assert_not_called()
    assert len(app.queue) == 1

    run_queued(app)
    instrument.query_slots.assert_called_once()
    instrument.update_current_devices.assert_called_once()
    device.query_all_controls.assert_called_once()


# --- the mod matrix page --------------------------------------------------------------

def test_opening_the_mod_matrix_snaps_its_knobs_after_the_replies(app, no_wait):
    app.queue = []
    osc = {"client": MagicMock(), "server": None, "dispatcher": MagicMock()}
    matrix = ModMatrixDevice(osc, app=app, osc_in_port=0, osc_out_port=0)
    matrix.query_all_mods = MagicMock()
    matrix.snap_knobs_to_mod_matrix = MagicMock()

    matrix.select()
    matrix.query_all_mods.assert_called_once()
    matrix.snap_knobs_to_mod_matrix.assert_not_called()

    run_queued(app)
    matrix.snap_knobs_to_mod_matrix.assert_called_once()


# --- startup ------------------------------------------------------------------------

def test_startup_makes_missing_slot_states_then_loads_each_track():
    from app import PyshaApp

    app = PyshaApp.__new__(PyshaApp)
    app.queue = []
    app.instruments = {"T1": MagicMock(), "T2": MagicMock()}
    order = []

    async def init_surge_preset_state():
        order.append("make missing states")

    async def load_init_state(instrument_shortname):
        order.append(f"load {instrument_shortname}")

    app.preset_selection_mode = MagicMock()
    app.preset_selection_mode.init_surge_preset_state = init_surge_preset_state
    app.preset_selection_mode.load_init_state = load_init_state

    app.queue.append(app.restore_surge_slots())
    run_queued(app)
    assert order == ["make missing states", "load T1", "load T2"]
