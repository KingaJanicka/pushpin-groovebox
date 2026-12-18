"""Shift + a track button mutes that track's gate (issue 232), without
going to the Mute page and without leaving the track shown."""
from unittest.mock import MagicMock

import pytest
import push2_python.constants as P

from definitions import TRACK_NAMES_METRO
from modes.instrument_selection_mode import InstrumentSelectionMode
from modes.metro_sequencer_mode import MetroSequencerMode
from modes.osc_mode import OSCMode

GATE = TRACK_NAMES_METRO[3]
TRACKS = [f"Pushpin {n}" for n in range(8)]


@pytest.fixture
def setup(app, mocker):
    mocker.patch.object(MetroSequencerMode, "initialize")
    mocker.patch.object(InstrumentSelectionMode, "initialize")
    app.mute_mode.tracks_active = {}
    metro = MetroSequencerMode(app, settings=None, send_osc_func=app.send_osc)
    app.metro_sequencer_mode = metro
    tracks = InstrumentSelectionMode(app, settings=None)
    tracks.instruments_info = [{"instrument_short_name": n, "color": "green"} for n in TRACKS]
    tracks.selected_instrument = 0
    tracks.select_instrument = MagicMock()
    return tracks, metro


def press(tracks, n, shift):
    tracks.app.shift_held = shift
    return tracks.on_button_pressed(tracks.instrument_button_names_a[n])


def test_shift_and_a_track_button_mutes_that_tracks_gate(setup, app):
    tracks, metro = setup
    assert press(tracks, 2, shift=True) is True
    assert app.mute_mode.tracks_active["Pushpin 2"][GATE] is False
    assert metro.gate_is_muted("Pushpin 2") and not metro.gate_is_muted("Pushpin 1")
    tracks.select_instrument.assert_not_called()               # still on the track shown
    assert app.shift_combo_used is True
    app.add_display_notification.assert_called_with("Trk 3: muted")


def test_again_unmutes_it(setup, app):
    tracks, metro = setup
    press(tracks, 2, shift=True)
    press(tracks, 2, shift=True)
    assert metro.gate_is_muted("Pushpin 2") is False
    app.add_display_notification.assert_called_with("Trk 3: playing")


def test_only_the_gate_is_muted(setup, app):
    tracks, _ = setup
    press(tracks, 5, shift=True)
    muted = [name for name, active in app.mute_mode.tracks_active["Pushpin 5"].items() if not active]
    assert muted == [GATE]


def test_without_shift_the_button_selects_the_track(setup, app):
    tracks, _ = setup
    press(tracks, 4, shift=False)
    tracks.select_instrument.assert_called_once_with(4)
    assert "Pushpin 4" not in app.mute_mode.tracks_active


def test_a_muted_tracks_button_is_dimmed(setup, app, push):
    tracks, _ = setup
    press(tracks, 1, shift=True)
    tracks.update_buttons()
    colors = {c.args[0]: c.args[1] for c in push.buttons.set_button_color.call_args_list}
    assert colors[tracks.instrument_button_names_a[1]] == "green_darker1"
    assert colors[tracks.instrument_button_names_a[0]] == "green"


def test_the_sequencer_plays_the_mute(setup, app):
    tracks, metro = setup
    press(tracks, 0, shift=True)
    seq = MagicMock()
    metro.instrument_sequencers = {"Pushpin 0": seq}
    metro.instrument_scale_edit_controls = {"Pushpin 0": [MagicMock(value=0.5)] + [MagicMock()] * 7}
    metro.sequencer_is_playing = True
    metro.refresh_sequencer_params()
    assert seq.params.gate_track_active is False


def test_shift_and_a_track_button_keeps_the_device_page(app, mocker):
    mocker.patch.object(OSCMode, "initialize")
    OSCMode.current_device_index_and_page = [0, 1]
    mode = OSCMode(app, settings=None)
    mode.update_current_device_page = MagicMock()
    app.shift_held = True
    mode.on_button_pressed(P.BUTTON_LOWER_ROW_3)
    mode.update_current_device_page.assert_not_called()
    app.shift_held = False
    mode.on_button_pressed(P.BUTTON_LOWER_ROW_3)
    mode.update_current_device_page.assert_called_once_with(new_page=0)
