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
    MUTED_TRACK_COLOR,
    TRACK_COLORS,
    UNMUTED_TRACK_COLOR,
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
    mode.instrument_sequencers = {"INST1": MagicMock(pages=1), "INST2": MagicMock(pages=1)}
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
    seq = MagicMock(pages=1)
    metro.instrument_sequencers = {"INST1": seq}
    metro.instrument_scale_edit_controls = {"INST1": [MagicMock(value=0.5)] + [MagicMock()] * 7}
    shift_press(metro, button_for(OCTAVE))
    metro.refresh_sequencer_params()
    assert seq.params.octave_track_active is False
    assert seq.params.pitch_track_active is True


def test_a_muted_track_s_button_is_dark_gray_and_steady(metro, push):
    shift_press(metro, button_for(OCTAVE))
    octave = last_color(push, button_for(OCTAVE))
    assert octave.args[1] == MUTED_TRACK_COLOR == definitions.GRAY_DARK
    assert "animation" not in octave.kwargs
    velocity = last_color(push, button_for(VELOCITY))           # not muted
    assert velocity.args[1] == UNMUTED_TRACK_COLOR
    assert "animation" not in velocity.kwargs


def test_unmuted_pages_are_brighter_than_muted_ones():
    assert UNMUTED_TRACK_COLOR == definitions.GRAY_MID
    unmuted = definitions.get_color_rgb(UNMUTED_TRACK_COLOR)
    muted = definitions.get_color_rgb(MUTED_TRACK_COLOR)
    lighter_dimmed = definitions.get_color_rgb(definitions.GRAY_LIGHT + "_darker1")
    # Brighter than the gray it replaced, and than the muted gray
    assert sum(unmuted) > sum(lighter_dimmed) > sum(muted)
    # On the Push: its palette is set up from COLORS_NAMES
    assert UNMUTED_TRACK_COLOR in definitions.COLORS_NAMES


def test_the_shown_page_s_button_is_its_dimmed_colour_when_muted(metro, push):
    shift_press(metro, button_for(PITCH))
    call = last_color(push, button_for(PITCH))
    assert call.args[1] == TRACK_COLORS[PITCH] + "_darker1"
    assert "animation" not in call.kwargs


@pytest.mark.parametrize("track", TRACK_NAMES_METRO[:6])
def test_every_page_has_a_dimmed_colour_on_the_push(track):
    assert TRACK_COLORS[track] + "_darker1" in definitions.COLORS_NAMES


def test_unmuting_lights_the_button_mid_gray_again(metro, push):
    shift_press(metro, button_for(OCTAVE))
    shift_press(metro, button_for(OCTAVE))
    assert last_color(push, button_for(OCTAVE)).args[1] == UNMUTED_TRACK_COLOR


def test_unmuting_the_shown_page_lights_its_full_colour(metro, push):
    shift_press(metro, button_for(PITCH))
    shift_press(metro, button_for(PITCH))
    pitch = last_color(push, button_for(PITCH))
    assert pitch.args[1] == TRACK_COLORS[PITCH] + "_bright"
    assert "animation" not in pitch.kwargs


def test_the_buttons_follow_the_instrument_shown(metro, app, push):
    app.mute_mode.tracks_active["INST2"][OCTAVE] = False
    metro.current = "INST2"
    metro.update_buttons()
    assert last_color(push, button_for(OCTAVE)).args[1] == MUTED_TRACK_COLOR
    metro.current = "INST1"
    metro.update_buttons()
    assert last_color(push, button_for(OCTAVE)).args[1] == UNMUTED_TRACK_COLOR


def test_an_instrument_the_mute_page_has_not_seen_starts_unmuted(metro, app):
    metro.current = "INST3"
    metro.instrument_sequencers["INST3"] = MagicMock(pages=1)
    assert metro.track_is_active(OCTAVE)
    shift_press(metro, button_for(OCTAVE))
    assert app.mute_mode.tracks_active["INST3"][OCTAVE] is False
    assert app.mute_mode.tracks_active["INST3"][PITCH] is True



def test_gray_mid_is_added_after_the_instrument_colours():
    # Instruments take COLORS_NAMES[i % 8]: a new colour mustn't shift them
    assert definitions.COLORS_NAMES[:8] == [
        definitions.ORANGE, definitions.YELLOW, definitions.TURQUOISE, definitions.LIME,
        definitions.RED, definitions.PINK, definitions.PURPLE, definitions.BLUE,
    ]
    assert definitions.GRAY_MID in definitions.COLORS_NAMES
    assert definitions.get_color_rgb(definitions.GRAY_MID) == [140, 140, 140]


def test_the_push_palette_fits():
    # app.on_midi_push_connection_established numbers the palette from 0;
    # the Push has 128 entries
    assert len(definitions.COLORS_NAMES) <= 128


def test_the_shown_page_is_at_full_brightness(metro, push):
    metro.active_track_button_on()
    assert last_color(push, button_for(PITCH)).args[1] == TRACK_COLORS[PITCH] + "_bright"


@pytest.mark.parametrize("track", TRACK_NAMES_METRO[:6])
def test_every_page_has_a_full_brightness_colour_on_the_push(track):
    bright = TRACK_COLORS[track] + "_bright"
    assert bright in definitions.COLORS_NAMES
    rgb = definitions.get_color_rgb(bright)
    assert max(rgb) == 255
    # Same hue: every channel scaled by the same amount (within rounding)
    original = definitions.get_color_rgb(TRACK_COLORS[track])
    scale = 255 / max(original)
    assert all(abs(b - o * scale) <= 0.5 for b, o in zip(rgb, original))


def test_black_has_no_brighter_version():
    assert definitions.get_color_rgb(definitions.BLACK + "_bright") == [0, 0, 0]


def test_muted_orange_has_less_green_than_orange_scaled_down():
    # The Push's LEDs lean green when dim: (89, 49, 0) looked green (#233)
    red, green, blue = definitions.get_color_rgb(TRACK_COLORS[OCTAVE] + "_darker1")
    full_red, full_green, _ = definitions.get_color_rgb(TRACK_COLORS[OCTAVE])
    assert 0 < green / red < 0.7 * full_green / full_red
    assert blue == 0 and red < full_red / 2                  # still dim
