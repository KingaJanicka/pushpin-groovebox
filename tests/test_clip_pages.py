"""A clip plays 1 to 4 pages of 8 stages, set on the SCALE page; the pads show one (#248)."""
import asyncio
import json
import shutil
from pathlib import Path
from unittest.mock import MagicMock

import push2_python.constants as P
import pytest

import definitions
from definitions import TRACK_NAMES_METRO
from modes import clip_selection_mode as csm
from modes.metro_sequencer_mode import MetroSequencerMode, _make_track_controls
from sequencer import sequencer_metro
from sequencer.sequencer_metro import Gate, SequencerMetro
from sequencer.sequencer_params import DEFAULT_TIMING, INF_STEPS, SequencerParams

ROOT = Path(__file__).resolve().parent.parent
PITCH, OCTAVE, VELOCITY, GATE, SKIPS, LOCK_SCALE = TRACK_NAMES_METRO[:6]
TRACK = "INST1"
LEFT, UP, RIGHT, DOWN = P.BUTTON_PAGE_LEFT, P.BUTTON_OCTAVE_UP, P.BUTTON_PAGE_RIGHT, P.BUTTON_OCTAVE_DOWN
PAGES_KNOB = P.ENCODER_TRACK3_ENCODER


@pytest.fixture
def metro(app, mocker, tmp_path, monkeypatch):
    """The real sequencer mode with a real, empty clip on TRACK."""
    shutil.copy(ROOT / "init_state.json", tmp_path)
    monkeypatch.chdir(tmp_path)
    sequencer_metro._init_state_cache.clear()
    mocker.patch.object(MetroSequencerMode, "initialize")
    mocker.patch.object(MetroSequencerMode, "get_current_instrument_short_name_helper", return_value=TRACK)
    mocker.patch.object(MetroSequencerMode, "get_all_distinct_instrument_short_names_helper", return_value=[TRACK])
    mode = MetroSequencerMode(app, settings=None, send_osc_func=app.send_osc)
    app.metro_sequencer_mode = mode
    app.steps_held, app.queue = [], []
    app.clip_selection_mode.last_pad_in_column_pressed = {TRACK: (0, 0)}
    app.mute_mode.tracks_active = {}
    app.osc_mode.get_current_instrument_device.return_value.slot = 0
    mode.steps_held, mode.encoder_incr_since_held = [], [False] * 8
    mode.pads_press_time = [False] * 64
    mode.button_gate_stack = mode.button_tie_pressed = mode.show_scale_menu = False
    mode.selected_track, mode.draw_pads, mode.sequencer_is_playing = PITCH, True, True
    mode.instrument_scale_edit_controls = {TRACK: _make_track_controls(lambda: "cyan")}
    mode.metro_seq_pad_state = {TRACK: {name: mode._default_pad_state() for name in TRACK_NAMES_METRO}}
    sequence = SequencerMetro.__new__(SequencerMetro)
    sequence.app, sequence.name, sequence.step_index, sequence.params = app, TRACK, 0, SequencerParams()
    mode.instrument_sequencers = {TRACK: sequence}
    mode.load_state()
    yield mode
    sequencer_metro._init_state_cache.clear()


def seq(metro):
    return metro.instrument_sequencers[TRACK]


def run_queue(app):
    while app.queue:
        asyncio.run(app.queue.pop(0))


def set_pages(metro, app, count):
    metro.show_scale_menu = True
    metro.on_encoder_rotated(PAGES_KNOB, 4 * (count - seq(metro).pages))
    metro.show_scale_menu = False
    run_queue(app)
    assert seq(metro).pages == count


def press(metro, app, *buttons):
    for button in buttons:
        metro.on_button_pressed(button)
    run_queue(app)


def tap(metro, app, row, column):
    """``row`` from the bottom."""
    pad_n, pad_ij = 36 + row * 8 + column, [7 - row, column]
    metro.on_pad_pressed(pad_n, pad_ij, 100)
    metro.on_pad_released(pad_n, pad_ij, 0)
    run_queue(app)


def lit_button(push, button):
    return [c.args[1] for c in push.buttons.set_button_color.call_args_list if c.args[0] == button][-1]


def pads(push):
    """The colours last sent, by [row from the top][column]."""
    return push.pads.set_pads_color.call_args.args[0]


# ------------------------------------------------------------ choosing a page

def test_the_cross_of_buttons_chooses_the_page(metro, app, push):
    set_pages(metro, app, 4)
    for page, button in enumerate((LEFT, UP, RIGHT, DOWN)):
        press(metro, app, button)
        assert metro.shown_page(TRACK) == page
        assert [lit_button(push, b) == definitions.WHITE for b in (LEFT, UP, RIGHT, DOWN)] == [
            n == page for n in range(4)]


def test_only_the_clips_own_pages_are_lit_and_open(metro, app, push):
    metro.update_buttons()
    assert [lit_button(push, b) for b in (LEFT, UP, RIGHT, DOWN)] == [definitions.WHITE] + [definitions.BLACK] * 3
    set_pages(metro, app, 2)
    press(metro, app, RIGHT)
    assert metro.shown_page(TRACK) == 0
    app.add_display_notification.assert_called_with("This clip has 2 pages: add more with SCALE")
    metro.update_buttons()
    assert [lit_button(push, b) for b in (LEFT, UP, RIGHT, DOWN)] == [
        definitions.WHITE, definitions.OFF_BTN_COLOR, definitions.BLACK, definitions.BLACK]


def test_a_held_step_keeps_its_page(metro, app):
    set_pages(metro, app, 2)
    metro.on_pad_pressed(36, [7, 0], 100)
    press(metro, app, UP)
    assert metro.shown_page(TRACK) == 0
    metro.on_pad_released(36, [7, 0], 0)
    assert app.steps_held == []
    press(metro, app, UP)
    assert metro.shown_page(TRACK) == 1


def test_fewer_pages_go_back_to_one_that_is_left_and_keep_the_rest(metro, app):
    set_pages(metro, app, 3)
    press(metro, app, RIGHT)
    tap(metro, app, 4, 2)
    set_pages(metro, app, 1)
    assert metro.shown_page(TRACK) == 0
    set_pages(metro, app, 3)
    assert seq(metro).pitch[128 + 16] == 7


# ------------------------------------------------------------ editing

@pytest.mark.parametrize("layer, row, value", [(PITCH, 4, 7), (OCTAVE, 2, 2), (VELOCITY, 3, 3), (LOCK_SCALE, 5, 5)])
def test_a_pad_edits_the_stage_of_the_page_shown(metro, app, layer, row, value):
    set_pages(metro, app, 2)
    metro.selected_track = layer
    before = list(seq(metro).get_track_by_name(layer))
    press(metro, app, UP)
    tap(metro, app, row, 3)
    after = seq(metro).get_track_by_name(layer)
    assert after[64 + 24:64 + 32] == [value] * 8
    assert after[:64 + 24] == before[:64 + 24] and after[64 + 32:] == before[64 + 32:]
    press(metro, app, LEFT)
    shown = [list(row) for row in metro.metro_seq_pad_state[TRACK][layer]]
    press(metro, app, UP)
    assert metro.metro_seq_pad_state[TRACK][layer] != shown
    assert metro.metro_seq_pad_state[TRACK][layer][7 - row][3] is True


def test_gates_and_skips_are_edited_on_the_page_shown(metro, app):
    set_pages(metro, app, 2)
    press(metro, app, UP)
    metro.selected_track = GATE
    first_page = seq(metro).gate[:64]
    metro.button_gate_stack = True
    tap(metro, app, 3, 1)                                        # SELECT + pad: four pulses
    metro.button_gate_stack = False
    tap(metro, app, 0, 5)                                        # a rest
    assert seq(metro).gate[64 + 8:64 + 16] == [True, "Off", "Off", True] + [False] * 4
    assert seq(metro).gate[64 + 40] == "Off" and seq(metro).gate[:64] == first_page
    metro.selected_track = SKIPS
    tap(metro, app, 0, 2)
    assert seq(metro).mutes_skips[64 + 16] is True and seq(metro).mutes_skips[16] is False


def test_a_tap_just_before_the_page_changes_stays_on_its_page(metro, app):
    """Pads are edited from a queue, after the buttons."""
    set_pages(metro, app, 2)
    metro.on_pad_pressed(36 + 4 * 8, [3, 0], 100)
    metro.on_pad_released(36 + 4 * 8, [3, 0], 0)
    metro.on_button_pressed(UP)
    metro.on_pad_pressed(36 + 2 * 8, [5, 0], 100)
    metro.on_pad_released(36 + 2 * 8, [5, 0], 0)
    run_queue(app)
    assert (seq(metro).pitch[0], seq(metro).pitch[64]) == (7, 4)


def test_a_lock_goes_on_the_stage_of_the_page_shown(metro, app):
    set_pages(metro, app, 2)
    press(metro, app, UP)
    metro.on_pad_pressed(36 + 2, [7, 2], 100)
    assert app.steps_held == [10]
    seq(metro).set_lock_state(metro.held_lock_step(), 4, 0.5)
    assert seq(metro).locks[80][0][4] == seq(metro).get_lock_state(10, 4) == 0.5 and seq(metro).locks[16][0][4] is None
    metro.on_button_pressed(P.BUTTON_DELETE)
    assert seq(metro).locks[80][0][4] is None
    metro.on_pad_released(36 + 2, [7, 2], 0)
    assert app.steps_held == []


def test_the_playhead_shows_only_on_the_page_playing(metro, app, push):
    set_pages(metro, app, 2)
    seq(metro).step_index = 64 + 3 * 8
    for layer in (GATE, PITCH):
        metro.selected_track = layer
        press(metro, app, LEFT)
        metro.update_pads()
        assert not any(definitions.PINK in row for row in pads(push)), layer
        press(metro, app, UP)
        metro.update_pads()
        assert pads(push)[7][3] == definitions.PINK, layer


# ------------------------------------------------------------ playing

def play(s, ticks):
    s.params = SequencerParams(sequencer_is_playing=True, pattern_len=INF_STEPS, main_pattern_len=INF_STEPS)
    s.seq_ticks_to_reset = s.main_ticks_to_reset = 0
    s.evaluate_and_play_notes = MagicMock()
    steps = []
    for _ in range(ticks):
        s.advance_and_evaluate_main_tick()
        s.advance_and_evaluate_sequencer_tick()
        steps.append(s.step_index)
    return steps


@pytest.mark.parametrize("pages", [1, 2, 3, 4])
def test_it_plays_the_pages_one_after_the_other(metro, app, pages):
    set_pages(metro, app, pages)
    stages = [step // 8 for step in play(seq(metro), 40)]                # (an empty clip: a pulse a stage)
    assert stages == [n % (8 * pages) for n in range(40)]


def test_fewer_pages_while_a_later_one_plays(metro, app):
    set_pages(metro, app, 4)
    play(seq(metro), 30)
    set_pages(metro, app, 1)
    seq(metro).advance_and_evaluate_sequencer_tick()
    assert seq(metro).step_index < 64


def test_a_layer_can_be_shorter_than_all_the_pages(metro, app):
    """Shift + a pad: up to that stage of that page. Shortened to one page, it repeats under both."""
    set_pages(metro, app, 2)
    press(metro, app, UP)
    metro.button_tie_pressed = True
    metro.on_pad_pressed(36 + 1, [7, 1], 100)
    run_queue(app)
    assert seq(metro).get_track_length(PITCH) == 10
    metro.on_pad_released(36 + 1, [7, 1], 0)
    seq(metro).set_track_length(PITCH, 8)
    stages = []
    for _ in play(seq(metro), 1):
        pass
    for _ in range(20):
        stages.append(seq(metro).track_stage(PITCH))
        seq(metro).advance_and_evaluate_sequencer_tick()
    assert stages == [n % 8 for n in range(20)]
    set_pages(metro, app, 1)
    assert seq(metro).get_track_length(PITCH) == 8                      # all of one page
    seq(metro).set_track_length(PITCH, 8)
    assert PITCH not in seq(metro).track_lengths


# ------------------------------------------------------------ saving

def clip_file(metro, clip=0):
    return Path(seq(metro).get_state_filename(clip))


def test_the_pages_are_saved_and_come_back(metro, app):
    set_pages(metro, app, 3)
    press(metro, app, RIGHT)
    tap(metro, app, 4, 6)
    seq(metro).locks[128 + 48][2][5] = 0.25
    seq(metro).set_track_length(OCTAVE, 20)
    seq(metro).save_state(clip=0)
    state = seq(metro).get_state()
    seq(metro).load_state(clip=1)
    assert (seq(metro).pages, seq(metro).pitch[128 + 48]) == (1, False)
    seq(metro).load_state(clip=0)
    assert seq(metro).get_state() == state
    assert (seq(metro).pages, seq(metro).pitch[128 + 48], seq(metro).locks[128 + 48][2][5]) == (3, 7, 0.25)
    assert seq(metro).get_track_length(OCTAVE) == 20


def test_a_one_page_clips_file_is_as_it_was(metro, app):
    """So 1.2 reads it, and every clip made there is a one-page clip here."""
    tap(metro, app, 4, 6)
    seq(metro).save_state(clip=0)
    saved = json.loads(clip_file(metro).read_text())
    assert list(saved) == ["locks", "note"] + TRACK_NAMES_METRO + ["timing"]
    assert all(len(saved[name]) == 64 for name in ["locks", "note"] + TRACK_NAMES_METRO)
    del saved["timing"]["pages"]
    clip_file(metro, 2).write_text(json.dumps(saved))
    seq(metro).load_state(clip=2)
    assert (seq(metro).pages, seq(metro).pitch[48], len(seq(metro).pitch)) == (1, 7, 256)


def test_more_pages_add_little_to_the_file(metro, app):
    seq(metro).pitch[0] = 5
    seq(metro).save_state(clip=0)
    one = clip_file(metro).stat().st_size
    seq(metro).pitch[200] = 5
    seq(metro).locks[200][1][1] = 0.5
    seq(metro).save_state(clip=0)
    assert clip_file(metro).stat().st_size < one * 1.25


def test_an_empty_clip_with_more_pages_is_saved(metro, app):
    set_pages(metro, app, 2)
    seq(metro).save_state(clip=0)
    assert json.loads(clip_file(metro).read_text())["timing"]["pages"] == 2


@pytest.mark.parametrize("pages", [0, 5, "x", None])
def test_a_bad_page_count_is_one_page(metro, pages):
    state = {**seq(metro).get_state(), "timing": {**DEFAULT_TIMING, "pages": pages}}
    clip_file(metro, 1).write_text(json.dumps(state))
    seq(metro).load_state(clip=1)
    assert seq(metro).pages == 1


def test_locks_on_later_pages_count_when_a_clip_moves_to_another_synth(metro):
    seq(metro).locks[100][1][1] = 0.5
    text = json.dumps(seq(metro).get_state())
    assert csm.has_locks(text)
    assert not csm.has_locks(csm.without_locks(text))


def test_seq_steps_can_run_through_four_full_pages_and_then_start_over(metro, app):
    """Every pulse of every stage on: 256 steps, then back to page 1."""
    set_pages(metro, app, 4)
    s = seq(metro)
    s.gate = [True] * 256
    play(s, 0)
    s.params = SequencerParams(sequencer_is_playing=True, pattern_len=256, main_pattern_len=INF_STEPS)
    steps = []
    for _ in range(260):
        s.advance_and_evaluate_sequencer_tick()
        steps.append(s.step_index)
    assert steps == list(range(256)) + [0, 1, 2, 3]


@pytest.mark.parametrize("reset", [{"pattern_len": 12}, {"pattern_len": INF_STEPS, "main_pattern_len": 12}])
def test_any_reset_goes_back_to_page_1(metro, app, reset):
    set_pages(metro, app, 2)
    s = seq(metro)
    play(s, 0)
    s.params = SequencerParams(sequencer_is_playing=True, **{"main_pattern_len": INF_STEPS, **reset})
    stages = []
    for _ in range(14):
        s.advance_and_evaluate_main_tick()
        s.advance_and_evaluate_sequencer_tick()
        stages.append(s.step_index // 8)
    assert stages == list(range(12)) + [0, 1]


# --------------------------------------------- Shift + Page Left / Right (#254)

def stages_of(values):
    return [values[i] for i in range(0, 64, 8)]


def shift_page(metro, app, button):
    metro.on_button_pressed(P.BUTTON_SHIFT)
    press(metro, app, button)
    metro.on_button_released(P.BUTTON_SHIFT)


LAYERS = [PITCH, OCTAVE, VELOCITY, GATE, SKIPS, LOCK_SCALE]


@pytest.mark.parametrize("layer", LAYERS)
def test_shift_and_page_moves_only_the_layer_shown(metro, app, layer):
    """...on the page shown, and the gate layer with the p-locks."""
    set_pages(metro, app, 3)
    s = seq(metro)
    for name in LAYERS:
        s.get_track_by_name(name)[:] = [step // 8 % 8 + 1 for step in range(256)]
    for step in range(256):
        s.locks[step][0][0] = step
    metro.selected_track = layer
    press(metro, app, UP)
    shift_page(metro, app, RIGHT)
    assert metro.shown_page(TRACK) == 1                          # still there
    still, right, left = list(range(1, 9)), [8, 1, 2, 3, 4, 5, 6, 7], [2, 3, 4, 5, 6, 7, 8, 1]
    for name in LAYERS:
        values = s.get_track_by_name(name)
        assert [stages_of(values[page * 64:]) for page in range(4)] == [
            still, right if name == layer else still, still, still]
        assert len(values) == 256
    assert s.locks[64][0][0] == (120 if layer == GATE else 64) and s.locks[0][0][0] == 0
    shift_page(metro, app, LEFT)
    shift_page(metro, app, LEFT)
    assert stages_of(s.get_track_by_name(layer)[64:128]) == left
    assert s.locks[64][0][0] == (72 if layer == GATE else 64)


def test_a_gate_stage_keeps_its_pulses_as_it_moves(metro, app):
    s = seq(metro)
    s.gate[:8] = [Gate.ON, Gate.TIE, Gate.OFF] + [Gate.NONE] * 5
    metro.selected_track = GATE
    shift_page(metro, app, RIGHT)
    assert s.gate[8:16] == [Gate.ON, Gate.TIE, Gate.OFF] + [Gate.NONE] * 5
    assert metro.metro_seq_pad_state[TRACK][GATE][6][1] == Gate.TIE       # the pads show it


def test_a_short_layer_moves_within_the_stages_it_plays(metro, app):
    s = seq(metro)
    s.pitch[:64] = [step // 8 for step in range(64)]
    s.set_track_length(PITCH, 3)
    shift_page(metro, app, RIGHT)
    assert stages_of(s.pitch) == [2, 0, 1, 3, 4, 5, 6, 7]


def test_a_held_step_keeps_the_page_still(metro, app):
    seq(metro).pitch[:8] = [5] * 8
    metro.on_pad_pressed(36 + 8 * 3 + 2, [4, 2], 100)
    shift_page(metro, app, RIGHT)
    assert seq(metro).pitch[0] == 5


def test_shift_lights_the_two_buttons_that_move_it(metro, app, push):
    metro.on_button_pressed(P.BUTTON_SHIFT)
    assert [lit_button(push, b) for b in (LEFT, RIGHT, UP)] == [definitions.WHITE, definitions.WHITE, definitions.BLACK]
    metro.on_button_released(P.BUTTON_SHIFT)
    assert [lit_button(push, b) for b in (LEFT, RIGHT)] == [definitions.WHITE, definitions.BLACK]     # page 1 shown
