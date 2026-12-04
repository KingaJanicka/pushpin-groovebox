"""While the Swing or Master encoder is turned, the track's box at the bottom of
the display says which volume and its value ("Post-Fader: 93", "Synth Vol: 80")
instead of "Trk 1  93 / 100", and goes back once the encoder is let go of
(#109)."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import push2_python.constants as B
import pytest

import definitions
from app import PyshaApp
from modes.instrument_selection_mode import InstrumentSelectionMode
from modes.osc_mode import OSCMode
from user_interface.recording_context import RecordingContext


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    c = Clock()
    monkeypatch.setattr("app.time.time", c)
    return c


def fake_app():
    """PyshaApp's readout methods on a stand-in (no JACK, no Push)."""
    fake = SimpleNamespace(volume_readout=None, volume_encoders_touched=set(),
                           volumes=[0.5] * 16, set_main_volumes=MagicMock())
    for name in ("show_volume_readout", "current_volume_readout", "note_volume_encoder_touch",
                 "adjust_track_volume_at"):
        setattr(fake, name, getattr(PyshaApp, name).__get__(fake))
    return fake


# ----------------------------------------------------------------- the app


def test_nothing_shows_until_a_volume_is_turned():
    assert fake_app().current_volume_readout() is None


def test_swing_shows_the_tracks_post_fader(clock):
    fake = fake_app()
    PyshaApp.adjust_track_volume(fake, SimpleNamespace(osc_in_port=1032), 3)
    assert fake.current_volume_readout() == (2, "Post-Fader: 53")


def test_a_readout_goes_after_the_last_click_without_a_touch(clock):
    fake = fake_app()
    fake.show_volume_readout(0, "Synth Vol: 80")
    clock.now += definitions.VOLUME_READOUT_AFTER_TURN - 0.1
    assert fake.current_volume_readout() == (0, "Synth Vol: 80")
    clock.now += 0.2
    assert fake.current_volume_readout() is None


def test_a_readout_stays_while_the_encoder_is_touched(clock):
    fake = fake_app()
    fake.note_volume_encoder_touch(B.ENCODER_MASTER_ENCODER, True)
    fake.show_volume_readout(0, "Synth Vol: 80")
    clock.now += 60                                       # a long, slow tweak
    assert fake.current_volume_readout() == (0, "Synth Vol: 80")


def test_letting_go_brings_the_box_back_shortly_after(clock):
    fake = fake_app()
    fake.note_volume_encoder_touch(B.ENCODER_SWING_ENCODER, True)
    fake.show_volume_readout(4, "Post-Fader: 70")
    clock.now += 60
    fake.note_volume_encoder_touch(B.ENCODER_SWING_ENCODER, False)
    assert fake.current_volume_readout() == (4, "Post-Fader: 70")
    clock.now += definitions.VOLUME_READOUT_AFTER_RELEASE + 0.01
    assert fake.current_volume_readout() is None


def test_other_encoders_touches_dont_hold_the_readout(clock):
    fake = fake_app()
    fake.note_volume_encoder_touch(B.ENCODER_TRACK1_ENCODER, True)
    assert fake.volume_encoders_touched == set()


# ------------------------------------------------------------ the encoders


@pytest.fixture
def osc_mode(app, mocker):
    mocker.patch.object(OSCMode, "initialize")
    return OSCMode(app, settings=None)


def test_master_shows_the_tracks_synth_volume(osc_mode, app):
    instrument = MagicMock(instrument_global_volume=0.8, osc_in_port=1033)
    app.instruments = {"INST1": instrument}
    app.shift_held = False
    osc_mode.on_encoder_rotated(B.ENCODER_MASTER_ENCODER, 1)
    app.show_volume_readout.assert_called_once_with(3, "Synth Vol: 80")


def test_shift_master_keeps_its_own_notification(osc_mode, app):
    app.shift_held = True
    osc_mode.on_encoder_rotated(B.ENCODER_MASTER_ENCODER, 1)
    app.adjust_master_volume.assert_called_once_with(1)
    app.show_volume_readout.assert_not_called()


# ------------------------------------------------------------- the display


def strip_labels(app, mocker, readout):
    mocker.patch.object(InstrumentSelectionMode, "create_instruments")
    mode = InstrumentSelectionMode(app, settings=None)
    mode.instruments_info = [
        {"instrument_name": f"Pushpin {i}", "instrument_short_name": f"Pushpin {i}",
         "color": definitions.COLORS_NAMES[i], "instrument_index": i}
        for i in range(8)
    ]
    mode.selected_instrument = 0
    app.volumes = [0.93] * 16
    app.instruments = {f"Pushpin {i}": SimpleNamespace(instrument_global_volume=1.0) for i in range(8)}
    app.current_volume_readout.return_value = readout
    ctx = RecordingContext()
    mode.update_display(ctx, 960, 160)
    return [c[1] for c in ctx.commands if c[0] == "show_text"]


def test_the_turned_tracks_box_shows_the_readout(app, mocker):
    labels = strip_labels(app, mocker, (2, "Post-Fader: 93"))
    assert labels[2] == "Post-Fader: 93"
    assert labels[0] == "Trk 1  93 / 100" and labels[3] == "Trk 4  93 / 100"


def test_with_no_readout_every_box_is_as_before(app, mocker):
    labels = strip_labels(app, mocker, None)
    assert labels == [f"Trk {i}  93 / 100" for i in range(1, 9)]
