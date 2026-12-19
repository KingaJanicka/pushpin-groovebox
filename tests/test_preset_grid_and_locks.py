"""Small fixes from the code review.

- issue 191: the preset grid dims a pad by its own slot (row), not by the
  slot numbered like its column.
- issue 192: turning a browser encoder to another entry resets every deeper
  level, not only some of them.
- issue 193: DELETE on a held step clears all LOCKS_PER_DEVICE p-locks of
  every device, not only the first 16.
"""
from unittest.mock import MagicMock

import push2_python.constants
import pytest

import definitions
from modes.preset_selection_mode import PresetSelectionMode
from sequencer.sequencer_metro import LOCKS_PER_DEVICE, STEPS_PER_STAGE, SequencerMetro

TRACKS = [f"T{n}" for n in range(8)]


@pytest.fixture
def presets(app, mocker):
    mocker.patch.object(PresetSelectionMode, "initialize")
    mode = PresetSelectionMode(app, settings=None)
    ism = app.instrument_selection_mode
    ism.get_current_instrument_short_name.return_value = "T0"
    ism.instruments_info = [{"instrument_short_name": name, "color": "green"} for name in TRACKS]
    mode.presets = {name: ["Factory/Init"] * 8 for name in TRACKS}
    mode.last_pad_in_column_pressed = {name: (7, j) for j, name in enumerate(TRACKS)}
    mode.state = [0] * 8
    return mode


def pad_colors(mode):
    return mode.push.pads.set_pads_color.call_args.args[0]


# --- issue 191 ------------------------------------------------------------------

def test_only_the_empty_slots_pad_is_dimmed(presets):
    presets.presets["T2"][5] = None
    presets.update_pads()
    colors = pad_colors(presets)
    dimmed = [(i, j) for i in range(8) for j in range(8) if colors[i][j].endswith("_darker1")]
    assert dimmed == [(5, 2)]


def test_a_full_column_isnt_dimmed_by_another_slot(presets):
    presets.presets["T3"][0] = ""                      # slot 0 of track 3 only
    presets.update_pads()
    colors = pad_colors(presets)
    assert [colors[i][3] for i in range(1, 8) if colors[i][3].endswith("_darker1")] == []
    assert colors[0][3] == "green_darker1"


def test_the_slot_a_track_is_on_is_white_even_when_empty(presets):
    presets.presets["T2"] = [None] * 8
    presets.last_pad_in_column_pressed["T2"] = (3, 2)
    presets.update_pads()
    column = [row[2] for row in pad_colors(presets)]
    assert column == ["green_darker1"] * 3 + [definitions.WHITE] + ["green_darker1"] * 4


# --- issue 192 ------------------------------------------------------------------

@pytest.fixture
def deep_browser(presets):
    def level(depth):
        if depth == 0:
            return {f"p{n}": f"p{n}" for n in range(3)}
        return {f"d{n}": level(depth - 1) for n in range(3)}
    presets.patches = level(7)
    presets.browser_active = True
    return presets


ENCODERS = [getattr(push2_python.constants, f"ENCODER_TRACK{n}_ENCODER") for n in range(1, 9)]


@pytest.mark.parametrize("encoder", range(7))
def test_a_new_entry_resets_every_deeper_level(deep_browser, encoder):
    deep_browser.state = [0] * 8
    for level in range(encoder + 1, 8):
        deep_browser.state[level] = 2
    deep_browser.on_encoder_rotated(ENCODERS[encoder], 10)       # 1.0: the next entry
    assert int(deep_browser.state[encoder]) == 1
    assert deep_browser.state[encoder + 1:] == [0] * (7 - encoder)


def test_a_turn_within_the_same_entry_keeps_the_deeper_levels(deep_browser):
    deep_browser.state = [0, 2, 2, 2, 2, 2, 2, 2]
    deep_browser.on_encoder_rotated(ENCODERS[0], 1)              # 0.1: still entry 0
    assert deep_browser.state[1:] == [2] * 7


# --- issue 193 ------------------------------------------------------------------

@pytest.fixture
def seq(app):
    s = SequencerMetro.__new__(SequencerMetro)
    s.app = app
    s.locks = [[[None] * LOCKS_PER_DEVICE for _ in range(17)] for _ in range(64)]
    return s


def test_delete_clears_every_lockable_parameter_of_the_stage(seq):
    for step in range(STEPS_PER_STAGE, 2 * STEPS_PER_STAGE):     # stage 1
        seq.locks[step][3][LOCKS_PER_DEVICE - 1] = 0.5
        seq.locks[step][16][16] = 0.25
        seq.locks[step][0][0] = 0.75
    seq.clear_all_locks_for_step(1)
    assert all(v is None for step in seq.locks for device in step for v in device)


def test_delete_leaves_other_stages_alone(seq):
    seq.locks[0][3][17] = 0.5
    seq.locks[2 * STEPS_PER_STAGE][3][17] = 0.5
    seq.clear_all_locks_for_step(1)
    assert seq.locks[0][3][17] == 0.5
    assert seq.locks[2 * STEPS_PER_STAGE][3][17] == 0.5
    assert len(seq.locks[STEPS_PER_STAGE][3]) == LOCKS_PER_DEVICE
