"""Tests for MetroSequencerMode - the metronome/global-timeline sequencer.

initialize() builds SequencerMetro objects against the global timeline, so it is
patched out; the global timeline is mocked to keep transport calls side-effect free.
"""

import pytest
import os
import json
from unittest.mock import MagicMock, patch

from definitions import TRACK_NAMES_METRO
from sequencer.sequencer_params import INF_STEPS
from modes.metro_sequencer_mode import (
    MetroSequencerMode,
    TRACK_COLORS,
    track_button_names,
    _make_track_controls,
    _SCALE_ITEMS,
    _STEP_ITEMS,
)


@pytest.fixture
def metro(app, mocker):
    mocker.patch.object(MetroSequencerMode, "initialize")
    app.instrument_selection_mode.selected_instrument = 0
    mode = MetroSequencerMode(app, settings=None, send_osc_func=app.send_osc)
    # Set the instance attributes that initialize() would normally populate.
    mode.global_timeline = MagicMock()
    mode.instrument_sequencers = {"INST1": MagicMock()}
    mode.selected_track = TRACK_NAMES_METRO[0]
    mode.metro_seq_pad_state = {}
    mode.instrument_scale_edit_controls = {}
    mode.pads_press_time = [False] * 64
    mode.steps_held = []
    mode.show_scale_menu = False
    mode.sequencer_is_playing = False
    mode.draw_pads = True
    mode.disable_controls = False
    mode.playhead = 0
    return mode


def test_track_colors_cover_all_metro_tracks():
    assert set(TRACK_COLORS.keys()) == set(TRACK_NAMES_METRO)


def test_pad_ij_to_midi_note(metro):
    assert metro.pad_ij_to_midi_note((0, 0)) == 92
    assert metro.pad_ij_to_midi_note((7, 0)) == 36


def test_index_pad_roundtrip(metro):
    assert metro.index_to_pad_ij(0) == [7, 0]
    assert metro.ij_to_index(7, 0) == 0


def test_get_settings_to_save_is_empty(metro):
    assert metro.get_settings_to_save() == {}


def test_helpers_delegate(metro):
    assert metro.get_current_instrument_short_name_helper() == "INST1"


def test_start_stop_timeline_drive_global_timeline(metro):
    metro.start_timeline()
    metro.global_timeline.background.assert_called_once()
    metro.stop_timeline()
    metro.global_timeline.stop.assert_called_once()


def test_active_track_button_on_smoke(metro, push):
    metro.selected_track = TRACK_NAMES_METRO[0]
    metro.active_track_button_on()
    assert push.buttons.set_button_color.called


def test_new_instrument_selected_sets_default_track(metro):
    metro.new_instrument_selected()
    assert metro.selected_instrument == TRACK_NAMES_METRO[0]


# ---------------------------------------------------------------------------
# _SCALE_ITEMS / _STEP_ITEMS — module-level data extracted from initialize()
# ---------------------------------------------------------------------------

def test_scale_items_count_and_range():
    assert len(_SCALE_ITEMS) == 32
    values = [item["onselect"]["value"] for item in _SCALE_ITEMS]
    assert values == list(range(1, 33))
    assert _SCALE_ITEMS[0]["label"] == "1/32"
    assert _SCALE_ITEMS[-1]["label"] == "32/32"


def test_step_items_count_and_range():
    assert len(_STEP_ITEMS) == 64
    # 2 to 64, whose positions saved files use
    assert _STEP_ITEMS[0]["label"] == "2"
    assert _STEP_ITEMS[0]["onselect"]["value"] == 2
    assert _STEP_ITEMS[30]["label"] == "32"
    assert _STEP_ITEMS[30]["onselect"]["value"] == 32
    assert _STEP_ITEMS[31]["label"] == "33"
    assert _STEP_ITEMS[31]["onselect"]["value"] == 33
    assert _STEP_ITEMS[62]["label"] == "64"
    assert _STEP_ITEMS[62]["onselect"]["value"] == 64
    # Last: INF (never reset), after the others so saved positions still match
    assert _STEP_ITEMS[-1]["label"] == "INF"
    assert _STEP_ITEMS[-1]["onselect"]["value"] == INF_STEPS


# ---------------------------------------------------------------------------
# _make_track_controls() — builds the 8-control list for one instrument
# ---------------------------------------------------------------------------

def test_make_track_controls_returns_eight_controls():
    color_func = MagicMock(return_value="cyan")
    controls = _make_track_controls(color_func)
    assert len(controls) == 8


def test_make_track_controls_default_values():
    from osc_controls import OSCControl, ControlSpacer, OSCControlMenu
    color_func = MagicMock(return_value="cyan")
    controls = _make_track_controls(color_func)
    assert isinstance(controls[0], OSCControl), "index 0 should be Gate Len"
    assert isinstance(controls[1], ControlSpacer)
    assert isinstance(controls[2], OSCControlMenu), "index 2 should be Pages"
    assert isinstance(controls[3], OSCControlMenu), "index 3 should be Seq Time Scale"
    assert isinstance(controls[4], OSCControlMenu), "index 4 should be Seq Steps"
    assert isinstance(controls[5], OSCControlMenu), "index 5 should be Main Reset"
    assert isinstance(controls[6], OSCControlMenu), "index 6 should be Main Time Scale"
    assert isinstance(controls[7], OSCControlMenu), "index 7 should be Main Steps"
    assert controls[0].value == 0.5
    assert [c.label for c in controls[2:]] == ["1", "4/32", "INF", "On", "4/32", "INF"]


def test_shipped_scale_page_is_the_default_on_every_track(app, mocker):
    """A fresh image starts every track on the same SCALE page as a new track's."""
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(repo, "definitions", "instrument_listing.json")) as f:
        tracks = json.load(f)
    mocker.patch.object(MetroSequencerMode, "initialize")
    mode = MetroSequencerMode(app, settings=None, send_osc_func=app.send_osc)
    mode.scale_menu_filename = os.path.join(repo, "scale_menu_metro.json")
    mode.sequencer_is_playing = False
    mode.instrument_scale_edit_controls = {t: _make_track_controls(lambda: "cyan") for t in tracks}
    defaults = mode.get_scale_state()
    for controls in mode.instrument_scale_edit_controls.values():
        for i in (0, 6, 7):
            controls[i].value = 0          # so that only the file can set them
    mode.load_scale_state()
    # (with what clips saved without a timing play at: the defaults too, 4/32 and INF)
    assert mode.get_scale_state() == {t: v[:4] + [3, 63] + v[6:] for t, v in defaults.items()}

    mode.instrument_sequencers = {t: MagicMock() for t in tracks}
    app.mute_mode.tracks_active = {}
    mode.refresh_sequencer_params()
    for seq in mode.instrument_sequencers.values():
        p = seq.params
        assert (p.gate_len, p.seq_time_scale, p.pattern_len, p.main_seq_time_scale, p.main_pattern_len) == (
            0.5, 4, INF_STEPS, 4, INF_STEPS)


def test_make_track_controls_menu_labels():
    color_func = MagicMock(return_value="cyan")
    controls = _make_track_controls(color_func)
    assert controls[2].menu_label == "Pages"
    assert controls[3].menu_label == "Seq Time Scale"
    assert controls[4].menu_label == "Seq Steps"
    assert controls[5].menu_label == "Main Reset"
    assert controls[6].menu_label == "Main Time Scale"
    assert controls[7].menu_label == "Main Steps"


# ---------------------------------------------------------------------------
# _default_pad_state() — static helper
# ---------------------------------------------------------------------------

def test_default_pad_state_shape():
    state = MetroSequencerMode._default_pad_state()
    assert len(state) == 8, "should have 8 rows"
    assert all(len(row) == 8 for row in state), "each row should have 8 columns"


def test_default_pad_state_bottom_row_active():
    state = MetroSequencerMode._default_pad_state()
    assert all(v is True for v in state[7]), "bottom row should be all True"
    assert all(v is False for row in state[:7] for v in row), "top 7 rows should be all False"


def test_default_pad_state_returns_independent_lists():
    a = MetroSequencerMode._default_pad_state()
    b = MetroSequencerMode._default_pad_state()
    a[0][0] = True
    assert b[0][0] is False, "each call should return a new independent grid"


# ---------------------------------------------------------------------------
# _init_instrument() — per-instrument state initialisation
# ---------------------------------------------------------------------------

@pytest.fixture
def metro_for_init(app, mocker):
    """A MetroSequencerMode instance wired for _init_instrument() tests."""
    mocker.patch.object(MetroSequencerMode, "initialize")
    mode = MetroSequencerMode(app, settings=None, send_osc_func=app.send_osc)
    mode.instrument_sequencers = {}
    mode.metro_seq_pad_state = {}
    mode.instrument_scale_edit_controls = {}
    mode.playhead = 0
    mode.global_timeline = MagicMock()
    # Patch SequencerMetro so _init_instrument doesn't need real MIDI hardware.
    mocker.patch("modes.metro_sequencer_mode.SequencerMetro")
    return mode


def test_init_instrument_creates_sequencer(metro_for_init, app):
    from modes.metro_sequencer_mode import SequencerMetro
    metro_for_init._init_instrument("INST1")
    SequencerMetro.assert_called_once_with(
        app.instruments["INST1"],
        metro_for_init.sequencer_on_tick,
        metro_for_init.playhead,
        metro_for_init.send_osc_func,
        metro_for_init.global_timeline,
        app,
    )
    assert "INST1" in metro_for_init.instrument_sequencers


def test_init_instrument_creates_pad_state_for_all_tracks(metro_for_init):
    metro_for_init._init_instrument("INST1")
    pad_state = metro_for_init.metro_seq_pad_state["INST1"]
    assert set(pad_state.keys()) == set(TRACK_NAMES_METRO)
    for track_name, grid in pad_state.items():
        assert len(grid) == 8, f"{track_name}: should have 8 rows"
        assert all(len(row) == 8 for row in grid), f"{track_name}: each row should have 8 columns"


def test_init_instrument_pad_state_bottom_row_active(metro_for_init):
    metro_for_init._init_instrument("INST1")
    for track_name in TRACK_NAMES_METRO:
        grid = metro_for_init.metro_seq_pad_state["INST1"][track_name]
        assert all(v is True for v in grid[7]), \
            f"{track_name}: bottom row should start active"


def test_init_instrument_creates_scale_edit_controls(metro_for_init):
    metro_for_init._init_instrument("INST1")
    controls = metro_for_init.instrument_scale_edit_controls["INST1"]
    assert len(controls) == 8


def test_init_instrument_has_no_ratchets(metro_for_init):
    """Ratchets were only ever drawn (yellow), never played or saved, so they were removed."""
    metro_for_init._init_instrument("INST1")
    assert not hasattr(metro_for_init, "rachets")


def test_init_instrument_independent_pad_states(metro_for_init):
    metro_for_init._init_instrument("INST1")
    metro_for_init._init_instrument("INST2")
    grid1 = metro_for_init.metro_seq_pad_state["INST1"][TRACK_NAMES_METRO[0]]
    grid2 = metro_for_init.metro_seq_pad_state["INST2"][TRACK_NAMES_METRO[0]]
    grid1[0][0] = "modified"
    assert grid2[0][0] is False, "instruments should have independent pad state grids"


# ---------------------------------------------------------------------------
# refresh_sequencer_params() — SequencerParams snapshot from UI state
# ---------------------------------------------------------------------------

def test_refresh_sequencer_params_propagates_gate_mute(app, mocker):
    """Muting the gate track must reach SequencerParams.gate_track_active.

    Regression for the "gate_1" vs "gate" key mismatch: refresh_sequencer_params
    looked up "gate_1" in tracks_active, which is always missing (the actual key
    is TRACK_NAMES_METRO[3] == "gate"), so every lookup defaulted to True and
    mutes were silently ignored.
    """
    mocker.patch.object(MetroSequencerMode, "initialize")
    mode = MetroSequencerMode(app, settings=None, send_osc_func=app.send_osc)
    mode.sequencer_is_playing = False

    # Build real scale-edit controls so _menu_int can read from them.
    controls = _make_track_controls(lambda: "cyan")
    mode.instrument_scale_edit_controls = {"INST1": controls}

    seq_mock = MagicMock()
    mode.instrument_sequencers = {"INST1": seq_mock}

    # Set up mute_mode: gate track is muted for INST1.
    app.mute_mode.tracks_active = {
        "INST1": {name: True for name in TRACK_NAMES_METRO}
    }
    app.mute_mode.tracks_active["INST1"]["gate"] = False

    mode.refresh_sequencer_params()

    params = seq_mock.params
    assert params.gate_track_active is False, (
        "muting the gate track should set gate_track_active=False in SequencerParams"
    )


def test_refresh_sequencer_params_active_when_not_muted(app, mocker):
    mocker.patch.object(MetroSequencerMode, "initialize")
    mode = MetroSequencerMode(app, settings=None, send_osc_func=app.send_osc)
    mode.sequencer_is_playing = True

    controls = _make_track_controls(lambda: "cyan")
    mode.instrument_scale_edit_controls = {"INST1": controls}

    seq_mock = MagicMock()
    mode.instrument_sequencers = {"INST1": seq_mock}

    app.mute_mode.tracks_active = {
        "INST1": {name: True for name in TRACK_NAMES_METRO}
    }

    mode.refresh_sequencer_params()

    params = seq_mock.params
    assert params.gate_track_active is True
    assert params.sequencer_is_playing is True


def test_refresh_sequencer_params_propagates_pitch_and_octave_mutes(app, mocker):
    mocker.patch.object(MetroSequencerMode, "initialize")
    mode = MetroSequencerMode(app, settings=None, send_osc_func=app.send_osc)
    mode.sequencer_is_playing = True
    mode.instrument_scale_edit_controls = {"INST1": _make_track_controls(lambda: "cyan")}
    seq_mock = MagicMock()
    mode.instrument_sequencers = {"INST1": seq_mock}
    app.mute_mode.tracks_active = {"INST1": {name: True for name in TRACK_NAMES_METRO}}
    app.mute_mode.tracks_active["INST1"]["pitch"] = False

    mode.refresh_sequencer_params()
    assert seq_mock.params.pitch_track_active is False
    assert seq_mock.params.octave_track_active is True

    app.mute_mode.tracks_active["INST1"]["pitch"] = True
    app.mute_mode.tracks_active["INST1"]["octave"] = False
    mode.refresh_sequencer_params()
    assert seq_mock.params.pitch_track_active is True
    assert seq_mock.params.octave_track_active is False


@pytest.mark.parametrize("track, field", [
    ("velocity", "velocity_track_active"),
    ("mutes_skips", "mutes_skips_track_active"),
    ("lock_scale", "lock_scale_track_active"),
])
def test_refresh_sequencer_params_propagates_other_track_mutes(app, mocker, track, field):
    mocker.patch.object(MetroSequencerMode, "initialize")
    mode = MetroSequencerMode(app, settings=None, send_osc_func=app.send_osc)
    mode.sequencer_is_playing = True
    mode.instrument_scale_edit_controls = {"INST1": _make_track_controls(lambda: "cyan")}
    seq_mock = MagicMock()
    mode.instrument_sequencers = {"INST1": seq_mock}
    app.mute_mode.tracks_active = {"INST1": {name: True for name in TRACK_NAMES_METRO}}

    mode.refresh_sequencer_params()
    assert getattr(seq_mock.params, field) is True

    app.mute_mode.tracks_active["INST1"][track] = False
    mode.refresh_sequencer_params()
    assert getattr(seq_mock.params, field) is False


def test_refresh_sequencer_params_passes_inf_steps(app, mocker):
    """Turning Seq Steps / Main Steps all the way up reaches INF."""
    mocker.patch.object(MetroSequencerMode, "initialize")
    mode = MetroSequencerMode(app, settings=None, send_osc_func=app.send_osc)
    mode.sequencer_is_playing = True
    controls = _make_track_controls(lambda: "cyan")
    mode.instrument_scale_edit_controls = {"INST1": controls}
    seq_mock = MagicMock()
    mode.instrument_sequencers = {"INST1": seq_mock}
    app.mute_mode.tracks_active = {"INST1": {}}

    controls[4].update_value(10000)
    controls[7].update_value(10000)
    mode.refresh_sequencer_params()

    assert seq_mock.params.pattern_len == INF_STEPS
    assert seq_mock.params.main_pattern_len == INF_STEPS
