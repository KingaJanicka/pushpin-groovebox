"""Tied steps (#177): a step tied to the one before holds its note on.

Surge got a second note-on for the held note, then the first one's note-off just
into the step, which ended the note there; and the overlap was a fixed 0.3 beats,
which ended before the next step at slower time scales.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from sequencer.scheduler import Scheduler
from sequencer.sequencer_metro import Gate, SequencerMetro
from sequencer.sequencer_params import INF_STEPS, SequencerParams

ON, TIE, OFF = Gate.ON, Gate.TIE, Gate.OFF
BEAT = 0.5                       # seconds, at 120 BPM


def play(app, gates, pitches, plays_surge=True, time_scale=4):
    """Play ``gates`` (one pulse a stage) with ``pitches``, once through.
    What the synth got: ("on" | "off", beat, note)."""
    clock = SimpleNamespace(t=0.0)
    timeline = Scheduler(120, realtime_priority=0, now=lambda: clock.t)
    timeline._thread = object()
    timeline._anchor = (0.0, 0)
    log = []
    device = MagicMock()
    device.note_on.side_effect = lambda n, v, c: log.append(("on", round(clock.t / BEAT, 3), n))
    device.note_off.side_effect = lambda n, c: log.append(("off", round(clock.t / BEAT, 3), n))
    app.instruments = {"INST1": SimpleNamespace(
        midi_out_device=device, plays_surge=plays_surge, slots=[], engine=None, devices=[])}

    seq = SequencerMetro.__new__(SequencerMetro)
    seq.app, seq.name, seq.timeline = app, "INST1", timeline
    per_stage = lambda values, fill: [v for s in range(8) for v in [values[s] if s < len(values) else fill] * 8]
    seq.pitch, seq.octave, seq.velocity = per_stage(pitches, 0), [5] * 64, [6] * 64
    seq.gate = [Gate.NONE] * 64
    for stage in range(8):
        seq.gate[stage * 8] = gates[stage] if stage < len(gates) else OFF
    seq.mutes_skips, seq.lock_scale = [False] * 64, [7] * 64
    seq.locks = [[[None]] for _ in range(64)]
    seq.track_lengths, seq.controls_to_reset = {}, []
    seq.held_pitch = seq.held_octave = seq.held_velocity = seq.held_lock_scale = None
    seq.nothing_playable = False
    seq.seq_ticks_to_reset = seq.main_ticks_to_reset = 0
    seq.params = SequencerParams(sequencer_is_playing=True, gate_len=0.5, seq_time_scale=time_scale,
                                 pattern_len=INF_STEPS, main_pattern_len=INF_STEPS,
                                 mutes_skips_track_active=False)
    timeline.every_step_tick(seq.seq_playhead_update)
    end = len(gates) * time_scale / 16 * BEAT
    while True:
        wait = timeline.run_due()
        if wait == 0.0:
            continue
        if clock.t + wait > end:
            return log
        clock.t += wait


def test_a_tied_note_is_held_not_played_again(app):
    assert play(app, [ON, TIE, OFF], [0, 0]) == [("on", 0.0, 60), ("off", 0.375, 60)]


def test_a_run_of_ties_is_one_note(app):
    assert play(app, [ON, TIE, TIE, TIE, OFF], [0] * 4) == [("on", 0.0, 60), ("off", 0.875, 60)]


@pytest.mark.parametrize("time_scale", [1, 4, 8, 16, 32])
def test_ties_hold_at_every_time_scale(app, time_scale):
    log = play(app, [ON, TIE, OFF], [0, 0], time_scale=time_scale)
    assert [e[0] for e in log] == ["on", "off"]
    assert log[1][1] > time_scale / 16                      # into the tied step


def test_another_pitch_overlaps_the_note_before(app):
    # For Surge's legato and portamento: the new note starts before the old ends
    log = play(app, [ON, TIE, OFF], [0, 7])
    assert log == [("on", 0.0, 60), ("on", 0.25, 67), ("off", 0.3, 60), ("off", 0.375, 67)]


def test_mono2k_still_gets_both_notes(app):
    # It counts a note's note-ons and plays the tie itself (test_m2k_slide)
    log = play(app, [ON, TIE, OFF], [0, 0], plays_surge=False)
    assert [e[0] for e in log] == ["on", "on", "off", "off"]


def test_a_tie_after_a_rest_plays(app):
    assert play(app, [ON, OFF, TIE, OFF], [0, 0, 0]) == [
        ("on", 0.0, 60), ("off", 0.125, 60), ("on", 0.5, 60), ("off", 0.625, 60)]


def test_steps_that_are_not_tied_play_again(app):
    assert [e[0] for e in play(app, [ON, ON, OFF], [0, 0])] == ["on", "off", "on", "off"]


def test_extend_note_only_holds_that_note_on_that_device():
    s = Scheduler(120, realtime_priority=0, now=lambda: 0.0)
    a, b = MagicMock(), MagicMock()
    s.play_note(60, 100, 0.25, a)
    assert not s.extend_note(61, 1, a)
    assert not s.extend_note(60, 1, b)
    assert s.extend_note(60, 1, a)
    assert [n[0] for n in s._note_offs] == [48]
    assert s.extend_note(60, 0.1, a)                         # never cut shorter
    assert [n[0] for n in s._note_offs] == [48]
