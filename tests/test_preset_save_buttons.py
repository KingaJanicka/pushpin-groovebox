"""The preset browser's Surge buttons (issue 198).

"Save to Current" (upper row 1) named the slot after ``current_address``
even with the browser closed, where that is whatever was browsed last (or
None), and didn't save presets.json. Upper row 7 did the same. These
buttons and PLAY also didn't return True, so other modes got the press too.
"""
import json
from unittest.mock import MagicMock

import push2_python.constants
import pytest

from modes.preset_selection_mode import PresetSelectionMode

ROW_1 = push2_python.constants.BUTTON_UPPER_ROW_1
ROW_7 = push2_python.constants.BUTTON_UPPER_ROW_7


@pytest.fixture
def presets(app, mocker, tmp_path):
    mocker.patch.object(PresetSelectionMode, "initialize")
    mode = PresetSelectionMode(app, settings=None)
    app.instrument_selection_mode.get_current_instrument_short_name.return_value = "T1"
    app.instruments = {"T1": MagicMock(name="T1")}            # a Surge track
    app.steps_held = []
    mode.presets_filename = str(tmp_path / "presets.json")
    mode.presets = {"T1": ["Factory/Init"] * 8}
    mode.last_pad_in_column_pressed = {"T1": (4, 0)}
    mode.current_address = "User/Stale"                      # browsed earlier
    mode.browser_active = False
    mode.save_pad_to_state = MagicMock()
    return mode, tmp_path


@pytest.mark.parametrize("button", [ROW_1, ROW_7])
def test_with_the_browser_closed_the_slot_keeps_its_name(presets, button):
    mode, folder = presets
    assert mode.on_button_pressed(button) is True
    assert mode.presets["T1"][4] == "Factory/Init"
    assert not (folder / "presets.json").exists()


@pytest.mark.parametrize("button", [ROW_1, ROW_7])
def test_with_the_browser_open_the_slot_is_named_and_saved(presets, button):
    mode, folder = presets
    mode.browser_active = True
    mode.current_address = "User/Bass"
    assert mode.on_button_pressed(button) is True
    assert mode.presets["T1"][4] == "User/Bass"
    assert json.loads((folder / "presets.json").read_text())["T1"][4] == "User/Bass"


def test_nothing_browsed_names_nothing(presets):
    mode, _ = presets
    mode.browser_active = True
    mode.current_address = None
    mode.on_button_pressed(ROW_1)
    assert mode.presets["T1"][4] == "Factory/Init"


def test_save_to_current_saves_the_sound_while_a_pad_is_held(presets):
    mode, _ = presets
    mode.app.steps_held = [0]
    mode.on_button_pressed(ROW_1)
    mode.save_pad_to_state.assert_called_once()


def test_play_is_handled_here(presets):
    mode, _ = presets
    mode.app.metro_sequencer_mode.sequencer_is_playing = False
    assert mode.on_button_pressed(push2_python.constants.BUTTON_PLAY) is True
    mode.app.metro_sequencer_mode.start_timeline.assert_called_once()
