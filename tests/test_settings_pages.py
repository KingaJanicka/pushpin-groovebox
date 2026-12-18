"""SettingsMode's three pages: what the encoders and buttons change, how a
MIDI device choice is applied once the knob settles, and drawing each page
(issue 221: settings_mode was the least-tested mode)."""
from unittest.mock import MagicMock

import pytest
import push2_python.constants as P

import definitions
import modes.settings_mode as settings_module
from modes.settings_mode import SettingsMode
from user_interface.recording_context import RecordingContext

ENC = [getattr(P, f"ENCODER_TRACK{n}_ENCODER") for n in range(1, 9)]
ROW = [getattr(P, f"BUTTON_UPPER_ROW_{n}") for n in range(1, 9)]
INPUTS = ["Keys", "Pads", "Drums"]
OUTPUTS = ["Synth A", "Synth B"]


@pytest.fixture
def settings(app, push):
    push.encoders.available_names = list(ENC)
    app.available_midi_in_device_names = list(INPUTS)
    app.available_midi_out_device_names = list(OUTPUTS)
    app.midi_in = app.midi_out = app.notes_midi_in = None
    app.midi_in_tmp_device_idx = app.midi_out_tmp_device_idx = None
    app.notes_midi_in_tmp_device_idx = None
    app.midi_in_channel, app.midi_out_channel = 0, 0
    app.actual_frame_rate = 30
    app.update_note = ""
    melodic = app.melodic_mode
    melodic.root_midi_note = 60
    melodic.use_poly_at = False
    melodic.channel_at_range_start, melodic.channel_at_range_end = 40, 120
    melodic.poly_at_max_range, melodic.poly_at_curve_bending = 40, 50
    melodic.note_number_to_name.return_value = "C4"
    melodic.get_poly_at_curve.return_value = [min(i, 127) for i in range(128)]
    melodic.latest_channel_at_value = melodic.latest_poly_at_value = (0, 0)
    melodic.latest_velocity_value = (0, 0)
    melodic.last_time_at_params_edited = None
    mode = SettingsMode(app, settings=None)
    mode.installed_version = "v1.2.3"
    return mode


def on_page(mode, page):
    mode.current_page = page
    return mode


# --- page 0: performance -------------------------------------------------------------

@pytest.mark.parametrize("encoder, setter, attribute", [
    (0, "set_root_midi_note", "root_midi_note"),
    (2, "set_channel_at_range_start", "channel_at_range_start"),
    (3, "set_channel_at_range_end", "channel_at_range_end"),
    (4, "set_poly_at_max_range", "poly_at_max_range"),
    (5, "set_poly_at_curve_bending", "poly_at_curve_bending"),
])
def test_performance_encoders_nudge_their_setting(settings, encoder, setter, attribute):
    melodic = settings.app.melodic_mode
    assert on_page(settings, 0).on_encoder_rotated(ENC[encoder], 3) is True
    getattr(melodic, setter).assert_called_once_with(getattr(melodic, attribute) + 3)


def test_aftertouch_mode_only_flips_on_a_big_turn(settings):
    melodic, pads = settings.app.melodic_mode, settings.app.push.pads
    on_page(settings, 0)
    settings.on_encoder_rotated(ENC[1], 2)                  # too small
    assert melodic.use_poly_at is False
    settings.on_encoder_rotated(ENC[1], 3)
    assert melodic.use_poly_at is True
    pads.set_polyphonic_aftertouch.assert_called_once()
    settings.on_encoder_rotated(ENC[1], -3)
    assert melodic.use_poly_at is False
    pads.set_channel_aftertouch.assert_called_once()


def test_performance_buttons(settings):
    melodic, pads = settings.app.melodic_mode, settings.app.push.pads
    on_page(settings, 0)
    assert settings.on_button_pressed(ROW[0]) is True
    melodic.set_root_midi_note.assert_called_once_with(61)
    settings.on_button_pressed(ROW[1])
    assert melodic.use_poly_at is True
    pads.set_polyphonic_aftertouch.assert_called_once()
    settings.on_button_pressed(ROW[1])
    assert melodic.use_poly_at is False
    pads.set_channel_aftertouch.assert_called_once()


# --- page 1: MIDI ----------------------------------------------------------------------

@pytest.mark.parametrize("encoder, pending, names", [
    (0, "midi_in_tmp_device_idx", INPUTS),
    (2, "midi_out_tmp_device_idx", OUTPUTS),
    (5, "notes_midi_in_tmp_device_idx", INPUTS),
])
def test_a_device_knob_picks_from_none_to_the_last_and_clamps(settings, encoder, pending, names):
    on_page(settings, 1)
    settings.on_encoder_rotated(ENC[encoder], 1)            # from "None" (-1) to the first
    assert getattr(settings.app, pending) == 0
    settings.on_encoder_rotated(ENC[encoder], 10)
    assert getattr(settings.app, pending) == len(names) - 1
    settings.on_encoder_rotated(ENC[encoder], -10)
    assert getattr(settings.app, pending) == -1               # "None"


def test_a_device_knob_starts_from_the_open_device(settings):
    settings.app.midi_in = MagicMock()
    settings.app.midi_in.name = "Pads"
    on_page(settings, 1).on_encoder_rotated(ENC[0], 1)
    assert settings.app.midi_in_tmp_device_idx == 2          # Pads, then one on: Drums


@pytest.mark.parametrize("button, pending, names", [
    (0, "midi_in_tmp_device_idx", INPUTS),
    (2, "midi_out_tmp_device_idx", OUTPUTS),
    (5, "notes_midi_in_tmp_device_idx", INPUTS),
])
def test_a_device_button_steps_through_and_wraps_to_none(settings, button, pending, names):
    on_page(settings, 1)
    seen = []
    for _ in range(len(names) + 1):
        assert settings.on_button_pressed(ROW[button]) is True
        seen.append(getattr(settings.app, pending))
    assert seen == list(range(len(names))) + [-1]


def test_midi_channel_controls(settings):
    app = on_page(settings, 1).app
    settings.on_encoder_rotated(ENC[1], 2)
    app.set_midi_in_channel.assert_called_once_with(2, wrap=False)
    settings.on_encoder_rotated(ENC[3], -1)
    app.set_midi_out_channel.assert_called_once_with(-1, wrap=False)
    settings.on_button_pressed(ROW[1])
    app.set_midi_in_channel.assert_called_with(1, wrap=True)
    settings.on_button_pressed(ROW[3])
    app.set_midi_out_channel.assert_called_with(1, wrap=True)


def test_rerun_midi_setup(settings):
    on_page(settings, 1).on_button_pressed(ROW[6])
    settings.app.on_midi_push_connection_established.assert_called_once()


# --- applying a device once the knob settles ------------------------------------------

@pytest.mark.parametrize("pending, encoder, setter", [
    ("midi_in_tmp_device_idx", 0, "set_midi_in_device_by_index"),
    ("midi_out_tmp_device_idx", 2, "set_midi_out_device_by_index"),
    ("notes_midi_in_tmp_device_idx", 5, "set_notes_midi_in_device_by_index"),
])
def test_a_device_choice_waits_for_the_knob_to_rest(settings, monkeypatch, pending, encoder, setter):
    now = [1000.0]
    monkeypatch.setattr(settings_module.time, "time", lambda: now[0])
    setattr(settings.app, pending, 1)
    settings.encoders_state[ENC[encoder]]["last_message_received"] = now[0]

    settings.check_for_delayed_actions()                    # still turning
    getattr(settings.app, setter).assert_not_called()

    now[0] += definitions.DELAYED_ACTIONS_APPLY_TIME + 0.1
    settings.check_for_delayed_actions()
    getattr(settings.app, setter).assert_called_once_with(1)
    assert getattr(settings.app, pending) is None


# --- page 2: about -----------------------------------------------------------------------

def test_about_buttons(settings, monkeypatch):
    on_page(settings, 2)
    assert settings.on_button_pressed(ROW[0]) is True
    settings.app.save_current_settings_to_file.assert_called_once()
    assert settings.on_button_pressed(ROW[4]) is True
    settings.app.wifi_mode.open.assert_called_once()
    pressed = []
    monkeypatch.setattr(settings_module, "run_sw_update", lambda mode: pressed.append(mode))
    settings.on_button_pressed(ROW[2])
    assert pressed == [settings]


def test_about_encoders_do_nothing_but_keep_the_turn(settings):
    assert on_page(settings, 2).on_encoder_rotated(ENC[0], 5) is True


# --- pages, lights and drawing ---------------------------------------------------------

def test_activate_starts_on_the_first_page_and_reads_the_version_once(settings, monkeypatch):
    settings.installed_version = None
    monkeypatch.setattr(settings_module, "release_name", lambda: "v9.9.9")
    settings.current_page = 2
    settings.activate()
    assert settings.current_page == 0 and settings.installed_version == "v9.9.9"


def test_deactivate_turns_the_row_off(settings, push):
    settings.deactivate()
    colors = {c.args[0]: c.args[1] for c in push.buttons.set_button_color.call_args_list}
    assert all(colors[b] == definitions.OFF_BTN_COLOR for b in ROW)


@pytest.mark.parametrize("page, lit", [(0, 2), (1, 6), (2, 2)])
def test_each_page_lights_its_buttons(settings, push, page, lit):
    on_page(settings, page).update_buttons()
    white = [c.args[0] for c in push.buttons.set_button_color.call_args_list
             if c.args[1] == definitions.WHITE]
    assert len(white) >= 1 and len(set(white)) <= lit


@pytest.mark.parametrize("page", [0, 1, 2])
def test_every_page_draws(settings, page):
    settings.app.midi_in = MagicMock()
    settings.app.midi_in.name = "Keys"
    settings.app.midi_in_tmp_device_idx = 1                  # a choice still settling
    ctx = RecordingContext()
    on_page(settings, page).update_display(ctx, 960, 160)
    assert ctx.commands


# --- the software update -----------------------------------------------------------------

def test_sw_update_makes_one_button_and_presses_it(settings, monkeypatch):
    buttons = []

    class FakeButton:
        def __init__(self, restart):
            self.restart, self.presses = restart, 0
            buttons.append(self)

        def press(self):
            self.presses += 1

    monkeypatch.setattr(settings_module.updater, "UpdateButton", FakeButton)
    settings_module.run_sw_update(settings)
    settings_module.run_sw_update(settings)
    assert len(buttons) == 1 and buttons[0].presses == 2
    settings.app.queue = []
    buttons[0].restart("update")
    assert len(settings.app.queue) == 1
    settings.app.queue.pop().close()


def test_a_failed_switch_says_so_and_doesnt_restart(settings, monkeypatch):
    import asyncio
    saved, restarted = [], []
    monkeypatch.setattr(settings_module.shutdown, "save_on_exit", lambda app: saved.append(app))
    monkeypatch.setattr(settings_module, "restart_program", lambda: restarted.append(True))
    settings.update_button = MagicMock()
    update = MagicMock()
    update.switch.side_effect = settings_module.updater.UpdateError("Not enough space")
    asyncio.run(settings_module.finish_sw_update(settings, update))
    assert saved == [settings.app] and restarted == []
    settings.update_button.say.assert_called_once_with("Not enough space")
