"""Shift + a page button (the scene/triplet buttons 1/32t .. 1/8) on the metro
sequencer mutes or unmutes that track of the current instrument, without
changing the page shown. The mutes are MuteMode's, so the Mute page and
playback (refresh_sequencer_params) see the same state.
"""
from unittest.mock import MagicMock

import push2_python.constants
import pytest

import definitions
from definitions import TRACK_NAMES_METRO
from modes.metro_sequencer_mode import (
    MetroSequencerMode,
    MUTED_TRACK_ANIMATION,
    TRACK_COLORS,
    track_button_names,
)

SHIFT = push2_python.constants.BUTTON_SHIFT
PITCH, OCTAVE, VELOCITY, GATE = TRACK_NAMES_METRO[:4]


def all_active():
    return {name: True for name in TRACK_NAMES_METRO}


@pytest.fixture
def metro(app, mocker):
    mocker.patch.object(MetroSequencerMode, "initialize")
    app.queue = []
    app.steps_held = []
    app.mute_mode.tracks_active = {"INST1": all_active(), "INST2": all_active()}
    mode = MetroSequencerMode(app, settings=None, send_osc_func=app.send_osc)
    mode.current = "INST1"
    mode.get_current_instrument_short_name_helper = lambda: mode.current
    mode.instrument_sequencers = {"INST1": MagicMock(), "INST2": MagicMock()}
    mode.selected_track = PITCH
    mode.button_tie_pressed = False
    mode.button_gate_stack = False
    mode.button_1_8_pressed = False
    return mode


def shift_press(metro, button):
    metro.on_button_pressed(SHIFT)
    metro.on_button_pressed(button)
    metro.on_button_released(button)
    metro.on_button_released(SHIFT)


def button_for(track_name):
    return track_button_names[TRACK_NAMES_METRO.index(track_name)]


def last_color(push, button):
    calls = [c for c in push.buttons.set_button_color.call_args_list if c.args[0] == button]
    return calls[-1]


@pytest.mark.parametrize("track", TRACK_NAMES_METRO[:6])
def test_shift_and_a_page_button_mutes_that_track(metro, app, track):
    shift_press(metro, button_for(track))
    assert app.mute_mode.tracks_active["INST1"][track] is False
    others = [n for n in TRACK_NAMES_METRO if n != track]
    assert all(app.mute_mode.tracks_active["INST1"][n] for n in others)


def test_pressing_it_again_unmutes(metro, app):
    shift_press(metro, button_for(OCTAVE))
    shift_press(metro, button_for(OCTAVE))
    assert app.mute_mode.tracks_active["INST1"][OCTAVE] is True


def test_only_the_current_instrument_is_muted(metro, app):
    shift_press(metro, button_for(GATE))
    assert app.mute_mode.tracks_active["INST2"][GATE] is True


def test_muting_stays_on_the_page_shown(metro):
    shift_press(metro, button_for(VELOCITY))
    assert metro.selected_track == PITCH


def test_a_page_button_without_shift_still_changes_page(metro, app):
    metro.on_button_pressed(button_for(OCTAVE))
    assert metro.selected_track == OCTAVE
    assert app.mute_mode.tracks_active["INST1"][OCTAVE] is True


def test_muting_shows_a_notification(metro, app):
    shift_press(metro, button_for(VELOCITY))
    app.add_display_notification.assert_called_with("Velocity: muted")
    shift_press(metro, button_for(TRACK_NAMES_METRO[4]))
    app.add_display_notification.assert_called_with("Mutes Skips: muted")
    shift_press(metro, button_for(VELOCITY))
    app.add_display_notification.assert_called_with("Velocity: on")


def test_the_mute_reaches_playback(metro, app):
    metro.sequencer_is_playing = True
    seq = MagicMock()
    metro.instrument_sequencers = {"INST1": seq}
    metro.instrument_scale_edit_controls = {"INST1": [MagicMock(value=0.5)] + [MagicMock()] * 7}
    shift_press(metro, button_for(OCTAVE))
    metro.refresh_sequencer_params()
    assert seq.params.octave_track_active is False
    assert seq.params.pitch_track_active is True


def test_a_muted_track_s_button_pulses_gray(metro, push):
    shift_press(metro, button_for(OCTAVE))
    call = last_color(push, button_for(OCTAVE))
    assert call.args[1] == definitions.GRAY_DARK
    assert call.kwargs.get("animation") == MUTED_TRACK_ANIMATION
    velocity = last_color(push, button_for(VELOCITY))           # not muted: steady
    assert velocity.args[1] == definitions.GRAY_DARK
    assert "animation" not in velocity.kwargs


def test_the_shown_page_s_button_pulses_when_muted(metro, push):
    shift_press(metro, button_for(PITCH))
    call = last_color(push, button_for(PITCH))
    assert call.args[1] == TRACK_COLORS[PITCH]
    assert call.kwargs.get("animation") == MUTED_TRACK_ANIMATION


def test_unmuting_stops_the_pulse(metro, push):
    shift_press(metro, button_for(OCTAVE))
    shift_press(metro, button_for(OCTAVE))
    octave = last_color(push, button_for(OCTAVE))
    assert octave.args[1] == definitions.GRAY_DARK
    assert "animation" not in octave.kwargs
    pitch = last_color(push, button_for(PITCH))
    assert pitch.args[1] == TRACK_COLORS[PITCH]
    assert "animation" not in pitch.kwargs


def test_the_buttons_follow_the_instrument_shown(metro, app, push):
    app.mute_mode.tracks_active["INST2"][OCTAVE] = False
    metro.current = "INST2"
    metro.update_buttons()
    assert "animation" in last_color(push, button_for(OCTAVE)).kwargs
    metro.current = "INST1"
    metro.update_buttons()
    assert "animation" not in last_color(push, button_for(OCTAVE)).kwargs


def test_an_instrument_the_mute_page_has_not_seen_starts_unmuted(metro, app):
    metro.current = "INST3"
    metro.instrument_sequencers["INST3"] = MagicMock()
    assert metro.track_is_active(OCTAVE)
    shift_press(metro, button_for(OCTAVE))
    assert app.mute_mode.tracks_active["INST3"][OCTAVE] is False
    assert app.mute_mode.tracks_active["INST3"][PITCH] is True


def test_muted_buttons_pulse_slower_than_the_default():
    assert MUTED_TRACK_ANIMATION == push2_python.constants.ANIMATION_PULSING_HALF
    assert MUTED_TRACK_ANIMATION != definitions.DEFAULT_ANIMATION
