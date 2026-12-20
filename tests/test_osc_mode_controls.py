"""OSCMode's buttons, encoders and drawing (issue 221: osc_mode was half untested)."""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import push2_python.constants as P

from modes.osc_device import page_after
from modes.osc_mode import OSCMode
from user_interface.recording_context import RecordingContext

UPPER = [getattr(P, f"BUTTON_UPPER_ROW_{n}") for n in range(1, 9)]
LOWER = [getattr(P, f"BUTTON_LOWER_ROW_{n}") for n in range(1, 9)]
ENC = [getattr(P, f"ENCODER_TRACK{n}_ENCODER") for n in range(1, 9)]


def fake_device(label, slot, pages=2):
    dev = MagicMock(name=label)
    dev.label, dev.slot, dev.page = label, slot, 0
    dev.get_next_prev_pages.side_effect = lambda: (dev.page > 0, dev.page + 1 < pages)
    dev.set_page.side_effect = lambda page: setattr(dev, "page", page)
    return dev


@pytest.fixture
def track():
    osc, filt, amp = fake_device("Osc", 0), fake_device("Filter", 1), fake_device("Amp", 9)
    inst = MagicMock(name="INST1")
    inst.current_devices = [osc, filt]
    inst.devices = [[osc], [filt]] + [[]] * 7 + [[amp]]
    inst.devices_modulation = [amp]
    inst.instrument_global_volume = 0.5
    inst.osc_in_port = 1032
    return SimpleNamespace(inst=inst, osc=osc, filt=filt, amp=amp)


@pytest.fixture
def mode(app, mocker, track):
    mocker.patch.object(OSCMode, "initialize")
    OSCMode.current_device_index_and_page = [0, 0]
    OSCMode.instrument_page = 0
    m = OSCMode(app, settings=None)
    app.instruments = {"INST1": track.inst}
    app.osc_mode = m
    app.steps_held = []
    app.metro_sequencer_mode.show_scale_menu = False
    app.tempo = 120
    app.is_mode_active.return_value = False
    return m


# --- buttons ------------------------------------------------------------------------------

def test_an_upper_button_picks_its_device_on_page_0(mode, track):
    assert mode.on_button_pressed(UPPER[1]) is True
    assert mode.current_device_index_and_page == [1, 0]
    assert track.filt.page == 0


def test_the_selected_devices_button_turns_its_page(mode, track):
    mode.on_button_pressed(UPPER[0])                          # Osc, already selected: next page
    assert mode.current_device_index_and_page == [0, 1]
    mode.on_button_pressed(UPPER[0])                          # and back
    assert mode.current_device_index_and_page == [0, 0]


def test_a_button_past_the_pages_devices_does_nothing(mode):
    assert mode.on_button_pressed(UPPER[5]) is True
    assert mode.current_device_index_and_page == [0, 0]


def test_the_page_buttons_leave_the_devices_page(mode, track):
    """They choose the sequencer's page (MetroSequencerMode)."""
    for button in (P.BUTTON_PAGE_RIGHT, P.BUTTON_PAGE_LEFT):
        assert mode.on_button_pressed(button) is None
        assert mode.current_device_index_and_page == [0, 0]


def test_the_devices_button_reaches_every_page():
    """Forward and round: back if it could, else on, never got to a third."""
    device = MagicMock()
    device.get_next_prev_pages.side_effect = lambda: (device.page > 0, device.page < 2)
    seen = []
    device.page = 0
    for _ in range(4):
        device.page = page_after(device, device.page)
        seen.append(device.page)
    assert seen == [1, 2, 0, 1]


def test_a_lower_button_goes_back_to_page_0(mode, track):
    mode.current_device_index_and_page = [0, 1]
    mode.on_button_pressed(LOWER[2])
    assert mode.current_device_index_and_page[1] == 0


def test_left_and_right_switch_the_instrument_page(mode, track):
    assert mode.on_button_pressed(P.BUTTON_RIGHT) is True
    assert mode.instrument_page == 1
    assert mode.get_current_instrument_page_devices() == [track.amp]
    mode.on_button_pressed(P.BUTTON_LEFT)
    assert mode.instrument_page == 0
    assert track.inst.update_current_devices.call_count == 4


def test_the_scale_menu_keeps_the_device_buttons(mode, app):
    app.metro_sequencer_mode.show_scale_menu = True
    assert mode.on_button_pressed(UPPER[1]) is None
    assert mode.current_device_index_and_page == [0, 0]


# --- encoders -----------------------------------------------------------------------------

def test_tempo(mode, app):
    mode.on_encoder_rotated(P.ENCODER_TEMPO_ENCODER, 3)
    assert app.tempo == 123 and app.global_timeline.tempo == 123
    app.add_display_notification.assert_called_with("Tempo: 123")


def test_master_turns_the_tracks_volume(mode, app, track):
    mode.on_encoder_rotated(P.ENCODER_MASTER_ENCODER, 1)
    track.inst.set_global_volume.assert_called_once()
    app.show_volume_readout.assert_called_once()
    assert app.show_volume_readout.call_args.args[0] == 2      # (port 1032: track 3's readout slot)


def test_shift_and_master_turn_the_master_volume(mode, app, track):
    app.shift_held = True
    mode.on_encoder_rotated(P.ENCODER_MASTER_ENCODER, -2)
    app.adjust_master_volume.assert_called_once_with(-2)
    assert app.shift_combo_used is True
    track.inst.set_global_volume.assert_not_called()


def test_a_track_encoder_goes_to_the_device(mode, app, track):
    mode.on_encoder_rotated(ENC[3], 1)
    track.osc.on_encoder_rotated.assert_called_once_with(ENC[3], 1)
    app.metro_sequencer_mode.on_encoder_rotated.assert_not_called()


@pytest.mark.parametrize("held, scale", [([0], False), ([], True)])
def test_a_held_step_or_the_scale_menu_sends_it_to_the_sequencer(mode, app, track, held, scale):
    app.steps_held = held
    app.metro_sequencer_mode.show_scale_menu = scale
    mode.on_encoder_rotated(ENC[3], 1)
    app.metro_sequencer_mode.on_encoder_rotated.assert_called_once_with(ENC[3], 1)
    track.osc.on_encoder_rotated.assert_not_called()


def test_an_encoder_error_is_logged_and_the_turn_kept(mode, track, caplog):
    track.osc.on_encoder_rotated.side_effect = RuntimeError("bad device")
    assert mode.on_encoder_rotated(ENC[0], 1) is True
    assert "on_encoder_rotated failed" in caplog.text


def test_touch_goes_to_the_mod_matrix_and_release_to_audio_in(mode, track):
    track.osc.label = "Mod Matrix"
    mode.on_encoder_touched(ENC[6])
    track.osc.on_encoder_touched.assert_called_once_with(ENC[6])
    mode.on_encoder_released(ENC[6])
    track.osc.on_encoder_released.assert_not_called()
    track.osc.label = "Audio In"
    mode.on_encoder_released(ENC[6])
    track.osc.on_encoder_released.assert_called_once_with(ENC[6])


# --- drawing ------------------------------------------------------------------------------

def test_drawing_shows_the_tabs_and_the_device(mode, track):
    ctx = RecordingContext()
    mode.update_display(ctx, 960, 160)
    track.osc.draw.assert_called_once_with(ctx)
    assert ctx.commands                                          # the tabs


def test_the_settings_page_covers_it(mode, app, track):
    app.is_mode_active.return_value = True
    mode.update_display(RecordingContext(), 960, 160)
    track.osc.draw.assert_not_called()
