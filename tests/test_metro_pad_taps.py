"""Pad taps on the metro sequencer's pages.

Issue 188: a pad's press edit was queued for the main loop but its release
edit ran at once, so a quick tap's release could be handled before its
press: a tap to turn a step off was ignored. Both are now queued, in order,
and the press edit gets the time and held pads of the press itself.

Issue 195: two pads pressed together in a pitch column.
"""
from unittest.mock import MagicMock

import asyncio
import pytest

from definitions import TRACK_NAMES_METRO
from modes.metro_sequencer_mode import MetroSequencerMode
from sequencer.sequencer_metro import SequencerMetro
from sequencer.sequencer_params import SequencerParams

PITCH, GATE = TRACK_NAMES_METRO[0], TRACK_NAMES_METRO[3]
SCALE = [0, 2, 4, 5, 7, 9, 11, 12]


def pad_n(column, row_from_bottom=0):
    return 36 + row_from_bottom * 8 + column


def pad_ij(column, row_from_bottom=0):
    return (7 - row_from_bottom, column)


def run_queue(app):
    async def drain():
        while app.queue:
            await app.queue.pop(0)
    asyncio.run(drain())


@pytest.fixture
def seq(app):
    s = SequencerMetro.__new__(SequencerMetro)
    s.app = app
    s.name = "INST1"
    s.locks = [[[None] * 18 for _ in range(17)] for _ in range(64)]
    s.gate = [True if i % 8 == 0 else False for i in range(64)]
    s.pitch = [0] * 64
    s.octave = [4] * 64
    s.velocity = [7] * 64
    s.mutes_skips = [False] * 64
    s.lock_scale = [7] * 64
    s.note = [None] * 64
    s.params = SequencerParams()
    s.track_lengths = {}
    return s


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
    mode.pads_press_time = [False] * 64
    mode.steps_held = []
    mode.button_tie_pressed = False
    mode.button_gate_stack = False
    return mode


def gate_pad(metro, column, row_from_bottom=0):
    i, j = pad_ij(column, row_from_bottom)
    return metro.metro_seq_pad_state["INST1"][GATE][i][j]


# --- issue 188 --------------------------------------------------------------------

def test_a_quick_tap_released_before_its_press_ran_turns_the_step_off(metro, seq):
    metro.selected_track = GATE
    assert gate_pad(metro, 2) is True
    metro.on_pad_pressed(pad_n(2), pad_ij(2), 127)
    metro.on_pad_released(pad_n(2), pad_ij(2), 0)     # before the queued press has run
    run_queue(metro.app)
    assert gate_pad(metro, 2) == "Off"
    assert seq.gate[2 * 8] == "Off"
    assert metro.pads_press_time[pad_n(2) - 36] is False


def test_a_quick_tap_with_the_press_run_first_turns_the_step_off_too(metro):
    metro.selected_track = GATE
    metro.on_pad_pressed(pad_n(4), pad_ij(4), 127)
    run_queue(metro.app)
    metro.on_pad_released(pad_n(4), pad_ij(4), 0)
    run_queue(metro.app)
    assert gate_pad(metro, 4) == "Off"


def test_a_long_press_keeps_the_step_on(metro, monkeypatch):
    import modes.metro_sequencer_mode as module
    metro.selected_track = GATE
    clock = iter([100.0, 101.0])                       # pressed, then released a second later
    monkeypatch.setattr(module.time, "time", lambda: next(clock))
    metro.on_pad_pressed(pad_n(3), pad_ij(3), 127)
    metro.on_pad_released(pad_n(3), pad_ij(3), 0)
    run_queue(metro.app)
    assert gate_pad(metro, 3) is True


def test_the_held_step_is_released_at_once(metro):
    metro.selected_track = GATE
    metro.on_pad_pressed(pad_n(1), pad_ij(1), 127)
    assert metro.app.steps_held == [1]
    metro.on_pad_released(pad_n(1), pad_ij(1), 0)
    assert metro.app.steps_held == []
    assert metro.steps_held == []
    run_queue(metro.app)


# --- issue 195 --------------------------------------------------------------------

def row(row_from_bottom):
    return 7 - row_from_bottom


@pytest.mark.parametrize("rows, pitch, lit", [
    ([row(0)], 0, [row(0)]),                            # C alone
    ([row(0), row(1)], 1, [row(1), row(0)]),            # C + D: C#, both lit
    ([row(1), row(0)], 1, [row(1), row(0)]),            # (either order)
    ([row(4), row(5)], 8, [row(5), row(4)]),            # G + A: G#
    ([row(2), row(3)], 5, [row(3)]),                    # E + F: no sharp, it's F
    ([row(6), row(7)], 12, [row(7)]),                   # B + C': no sharp, it's C'
    ([row(1), row(4)], 7, [row(4)]),                    # D, then G further up: just G
    ([row(5), row(0)], 0, [row(0)]),                    # A, then C: just C
])
def test_pitch_for_pad_rows(metro, rows, pitch, lit):
    assert metro.pitch_for_pad_rows(rows) == (pitch, lit)


def press_pitch_pads(metro, column, *rows_from_bottom):
    """Press the pads (rows from the bottom) in ``column`` one after another,
    holding them, then let go of them all."""
    for r in rows_from_bottom:
        metro.on_pad_pressed(pad_n(column, r), pad_ij(column, r), 127)
    for r in rows_from_bottom:
        metro.on_pad_released(pad_n(column, r), pad_ij(column, r), 0)
    run_queue(metro.app)


def lit_rows(metro, column):
    grid = metro.metro_seq_pad_state["INST1"][PITCH]
    return [7 - i for i in range(8) if grid[i][column] is True]


@pytest.mark.parametrize("rows_from_bottom, pitch, lit", [
    ((0, 1), 1, [1, 0]),          # C + D: C#
    ((2, 3), 5, [3]),             # E + F: F
    ((1, 4), 7, [4]),             # D, then G: G alone
    ((3,), 5, [3]),               # F alone
])
def test_the_pads_show_what_the_step_plays(metro, seq, rows_from_bottom, pitch, lit):
    metro.selected_track = PITCH
    press_pitch_pads(metro, 5, *rows_from_bottom)
    assert seq.pitch[5 * 8:6 * 8] == [pitch] * 8
    assert lit_rows(metro, 5) == lit

    # ... and the same after the pads are rebuilt from the sequence (a reload)
    metro.app.instrument_selection_mode.get_all_distinct_instrument_short_names.return_value = ["INST1"]
    metro.get_all_distinct_instrument_short_names_helper = lambda: ["INST1"]
    metro.update_pads = lambda: None
    metro.update_pads_to_seq_state()
    assert lit_rows(metro, 5) == lit


def test_pads_in_two_columns_are_two_single_notes(metro, seq):
    metro.selected_track = PITCH
    metro.on_pad_pressed(pad_n(1, 2), pad_ij(1, 2), 127)
    metro.on_pad_pressed(pad_n(2, 3), pad_ij(2, 3), 127)
    run_queue(metro.app)
    assert seq.pitch[2 * 8] == 5                       # F, not a sharp
    assert lit_rows(metro, 2) == [3]


# --- issue 214: the one-value-per-stage pages share one handler ---------------------------

VALUE_TRACKS = [(TRACK_NAMES_METRO[1], "octave"), (TRACK_NAMES_METRO[2], "velocity"),
                (TRACK_NAMES_METRO[5], "lock_scale")]


@pytest.mark.parametrize("track, attribute", VALUE_TRACKS)
def test_a_value_pad_sets_its_stage(metro, seq, track, attribute):
    metro.selected_track = track
    metro.on_pad_pressed(pad_n(3, 5), pad_ij(3, 5), 127)
    metro.on_pad_released(pad_n(3, 5), pad_ij(3, 5), 0)
    run_queue(metro.app)
    assert getattr(seq, attribute)[3 * 8:4 * 8] == [5] * 8
    grid = metro.metro_seq_pad_state["INST1"][track]
    assert [7 - i for i in range(8) if grid[i][3] is True] == [5]     # (a quick tap keeps it lit)


@pytest.mark.parametrize("track, attribute", [(TRACK_NAMES_METRO[6], "aux_2"), (TRACK_NAMES_METRO[7], "aux_3")])
def test_an_aux_pad_writes_its_own_track_not_the_skips(metro, seq, track, attribute):
    seq.aux_2, seq.aux_3 = [0] * 64, [0] * 64
    skips_before = list(seq.mutes_skips)
    metro.selected_track = track                       # (the mute page's 1/4T and 1/4 buttons)
    metro.on_pad_pressed(pad_n(2, 4), pad_ij(2, 4), 127)
    run_queue(metro.app)
    assert getattr(seq, attribute)[2 * 8:3 * 8] == [4] * 8
    assert seq.mutes_skips == skips_before


@pytest.mark.parametrize("pitch", range(13))
def test_pad_rows_for_pitch_is_what_pitch_for_pad_rows_lights(metro, pitch):
    rows = metro.pad_rows_for_pitch(pitch)
    assert metro.pitch_for_pad_rows(sorted(rows)) == (pitch, sorted(rows))


def test_a_value_no_pad_shows_lights_nothing(metro):
    assert metro.pad_rows_for_value(TRACK_NAMES_METRO[1], None) == []
    assert metro.pad_rows_for_value(TRACK_NAMES_METRO[1], 9) == []
    assert metro.pad_rows_for_pitch(None) == []
    assert metro.pad_rows_for_pitch(13) == []            # (no sharp above the top pad)


def test_the_pads_are_rebuilt_from_every_track(metro, seq):
    seq.aux_2, seq.aux_3 = [3] * 64, [6] * 64
    seq.octave = [v for v in range(8) for _ in range(8)]
    seq.gate[9] = "Tie"
    metro.get_all_distinct_instrument_short_names_helper = lambda: ["INST1"]
    metro.update_pads_to_seq_state()
    states = metro.metro_seq_pad_state["INST1"]

    def lit(track, column):
        return [7 - i for i in range(8) if states[track][i][column] is True]

    assert [lit(TRACK_NAMES_METRO[1], c) for c in range(8)] == [[v] for v in range(8)]
    assert lit(TRACK_NAMES_METRO[6], 0) == [3] and lit(TRACK_NAMES_METRO[7], 7) == [6]
    assert states[GATE][7 - 1][1] == "Tie"                 # step 9: stage 1, row 1 up


# --- issue 231: both pads of a semitone pressed at the same moment -------------------------

def test_a_semitone_from_two_pads_pressed_together(metro, seq):
    """With the column on another note (G), pressing C and D together played C#
    but left G lit on v1.1.1: both presses were handled after both pads were
    down, and neither pad was lit yet. One after the other always worked."""
    metro.selected_track = PITCH
    press_pitch_pads(metro, 5, 4)                       # the column plays G
    assert lit_rows(metro, 5) == [4]
    for r in (0, 1):                                    # C and D down together...
        metro.on_pad_pressed(pad_n(5, r), pad_ij(5, r), 127)
    run_queue(metro.app)                                # ...before either press is handled
    for r in (0, 1):
        metro.on_pad_released(pad_n(5, r), pad_ij(5, r), 0)
    run_queue(metro.app)
    assert seq.pitch[5 * 8] == 1                        # C#
    assert lit_rows(metro, 5) == [1, 0]
