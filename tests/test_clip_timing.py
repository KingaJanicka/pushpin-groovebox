"""Seq Time Scale, Seq Steps and Main Reset are each clip's own (#245)."""
import json
import shutil
from pathlib import Path
from unittest.mock import MagicMock

import push2_python.constants as P
import pytest

from modes.clip_selection_mode import ClipSelectionMode
from modes.metro_sequencer_mode import (
    _SEQ_STEP_ITEMS, SCALE_AUTOSAVE_SECONDS, MetroSequencerMode, _make_track_controls)
from osc_controls import EncoderAcceleration
from sequencer import sequencer_metro
from sequencer.sequencer_metro import SequencerMetro
from sequencer.sequencer_params import DEFAULT_TIMING, INF_STEPS, SequencerParams

ROOT = Path(__file__).resolve().parent.parent
TRACK = "INST1"
SEQ_SCALE, SEQ_STEPS, MAIN_RESET = P.ENCODER_TRACK4_ENCODER, P.ENCODER_TRACK5_ENCODER, P.ENCODER_TRACK6_ENCODER


@pytest.fixture
def metro(app, mocker, tmp_path, monkeypatch):
    """The real sequencer mode on its SCALE page, with a real sequence for TRACK on clip 0."""
    shutil.copy(ROOT / "init_state.json", tmp_path)
    monkeypatch.chdir(tmp_path)
    sequencer_metro._init_state_cache.clear()
    mocker.patch.object(MetroSequencerMode, "initialize")
    mocker.patch.object(MetroSequencerMode, "update_pads")
    mocker.patch.object(MetroSequencerMode, "update_pads_to_seq_state")
    mocker.patch.object(MetroSequencerMode, "get_current_instrument_short_name_helper", return_value=TRACK)
    mocker.patch.object(MetroSequencerMode, "get_all_distinct_instrument_short_names_helper", return_value=[TRACK])
    mode = MetroSequencerMode(app, settings=None, send_osc_func=app.send_osc)
    app.metro_sequencer_mode = mode
    app.steps_held = []
    app.clip_selection_mode.last_pad_in_column_pressed = {TRACK: (0, 0)}
    app.mute_mode.tracks_active = {}
    mode.encoder_incr_since_held = [False] * 8
    mode.show_scale_menu = True
    mode.sequencer_is_playing = True
    mode.saved_track_timing = {}
    mode.instrument_scale_edit_controls = {TRACK: _make_track_controls(lambda: "cyan")}
    sequence = SequencerMetro.__new__(SequencerMetro)
    sequence.app, sequence.name = app, TRACK
    mode.instrument_sequencers = {TRACK: sequence}
    mode.load_state()
    yield mode
    sequencer_metro._init_state_cache.clear()


def seq(metro):
    return metro.instrument_sequencers[TRACK]


def shown(metro):
    return [c.label for c in metro.instrument_scale_edit_controls[TRACK][3:6]]


def go_to(metro, app, clip):
    """What pressing a clip's pad does."""
    seq(metro).save_state(clip=metro.current_clip(TRACK))
    app.clip_selection_mode.last_pad_in_column_pressed = {TRACK: (clip, 0)}
    seq(metro).load_state(clip=clip)


def test_each_clip_keeps_its_own_timing(metro, app):
    metro.on_encoder_rotated(SEQ_SCALE, -5)
    metro.on_encoder_rotated(SEQ_STEPS, -75)
    metro.on_encoder_rotated(MAIN_RESET, -4)
    first = shown(metro)
    assert first[0] != "4/32" and first[1] != "INF" and first[2] == "Off"

    go_to(metro, app, 1)                                   # an empty clip starts on the defaults
    assert shown(metro) == ["4/32", "INF", "On"]
    metro.on_encoder_rotated(SEQ_SCALE, 20)
    second = shown(metro)

    go_to(metro, app, 0)
    assert shown(metro) == first
    metro.refresh_sequencer_params()
    params = seq(metro).params
    assert (params.seq_time_scale, params.main_reset) == (seq(metro).timing["seq_time_scale"], False)
    assert str(params.pattern_len) == first[1]
    go_to(metro, app, 1)
    assert shown(metro) == second


def test_main_reset_flips_in_a_few_clicks_either_way(metro):
    metro.on_encoder_rotated(MAIN_RESET, -4)
    assert shown(metro)[2] == "Off"
    for _ in range(4):
        metro.on_encoder_rotated(MAIN_RESET, 1)
    assert shown(metro)[2] == "On"


def test_seq_steps_reach_four_full_pages():
    labels = {item["onselect"]["value"]: item["label"] for item in _SEQ_STEP_ITEMS}
    assert list(labels) == list(range(2, 257)) + [INF_STEPS]
    assert [labels[n] for n in (2, 33, 256, INF_STEPS)] == ["2", "33", "256", "INF"]


def test_seq_steps_turns_one_step_at_a_time_slowly_and_far_when_fast():
    steps = _make_track_controls(lambda: "cyan")[4]
    now = [0.0]
    steps.acceleration = EncoderAcceleration(clock=lambda: now[0])
    steps.value = 0
    seen = []
    for _ in range(40):
        now[0] += 0.5
        steps.update_value(1)
        seen.append(int(steps.value))
    assert max(b - a for a, b in zip(seen, seen[1:])) == 1 and seen[-1] == 10
    for _ in range(260):
        now[0] += 0.005
        steps.update_value(1)
    assert steps.label == "INF"


def test_a_clip_of_more_than_64_steps_comes_back(metro, app):
    controls = metro.instrument_scale_edit_controls[TRACK]
    seq(metro).timing = {**DEFAULT_TIMING, "pages": 4, "seq_steps": 200}
    metro.show_clip_timing(TRACK)
    assert controls[4].label == "200"
    go_to(metro, app, 1)
    go_to(metro, app, 0)
    metro.refresh_sequencer_params()
    assert seq(metro).params.pattern_len == 200


def test_the_other_settings_stay_when_the_clip_changes(metro, app):
    metro.on_encoder_rotated(P.ENCODER_TRACK1_ENCODER, 10)
    metro.on_encoder_rotated(P.ENCODER_TRACK7_ENCODER, 20)
    controls = metro.instrument_scale_edit_controls[TRACK]
    before = [controls[i].value for i in (0, 6, 7)]
    go_to(metro, app, 3)
    assert [controls[i].value for i in (0, 6, 7)] == before


def old_clip(metro, clip):
    """A clip as 1.2 saved it: no timing."""
    state = seq(metro).get_state()
    Path(seq(metro).get_state_filename(clip)).write_text(json.dumps(state))


def test_an_older_clip_plays_at_its_tracks_old_timing(metro, app):
    """scale_menu_metro.json still has it: positions in the menus, 4 and 5."""
    old_clip(metro, 0)
    old_clip(metro, 2)
    Path(metro.scale_menu_filename).write_text(json.dumps({TRACK: [0.5, None, None, None, 7.4, 14.9, 3, 63]}))
    metro.load_state()
    assert shown(metro) == ["8/32", "16", "On"]
    metro.on_encoder_rotated(SEQ_SCALE, 30)                 # this clip's only
    metro.save_state()
    assert json.loads(Path(metro.scale_menu_filename).read_text())[TRACK][4:6] == [7.4, 14.9]
    go_to(metro, app, 2)
    assert shown(metro) == ["8/32", "16", "On"]
    go_to(metro, app, 4)                                    # a new one isn't an older one
    assert shown(metro) == ["4/32", "INF", "On"]


@pytest.mark.parametrize("timing", [{}, {"seq_steps": 999, "seq_time_scale": "x"}, {"main_reset": None}])
def test_a_clip_with_a_broken_timing_gets_the_defaults(metro, timing):
    state = {**seq(metro).get_state(), "timing": timing}
    Path(seq(metro).get_state_filename(1)).write_text(json.dumps(state))
    seq(metro).load_state(clip=1)
    assert seq(metro).timing == DEFAULT_TIMING


def test_a_new_timing_is_saved_within_seconds(metro):
    """As it was while it was the track's: switching the Pi off loses nothing."""
    path = Path(seq(metro).get_state_filename(0))
    metro.autosave_scale_state(now=100.0)
    assert not path.exists()
    metro.on_encoder_rotated(MAIN_RESET, -4)
    assert metro.scale_state_dirty is False                 # (nothing for the SCALE file)
    metro.autosave_scale_state(now=100.0)
    assert json.loads(path.read_text())["timing"]["main_reset"] is False
    path.unlink()
    metro.autosave_scale_state(now=100.0 + SCALE_AUTOSAVE_SECONDS)
    assert not path.exists()                                # (and once)


def test_an_untouched_empty_clip_still_gets_no_file(metro):
    seq(metro).save_state(clip=0)
    assert not Path(seq(metro).get_state_filename(0)).exists()


def test_copy_paste_and_delete_take_the_timing_along(metro, app, mocker):
    mocker.patch.object(ClipSelectionMode, "get_all_distinct_instrument_short_names_helper", return_value=[TRACK])
    clips = ClipSelectionMode(app, settings=None)
    app.clip_selection_mode = clips
    clips.last_pad_in_column_pressed = {TRACK: (0, 0)}
    app.instruments = {TRACK: MagicMock(active_engine_name="surge")}
    metro.on_encoder_rotated(SEQ_SCALE, 30)
    timing = dict(seq(metro).timing)

    clips.held_clip = (TRACK, 0)
    clips.copy_clip()
    clips.held_clip = (TRACK, 5)
    clips.paste_clip()
    clips.delete_clip(TRACK, 0)
    assert seq(metro).timing == DEFAULT_TIMING and shown(metro) == ["4/32", "INF", "On"]
    clips.delete_clip(TRACK, 0)                             # again: undo
    assert seq(metro).timing == timing
    seq(metro).load_state(clip=5)
    assert seq(metro).timing == timing


# ------------------------------------------------------------- how it plays

@pytest.fixture
def player(app):
    s = SequencerMetro.__new__(SequencerMetro)
    s.app, s.gate, s.mutes_skips = app, ["On"] * 64, [False] * 64
    s.step_index, s.next_step_index = 0, 1
    s.main_ticks_to_reset = s.seq_ticks_to_reset = 0
    s.evaluate_and_play_notes = MagicMock()
    return s


def run(s, ticks, **params):
    s.params = SequencerParams(sequencer_is_playing=True, **params)
    played = []
    for _ in range(ticks):
        s.evaluate_and_play_notes.reset_mock()
        s.advance_and_evaluate_main_tick()
        s.advance_and_evaluate_sequencer_tick()
        played.append(s.step_index if s.evaluate_and_play_notes.called else None)
    return played


def test_main_reset_off_plays_through_the_main_patterns_end(player):
    assert run(player, 8, pattern_len=INF_STEPS, main_pattern_len=3, main_reset=False) == list(range(8))


def test_main_reset_off_still_loops_on_its_own_steps(player):
    assert run(player, 8, pattern_len=4, main_pattern_len=3, main_reset=False) == [0, 1, 2, 3, 0, 1, 2, 3]


def test_main_reset_back_on_resets_with_the_other_tracks(player):
    """The main clock counts on while it's off: its resets are still at 0, 4, 8 ..."""
    run(player, 6, pattern_len=INF_STEPS, main_pattern_len=4, main_reset=False)
    assert run(player, 5, pattern_len=INF_STEPS, main_pattern_len=4) == [6, 7, 0, 1, 2]


def test_a_shorter_clip_doesnt_play_out_the_longer_ones_loop(player):
    common = {"main_pattern_len": INF_STEPS}
    run(player, 2, pattern_len=64, clip_loads=1, **common)                 # 62 steps left
    played = run(player, 8, pattern_len=4, clip_loads=2, **common)
    assert played == [2, 3, 0, 1, 2, 3, 0, 1]                              # (62 = 15 loops of 4, and 2)


def test_turning_seq_steps_still_waits_for_the_loops_end(player):
    run(player, 2, pattern_len=8, main_pattern_len=INF_STEPS, clip_loads=1)
    assert run(player, 8, pattern_len=4, main_pattern_len=INF_STEPS, clip_loads=1) == [2, 3, 4, 5, 6, 7, 0, 1]


@pytest.mark.parametrize("clicks_a_second", [3, 15, 40, 80, 200])
@pytest.mark.parametrize("position", [2, 3, 4, 5, 6, 7])
def test_every_value_of_every_list_can_be_stopped_on(metro, position, clicks_a_second):
    """Turning up and back down at any speed, no click passes a value."""
    metro.show_scale_menu = True
    menu = metro.instrument_scale_edit_controls[TRACK][position]
    now = [0.0]
    if menu.acceleration is not None:
        menu.acceleration = EncoderAcceleration(clock=lambda: now[0])
    count = len(menu.items)
    for direction in (-1, 1, -1):
        stops = [int(menu.value)]
        while stops[-1] != (0 if direction < 0 else count - 1):
            now[0] += 1 / clicks_a_second
            metro.on_encoder_rotated(f"Track{position + 1} Encoder", direction)
            stops.append(int(menu.value))
            assert len(stops) < 2000
        assert all(abs(a - b) <= 1 for a, b in zip(stops, stops[1:]))
    assert len(set(stops)) == count


def test_the_knob_under_the_empty_slot_does_nothing(metro, caplog):
    metro.show_scale_menu = True
    before = shown(metro)
    metro.on_encoder_rotated("Track2 Encoder", 1)
    assert shown(metro) == before and not caplog.records
