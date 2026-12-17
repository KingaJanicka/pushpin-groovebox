"""Per-page track lengths on the metro sequencer.

On any page but the gate page, Shift + a pad sets how many stages (pad
columns) that page's track plays before looping. A shortened track counts
stages on its own, so it loops before the gate track does (e.g. a 3-stage
octave track against an 8-stage gate track). A full-length track follows the
gate track's stage, as every track did before lengths.
"""
import asyncio
import json
from unittest.mock import MagicMock, patch

import push2_python.constants
import pytest

import definitions
from definitions import TRACK_NAMES_METRO
from modes import metro_sequencer_mode
from modes.metro_sequencer_mode import MetroSequencerMode
from sequencer import sequencer_metro
from sequencer.sequencer_metro import (
    LENGTH_TRACKS,
    STAGES,
    SequencerMetro,
    stages_between,
)
from sequencer.sequencer_params import SequencerParams

PITCH, OCTAVE, VELOCITY, GATE, MUTES, LOCK_SCALE = TRACK_NAMES_METRO[:6]


def per_stage(values):
    """A 64-step track holding ``values[stage]`` on all 8 steps of each stage
    (how the pads write pitch, octave, velocity and lock scale)."""
    return [v for v in values for _ in range(8)]


@pytest.fixture
def seq(app):
    s = SequencerMetro.__new__(SequencerMetro)
    s.app = app
    s.name = "INST1"
    instrument = MagicMock()
    instrument.slots = []
    app.instruments = {"INST1": instrument}
    s.locks = [[[None] * 18 for _ in range(17)] for _ in range(64)]
    # One pulse per stage: steps 0, 8, 16, ... 56
    s.gate = [True if i % 8 == 0 else False for i in range(64)]
    s.pitch = per_stage([0, 2, 4, 5, 7, 9, 11, 12])
    s.octave = per_stage([0, 1, 2, 3, 4, 5, 6, 7])
    s.velocity = per_stage([7] * 8)
    s.mutes_skips = [False] * 64
    s.lock_scale = per_stage([7] * 8)
    s.controls_to_reset = []
    s.timeline = MagicMock()
    s.params = SequencerParams(sequencer_is_playing=True)
    s.track_lengths = {}
    s.reset_index()
    return s


def octaves_played(seq, stages):
    """The octave each of the next ``stages`` stages plays, from a reset."""
    seq.reset_index()
    played = []
    for _ in range(stages):
        played.append(seq.note_for_step(seq.params)[1])
        seq.increment_index()
        seq.increment_next_step_index()
    return played


# ---------------------------------------------------------------------------
# SequencerMetro
# ---------------------------------------------------------------------------

def test_every_track_is_full_length_by_default(seq):
    for name in LENGTH_TRACKS:
        assert seq.get_track_length(name) == STAGES
    assert seq.get_track_length(GATE) == STAGES


def test_full_length_octave_follows_the_gate_stages(seq):
    assert octaves_played(seq, 10) == [0, 1, 2, 3, 4, 5, 6, 7, 0, 1]


def test_shortened_octave_loops_before_the_gate_track(seq):
    seq.set_track_length(OCTAVE, 3)
    assert octaves_played(seq, 10) == [0, 1, 2, 0, 1, 2, 0, 1, 2, 0]


def test_shortened_track_keeps_looping_across_the_gate_tracks_wrap(seq):
    # Polymetric: a 3-stage track doesn't jump back when the 8-stage gate
    # track wraps; 8 stages in it's on its 3rd stage (index 2), then index 0.
    seq.set_track_length(OCTAVE, 3)
    assert octaves_played(seq, 11)[8:] == [2, 0, 1]


def test_only_the_shortened_track_loops_early(seq):
    seq.set_track_length(OCTAVE, 2)
    seq.reset_index()
    pitches = []
    for _ in range(4):
        pitches.append(seq.note_for_step(seq.params)[0])
        seq.increment_index()
    assert pitches == [0, 2, 4, 5]


def test_a_reset_brings_shortened_tracks_back_to_their_first_stage(seq):
    seq.set_track_length(OCTAVE, 3)
    octaves_played(seq, 5)
    seq.reset_index()
    assert seq.note_for_step(seq.params)[1] == 0


def test_skipped_stages_still_move_a_shortened_track(seq):
    # Stage 1 is skipped: the gate goes 0 -> 2, the 4-stage octave track too
    seq.set_track_length(OCTAVE, 4)
    seq.mutes_skips[8] = True
    assert octaves_played(seq, 4) == [0, 2, 3, 0]


def test_a_shortened_mutes_track_skips_by_its_own_stage(seq):
    # A 2-stage mutes/skips track with its stage 1 skipped: every other stage
    # of the gate track is skipped
    seq.set_track_length(MUTES, 2)
    seq.mutes_skips[8] = True
    seq.reset_index()
    steps = []
    for _ in range(4):
        steps.append(seq.step_index)
        seq.increment_index()
    assert steps == [0, 16, 32, 48]


def test_a_shortened_mutes_track_reads_probability_from_its_own_stage(seq):
    seq.set_track_length(MUTES, 1)
    seq.mutes_skips[1 + 3] = True                   # stage 0: probability 3
    seq.reset_index()
    seq.increment_index()                            # gate stage 1, mutes stage 0
    assert seq.probability_for_step(seq.params) == 3


def test_a_shortened_lock_scale_track_loops(seq):
    seq.lock_scale = per_stage([7, 0, 7, 0, 7, 0, 7, 0])
    seq.set_track_length(LOCK_SCALE, 1)
    seq.reset_index()
    seq.increment_index()                            # gate stage 1
    assert seq.lock_scale_for_step(seq.params) == 1


@pytest.mark.parametrize("length, expected", [(0, 1), (-3, 1), (12, 8), ("5", 5)])
def test_set_track_length_clamps_to_one_to_eight_stages(seq, length, expected):
    seq.set_track_length(PITCH, length)
    assert seq.get_track_length(PITCH) == expected


def test_the_gate_track_has_no_length_to_set(seq):
    seq.set_track_length(GATE, 3)
    assert seq.get_track_length(GATE) == STAGES


def test_bad_lengths_are_ignored(seq):
    seq.set_track_length(PITCH, None)
    seq.set_track_length(PITCH, "x")
    assert seq.get_track_length(PITCH) == STAGES


def test_set_track_length_replaces_the_dict_the_clock_thread_reads(seq):
    before = seq.track_lengths
    seq.set_track_length(PITCH, 4)
    assert seq.track_lengths is not before
    assert before == {}


@pytest.mark.parametrize("from_index, to_index, expected", [
    (0, 1, 0),       # next pulse of the same stage
    (0, 8, 1),
    (7, 8, 1),
    (0, 24, 3),      # two stages skipped
    (56, 0, 1),      # the gate track wrapping
    (8, 9, 0),
    (8, 8, 8),       # all the way round to the same step
    (9, 8, 8),       # round to an earlier pulse of the same stage
])
def test_stages_between(from_index, to_index, expected):
    assert stages_between(from_index, to_index) == expected


# ---------------------------------------------------------------------------
# Clip state: lengths are part of the pattern
# ---------------------------------------------------------------------------

def test_full_lengths_are_not_written_to_the_clip(seq):
    assert "track_lengths" not in seq.get_state()


def test_shortened_lengths_are_written_to_the_clip(seq):
    seq.set_track_length(OCTAVE, 3)
    seq.set_track_length(PITCH, 8)
    assert seq.get_state()["track_lengths"] == {OCTAVE: 3}


def test_lengths_load_with_the_clip(seq, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    seq.set_track_length(VELOCITY, 5)
    with open(seq.get_state_filename(1), "w") as f:
        json.dump(seq.get_state(), f)
    seq.set_track_length(VELOCITY, 8)
    seq.set_track_length(PITCH, 2)                   # not in clip 1
    seq.load_state(clip=1)
    assert seq.get_track_length(VELOCITY) == 5
    assert seq.get_track_length(PITCH) == STAGES


def test_a_clip_saved_before_lengths_loads_full_length(seq, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    state = seq.get_state()
    with open(seq.get_state_filename(0), "w") as f:
        json.dump(state, f)
    seq.set_track_length(OCTAVE, 3)
    seq.load_state(clip=0)
    assert seq.get_track_length(OCTAVE) == STAGES


# ---------------------------------------------------------------------------
# MetroSequencerMode: Shift + pad
# ---------------------------------------------------------------------------

def pad_n(column, row_from_bottom=0):
    return 36 + row_from_bottom * 8 + column


def pad_ij(column, row_from_bottom=0):
    return (7 - row_from_bottom, column)


def run_queue(app):
    async def drain():
        for coro in app.queue:
            await coro
        app.queue.clear()
    asyncio.run(drain())


@pytest.fixture
def metro(app, mocker, seq):
    mocker.patch.object(MetroSequencerMode, "initialize")
    app.queue = []
    app.steps_held = []
    mode = MetroSequencerMode(app, settings=None, send_osc_func=app.send_osc)
    mode.get_current_instrument_short_name_helper = lambda: "INST1"
    mode.instrument_sequencers = {"INST1": seq}
    mode.metro_seq_pad_state = {
        "INST1": {name: MetroSequencerMode._default_pad_state() for name in TRACK_NAMES_METRO}
    }
    mode.instrument_scale_edit_controls = {"INST1": []}
    mode.pads_press_time = [False] * 64
    mode.steps_held = []
    mode.button_tie_pressed = False
    mode.button_gate_stack = False
    mode.draw_pads = True
    return mode


def press_with_shift(metro, column, row_from_bottom=3):
    metro.on_button_pressed(push2_python.constants.BUTTON_SHIFT)
    metro.on_pad_pressed(pad_n(column, row_from_bottom), pad_ij(column, row_from_bottom), 127)
    run_queue(metro.app)
    metro.on_pad_released(pad_n(column, row_from_bottom), pad_ij(column, row_from_bottom), 0)
    metro.on_button_released(push2_python.constants.BUTTON_SHIFT)


@pytest.mark.parametrize("track", LENGTH_TRACKS)
def test_shift_and_a_pad_sets_the_pages_length(metro, seq, track):
    metro.selected_track = track
    press_with_shift(metro, column=2)
    assert seq.get_track_length(track) == 3
    for other in LENGTH_TRACKS:
        if other != track:
            assert seq.get_track_length(other) == STAGES


def test_shift_and_the_last_column_is_full_length_again(metro, seq):
    metro.selected_track = OCTAVE
    press_with_shift(metro, column=1)
    press_with_shift(metro, column=7)
    assert seq.get_track_length(OCTAVE) == STAGES


def test_setting_a_length_does_not_edit_the_step(metro, seq):
    metro.selected_track = OCTAVE
    before = [row[:] for row in metro.metro_seq_pad_state["INST1"][OCTAVE]]
    octave_before = list(seq.octave)
    press_with_shift(metro, column=4, row_from_bottom=6)
    assert metro.metro_seq_pad_state["INST1"][OCTAVE] == before
    assert seq.octave == octave_before


def test_setting_a_length_does_not_hold_a_step_for_p_locks(metro):
    metro.selected_track = PITCH
    metro.on_button_pressed(push2_python.constants.BUTTON_SHIFT)
    metro.on_pad_pressed(pad_n(2), pad_ij(2), 127)
    assert metro.steps_held == []
    assert metro.app.steps_held == []
    run_queue(metro.app)
    metro.on_pad_released(pad_n(2), pad_ij(2), 0)
    assert metro.length_pads_held == frozenset()


def test_shift_on_the_gate_page_still_ties_and_sets_no_length(metro, seq):
    metro.selected_track = GATE
    metro.on_button_pressed(push2_python.constants.BUTTON_SHIFT)
    metro.on_pad_pressed(pad_n(2), pad_ij(2), 127)    # a lit step: Shift ties it
    run_queue(metro.app)
    assert metro.metro_seq_pad_state["INST1"][GATE][7][2] == "Tie"
    for name in LENGTH_TRACKS:
        assert seq.get_track_length(name) == STAGES


def test_a_pad_without_shift_edits_the_step(metro, seq):
    metro.selected_track = OCTAVE
    metro.on_pad_pressed(pad_n(4, 6), pad_ij(4, 6), 127)
    run_queue(metro.app)
    assert seq.octave[4 * 8] == 6
    assert seq.get_track_length(OCTAVE) == STAGES


def pad_colors(push):
    return push.pads.set_pads_color.call_args[0][0]


def test_pads_past_the_length_are_dim(metro, seq, push):
    metro.selected_track = OCTAVE
    seq.set_track_length(OCTAVE, 3)
    metro.update_pads()
    bottom_row = pad_colors(push)[7]
    assert bottom_row[5] == definitions.GRAY_DARK    # an octave step, not played
    assert bottom_row[2] != definitions.GRAY_DARK


def test_the_playhead_shows_the_shortened_tracks_own_stage(metro, seq, push):
    metro.selected_track = OCTAVE
    seq.set_track_length(OCTAVE, 3)
    seq.reset_index()
    for _ in range(4):                               # gate stage 4, octave stage 1
        seq.increment_index()
    metro.update_pads()
    bottom_row = pad_colors(push)[7]                 # lit pads show the playhead
    assert bottom_row[1] == definitions.PINK
    assert bottom_row[4] != definitions.PINK


def lock_stage(seq, column):
    for pulse in range(8):
        seq.locks[column * 8 + pulse][0][0] = 0.5


@pytest.mark.parametrize("track", [GATE, OCTAVE])
def test_full_length_pages_mark_locked_stages_white(metro, seq, push, track):
    metro.selected_track = track
    lock_stage(seq, 2)
    metro.update_pads()
    assert pad_colors(push)[7][2] == definitions.WHITE
    assert pad_colors(push)[7][3] != definitions.WHITE


def test_a_shorter_layer_marks_locked_stages_dimmer(metro, seq, push):
    # Locks play on the gate's stages; this layer's playhead drifts from them
    metro.selected_track = OCTAVE
    seq.set_track_length(OCTAVE, 5)
    lock_stage(seq, 2)
    lock_stage(seq, 6)
    metro.update_pads()
    bottom_row = pad_colors(push)[7]
    assert bottom_row[2] == definitions.GRAY_MID
    assert bottom_row[3] == metro_sequencer_mode.TRACK_COLORS[OCTAVE]   # no locks: its own colour
    assert bottom_row[6] == definitions.GRAY_DARK        # past the length: not played here
    assert definitions.WHITE not in [c for row in pad_colors(push) for c in row]


def pad_animations(push):
    return push.pads.set_pads_color.call_args[0][1]


def test_a_locked_gate_step_blinks_white_over_its_own_colour(metro, seq, push):
    metro.selected_track = GATE
    lock_stage(seq, 2)
    metro.update_pads()
    assert pad_colors(push)[7][2] == definitions.WHITE
    assert pad_animations(push)[7][2] == (
        metro_sequencer_mode.LOCKED_STEP_ANIMATION,
        metro_sequencer_mode.TRACK_COLORS[GATE],
    )
    assert metro_sequencer_mode.LOCKED_STEP_ANIMATION == (
        push2_python.constants.ANIMATION_BLINKING_HALF
    )


def test_unlocked_steps_and_the_playhead_dont_blink(metro, seq, push):
    metro.selected_track = GATE
    lock_stage(seq, 0)                               # the playhead's stage
    metro.update_pads()
    static = push2_python.constants.ANIMATION_STATIC
    assert pad_colors(push)[7][0] == definitions.PINK
    assert pad_animations(push)[7][0] == static
    blinking = [a for row in pad_animations(push) for a in row if a != static]
    colours = [c for row in pad_colors(push) for c in row]
    assert len(blinking) == colours.count(definitions.WHITE)


@pytest.mark.parametrize("length, lock_color", [
    (STAGES, definitions.WHITE),
    (5, metro_sequencer_mode.SHORT_LAYER_LOCK_COLOR),
])
def test_other_pages_blink_locks_over_the_layers_colour(metro, seq, push, length, lock_color):
    metro.selected_track = OCTAVE
    seq.set_track_length(OCTAVE, length)
    lock_stage(seq, 2)
    metro.update_pads()
    assert pad_colors(push)[7][2] == lock_color
    assert pad_animations(push)[7][2] == (
        metro_sequencer_mode.LOCKED_STEP_ANIMATION,
        metro_sequencer_mode.TRACK_COLORS[OCTAVE],
    )
    assert pad_animations(push)[7][3] == push2_python.constants.ANIMATION_STATIC


def test_switching_pages_resends_a_blink_against_the_new_colour(metro, seq, push):
    # push2_python skips a pad sent with the same colour and animation; the
    # colour the blink alternates with isn't part of that check
    push.pads.pad_ij_to_pad_n = lambda i, j: 36 + (7 - i) * 8 + j
    lock_stage(seq, 2)
    metro.selected_track = GATE
    metro.update_pads()
    sent = {36 + 2: "the gate page's blink", 36 + 3: "an unchanged pad"}
    push.pads.current_pads_state = sent
    metro.selected_track = OCTAVE
    metro.update_pads()
    assert 36 + 2 not in sent                        # forgotten: resent
    assert 36 + 3 in sent
