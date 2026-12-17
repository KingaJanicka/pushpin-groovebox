"""PyshaApp's MIDI handlers.

Track definitions number their MIDI channels from 0, as mido does (issue 190):
the notes input showed track N the notes for track N-1 (and track 1 none),
and send_midi sent on channel -1 for track 1.

The MIDI in handler runs on mido's thread (issue 189): on stop/songpos it
reset the clock once per track and drew the pads over USB from that thread.
"""
from unittest.mock import MagicMock

import mido
import pytest

from app import PyshaApp


@pytest.fixture
def pysha():
    app = PyshaApp.__new__(PyshaApp)
    app.melodic_mode = MagicMock(name="melodic")
    app.rhythmic_mode = MagicMock(name="rhythmic")
    app.active_modes = [app.melodic_mode]
    app.instrument_selection_mode = MagicMock()
    app.notes_midi_in = MagicMock()
    app.notes_midi_in.name = "Keys"
    return app


def track_channel(app, channel):
    app.instrument_selection_mode.get_current_instrument_info.return_value = {"midi_channel": channel}


# --- issue 190 ------------------------------------------------------------------

def test_notes_on_track_1s_channel_show_on_track_1(pysha):
    track_channel(pysha, 0)
    msg = mido.Message("note_on", channel=0, note=60, velocity=100)
    pysha.notes_midi_in_handler(msg)
    pysha.melodic_mode.on_midi_in.assert_called_once_with(msg, source="Keys")


def test_notes_for_another_track_dont_show(pysha):
    track_channel(pysha, 1)
    pysha.notes_midi_in_handler(mido.Message("note_on", channel=0, note=60, velocity=100))
    pysha.melodic_mode.on_midi_in.assert_not_called()


@pytest.mark.parametrize("channel, expected", [(0, 0), (5, 5), (-1, 0)])
def test_send_midi_uses_the_tracks_channel(pysha, channel, expected):
    track_channel(pysha, channel)
    pysha.midi_out_channel = -1                        # "the instrument's channel"
    pysha.midi_out = MagicMock()
    pysha.send_midi(mido.Message("note_on", channel=9, note=60))
    assert pysha.midi_out.send.call_args.args[0].channel == expected


# --- issue 189 ------------------------------------------------------------------

@pytest.fixture
def transport(pysha):
    names = ["T1", "T2", "T3"]
    metro = MagicMock()
    metro.get_all_distinct_instrument_short_names_helper.return_value = names
    metro.instrument_sequencers = {name: MagicMock() for name in names}
    pysha.metro_sequencer_mode = metro
    pysha.global_timeline = MagicMock()
    pysha.instrument_selection_mode.instruments_info = []
    pysha.instruments = {}
    pysha.push = MagicMock()
    pysha.pads_need_update = False
    return pysha


@pytest.mark.parametrize("message", [mido.Message("stop"), mido.Message("songpos", pos=0)])
def test_stop_resets_the_clock_once_and_every_track(transport, message):
    transport.midi_in_handler(message)
    transport.global_timeline.reset.assert_called_once()
    for seq in transport.metro_sequencer_mode.instrument_sequencers.values():
        seq.reset_index.assert_called_once()
        assert seq.next_step_index == 0


def test_stop_leaves_the_pads_to_the_main_loop(transport):
    transport.midi_in_handler(mido.Message("stop"))
    assert transport.pads_need_update is True
    transport.metro_sequencer_mode.update_pads_to_seq_state.assert_not_called()
    transport.metro_sequencer_mode.update_pads.assert_not_called()
    transport.push.pads.assert_not_called()


def test_start_and_stop_set_playing(transport):
    transport.midi_in_handler(mido.Message("start"))
    assert transport.metro_sequencer_mode.sequencer_is_playing is True
    transport.midi_in_handler(mido.Message("stop"))
    assert transport.metro_sequencer_mode.sequencer_is_playing is False


def test_one_tracks_error_doesnt_stop_the_others(transport):
    seqs = transport.metro_sequencer_mode.instrument_sequencers
    seqs["T1"].reset_index.side_effect = RuntimeError("boom")
    transport.midi_in_handler(mido.Message("stop"))
    seqs["T2"].reset_index.assert_called_once()
    transport.global_timeline.reset.assert_called_once()
