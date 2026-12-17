"""Finding the next step when stages are skipped (issue 183).

The step search used to recurse until it found a playable step; with every
stage skipped it never did, and raised RecursionError on the clock thread on
every tick. It is now a bounded loop, and a track with nothing playable stays
put and plays nothing.
"""
from unittest.mock import MagicMock, patch

import pytest

from sequencer.sequencer_metro import STEPS_PER_STAGE, SequencerMetro
from sequencer.sequencer_params import SequencerParams


def skip_row(stages):
    """A mutes/skips track with the skip pad (row 0) set on ``stages``."""
    track = [False] * 64
    for stage in stages:
        track[stage * STEPS_PER_STAGE] = True
        track[stage * STEPS_PER_STAGE + 7] = True     # 100% probability
    return track


@pytest.fixture
def seq(app):
    s = SequencerMetro.__new__(SequencerMetro)
    s.app = app
    s.name = "INST1"
    instrument = MagicMock()
    instrument.slots = []
    app.instruments = {"INST1": instrument}
    s.locks = [[[None] * 18 for _ in range(17)] for _ in range(64)]
    # One gate pad per stage: steps 0, 8, 16, ...
    s.gate = [i % STEPS_PER_STAGE == 0 for i in range(64)]
    s.pitch = [0] * 64
    s.octave = [4] * 64
    s.velocity = [7] * 64
    s.lock_scale = [7] * 64
    s.mutes_skips = skip_row([])
    s.track_lengths = {}
    s.stages_advanced = 0
    s.step_index = 0
    s.next_step_index = 0
    s.prev_step_index = 0
    s.controls_to_reset = []
    s.main_ticks_to_reset = 0
    s.seq_ticks_to_reset = 0
    s.timeline = MagicMock()
    s.timeline.current_time = 0.0
    s.params = SequencerParams(sequencer_is_playing=True)
    return s


def test_every_stage_skipped_does_not_recurse(seq):
    seq.mutes_skips = skip_row(range(8))
    seq.reset_index()
    seq.increment_index()
    seq.increment_next_step_index()
    seq.increment_previous_step_index()
    assert seq.step_index == 0
    assert seq.next_step_index == 0


def test_every_stage_skipped_plays_nothing(seq):
    seq.mutes_skips = skip_row(range(8))
    seq.reset_index()
    assert seq.nothing_playable
    with patch("sequencer.sequencer_metro.random.randint", return_value=1):
        seq.evaluate_and_play_notes()
    seq.timeline.play_note.assert_not_called()


def test_the_whole_tick_survives_every_stage_skipped(seq):
    seq.mutes_skips = skip_row(range(8))
    for _ in range(40):
        seq.seq_playhead_update()
    seq.timeline.play_note.assert_not_called()


def test_a_track_that_can_play_again_plays_again(seq):
    seq.mutes_skips = skip_row(range(8))
    seq.reset_index()
    seq.mutes_skips = skip_row([])
    seq.reset_index()
    assert not seq.nothing_playable
    with patch("sequencer.sequencer_metro.random.randint", return_value=1):
        seq.evaluate_and_play_notes()
    seq.timeline.play_note.assert_called_once()


def test_skipped_stages_are_stepped_over(seq):
    seq.mutes_skips = skip_row([1, 2])
    seq.increment_index()
    assert seq.step_index == 3 * STEPS_PER_STAGE
    seq.increment_next_step_index()
    assert seq.next_step_index == 4 * STEPS_PER_STAGE


def test_the_search_wraps_round(seq):
    seq.step_index = 7 * STEPS_PER_STAGE
    seq.increment_index()
    assert seq.step_index == 0


def test_only_the_current_step_playable_finds_itself(seq):
    seq.mutes_skips = skip_row([s for s in range(8) if s != 3])
    seq.step_index = 3 * STEPS_PER_STAGE
    assert seq.find_playable_step(seq.step_index) == 3 * STEPS_PER_STAGE
    seq.increment_index()
    assert seq.step_index == 3 * STEPS_PER_STAGE


def test_previous_step_goes_back(seq):
    seq.step_index = 2 * STEPS_PER_STAGE
    seq.increment_previous_step_index()
    assert seq.prev_step_index == 1 * STEPS_PER_STAGE


def test_a_muted_skips_track_skips_nothing(seq):
    seq.mutes_skips = skip_row(range(8))
    seq.params = SequencerParams(sequencer_is_playing=True, mutes_skips_track_active=False)
    seq.increment_index()
    assert seq.step_index == STEPS_PER_STAGE
