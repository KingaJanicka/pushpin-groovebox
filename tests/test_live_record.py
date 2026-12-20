"""RECORD turns what's played on the keyboard into the clip's pattern (#247)."""
import shutil
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import push2_python.constants as P
import pytest

import definitions
from definitions import TRACK_NAMES_METRO
from modes.clip_selection_mode import ClipSelectionMode
from modes.live_record import LiveRecord
from modes.metro_sequencer_mode import MetroSequencerMode, _make_track_controls
from sequencer import live_recorder, sequencer_metro
from sequencer.live_recorder import BAR, Note
from sequencer.scheduler import TICKS_PER_BEAT, Scheduler
from sequencer.sequencer_metro import Gate, SequencerMetro
from sequencer.sequencer_params import INF_STEPS

ROOT = Path(__file__).resolve().parent.parent
TRACK, OTHER = "INST1", "INST2"
SIXTEENTH = TICKS_PER_BEAT // 4
ON, OFF, TIE = Gate.ON, Gate.OFF, Gate.TIE


# ------------------------------------------------------- notes into stages

def take(*notes, elapsed=BAR, scale=4):
    """(16th, length in 16ths, note[, velocity]) each."""
    played = [Note(at * SIXTEENTH, n[0], n[1] if len(n) > 1 else 100, (at + length) * SIXTEENTH)
              for at, length, *n in notes]
    return live_recorder.record(played, elapsed, scale)


def heard(stages):
    """Every pulse's (pitch, octave) and gate, in order."""
    return [(None if gate == OFF else stage.note, gate) for stage in stages for gate in stage.pulses]


def test_a_held_note_is_tied_and_a_gap_is_rests():
    stages, length = take((0, 4, 60), (6, 1, 63))
    assert length == BAR and len(stages) == 8
    C, E_FLAT = (0, 5), (3, 5)
    assert heard(stages) == (
        [(C, ON), (C, TIE), (C, TIE), (C, TIE), (None, OFF), (None, OFF), (E_FLAT, ON)] + [(None, OFF)] * 9)


def test_timing_is_rounded_to_the_nearest_pulse():
    notes = [Note(5 * SIXTEENTH - 4, 60, 100, 5 * SIXTEENTH + 3), Note(9 * SIXTEENTH + 4, 62, 100, 9 * SIXTEENTH + 9)]
    stages, _ = live_recorder.record(notes, BAR, 4)
    assert [i for i, (_, gate) in enumerate(heard(stages)) if gate is ON] == [5, 9]
    assert all(gate != TIE for _, gate in heard(stages))


def test_one_note_at_a_time_the_newest():
    stages, _ = take((0, 8, 60), (2, 2, 64), (8, 2, 60), (8, 2, 67))
    assert [note for note, _ in heard(stages)][:10] == [(0, 5)] * 2 + [(4, 5)] * 2 + [None] * 4 + [(7, 5)] * 2


def test_repeats_stack_in_one_stage_whatever_their_velocity():
    pulses = live_recorder.to_pulses(
        [Note(i * SIXTEENTH, 60, velocity, (i + 1) * SIXTEENTH) for i, velocity in enumerate((127, 20, 90, 60))], 8, SIXTEENTH)
    (stage,) = live_recorder.to_stages(pulses)
    assert stage.pulses == [ON] * 4 + [OFF] * 4
    assert stage.velocity == 4                                        # of 7, 1, 5 and 3


def test_stacking_keeps_a_long_take_on_few_pages():
    """Four bars of 16ths changing note every half bar: 8 stacks, one page."""
    notes = [(i, 1, 60 + 12 * (i // 8 % 2) + i // 16, 30 + i % 90) for i in range(64)]
    stages, length = take(*notes, elapsed=4 * BAR)
    assert length == 4 * BAR and len(stages) == 8
    assert all(stage.pulses == [ON] * 8 for stage in stages)
    assert [note for note, _ in heard(stages)] == [((n - 60) % 12, n // 12) for _, _, n, _ in notes]


def test_the_stages_fill_whole_pages_and_split_where_a_note_starts():
    stages, _ = take((0, 1, 60), (4, 1, 60), (8, 1, 60), (12, 1, 60))
    assert len(stages) == 8
    assert sum(len(stage.pulses) for stage in stages) == 16
    assert [gate for _, gate in heard(stages)] == [ON, OFF, OFF, OFF] * 4


@pytest.mark.parametrize("bars, expected", [(0.2, 1), (0.95, 1), (1.1, 1), (1.3, 2), (2, 2), (3.5, 4), (40, 16)])
def test_the_loop_is_whole_bars(bars, expected):
    assert live_recorder.loop_length(bars * BAR, 4) == expected * BAR


@pytest.mark.parametrize("scale", range(1, 33))
def test_every_time_scale_fills_its_pages_exactly(scale):
    unit, pulse = live_recorder.loop_unit(scale), live_recorder.pulse_ticks(scale)
    notes = [Note(i * pulse, 48 + i, 100, (i + 1) * pulse) for i in range(5)]
    stages, length = live_recorder.record(notes, unit, scale)
    assert length == unit and sum(len(s.pulses) for s in stages) * pulse == length
    assert len(stages) % 8 == 0 and all(1 <= len(s.pulses) <= 8 for s in stages)


def test_a_take_with_too_many_notes_keeps_the_bars_that_fit():
    notes = [(i, 1, 48 + i % 12) for i in range(48)]                  # three bars, a stage each
    assert live_recorder.is_full([Note(a * SIXTEENTH, n, 100, (a + 1) * SIXTEENTH) for a, _, n in notes], 3 * BAR, 4)
    stages, length = take(*notes, elapsed=3 * BAR)
    assert length == 2 * BAR and len(stages) == 32


def test_the_highest_notes_stay_on_the_octave_track():
    assert live_recorder.sequencer_note(127) == (7, 7)
    assert live_recorder.sequencer_note(0) == (0, 0)


# --------------------------------------------------------- the whole thing

class ManualClock(Scheduler):
    """A Scheduler run by hand: advance() instead of its thread."""

    def __init__(self):
        super().__init__(tempo=120, realtime_priority=0, now=lambda: self.now)
        self.now = 0.0

    def _start_thread(self):
        if self._thread is None:
            self._thread = True
            self._anchor = (self.now, self._pos)

    def stop(self):
        self._thread = None
        self._end_notes()

    def to(self, position):
        """Run every tick before ``position``."""
        while self._pos < position:
            self.now = self._due(self._pos)
            while self.run_due() == 0.0:
                pass


class Synth:
    def __init__(self, clock):
        self.clock, self.events = clock, []

    def note_on(self, note, velocity, channel=0):
        self.events.append((self.clock._current, note))

    def note_off(self, note, channel=0):
        pass


@pytest.fixture
def rig(app, mocker, tmp_path, monkeypatch):
    """The real sequencer mode, clips, clock and recorder, on two tracks."""
    shutil.copy(ROOT / "init_state.json", tmp_path)
    monkeypatch.chdir(tmp_path)
    sequencer_metro._init_state_cache.clear()
    names = [TRACK, OTHER]
    selected = [TRACK]
    for cls in (MetroSequencerMode, ClipSelectionMode):
        mocker.patch.object(cls, "get_all_distinct_instrument_short_names_helper", return_value=names)
    mocker.patch.object(MetroSequencerMode, "initialize")
    mocker.patch.object(MetroSequencerMode, "get_current_instrument_short_name_helper", side_effect=lambda: selected[0])
    clock = ManualClock()
    app.global_timeline, app.steps_held, app.queue = clock, [], []
    app.mute_mode.tracks_active = {}
    app.instruments = {name: MagicMock(midi_out_device=Synth(clock), slots=[], plays_surge=False,
                                       active_engine_name="surge") for name in names}
    for name in names:
        app.instruments[name].name = name
    metro = app.metro_sequencer_mode = MetroSequencerMode(app, settings=None, send_osc_func=app.send_osc)
    metro.global_timeline, metro.sequencer_is_playing, metro.steps_held = clock, False, []
    metro.instrument_scale_edit_controls = {name: _make_track_controls(lambda: "cyan") for name in names}
    metro.metro_seq_pad_state = {
        name: {t: metro._default_pad_state() for t in TRACK_NAMES_METRO} for name in names}
    metro.instrument_sequencers = {
        name: SequencerMetro(app.instruments[name], None, 0, None, clock, app) for name in names}
    monkeypatch.setattr(ClipSelectionMode, "last_pad_in_column_pressed", {})
    app.clip_selection_mode = ClipSelectionMode(app, settings=None)
    live = app.live_record = LiveRecord(app)
    metro.load_state()
    metro.refresh_sequencer_params()

    def play(*notes, start=0):
        """(16th, length, note) each, played ``start`` ticks on."""
        events = sorted([(at, 1, n) for at, _, n in notes] + [(at + length, 0, n) for at, length, n in notes])
        for at, on, note in events:
            if metro.sequencer_is_playing:          # (else this note starts the clock)
                clock.to(start + at * SIXTEENTH + 1)
            live.note_on(TRACK, note, 100) if on else live.note_off(TRACK, note)

    yield SimpleNamespace(app=app, metro=metro, clock=clock, live=live, play=play, selected=selected,
                          seq=metro.instrument_sequencers[TRACK], synth=app.instruments[TRACK].midi_out_device)
    sequencer_metro._init_state_cache.clear()


TUNE = [(0, 2, 60), (4, 1, 63), (6, 1, 63), (10, 3, 49)]
TUNE_ONS = [(0, 60), (4, 63), (6, 63), (10, 49)]


def ons(synth, start, end):
    """(16ths from ``start``, note) of each note heard; a tie's repeats (mono2k's) left out."""
    return [((at - start) / SIXTEENTH, note) for at, note in synth.events if start <= at < end]


def plain(events):
    """Without the ties: a note a 16th after the same one, as TUNE has them."""
    return [e for e in events if e in [(float(at), n) for at, n in TUNE_ONS]]


def test_the_first_note_starts_a_stopped_sequencer_and_is_step_1(rig):
    rig.live.press_record()
    rig.app.set_melodic_mode.assert_called_once_with()
    assert not rig.metro.sequencer_is_playing
    rig.play(*TUNE)
    assert rig.metro.sequencer_is_playing
    rig.clock.to(BAR - 5)
    rig.live.press_record()
    assert rig.seq.pages == 1 and rig.seq.timing["seq_steps"] == INF_STEPS
    assert rig.synth.events == []                           # the old pattern was silent
    rig.clock.to(3 * BAR)
    for bar in (1, 2):
        assert plain(ons(rig.synth, bar * BAR, (bar + 1) * BAR)) == [(float(a), n) for a, n in TUNE_ONS]
    assert {at for at, _ in ons(rig.synth, BAR, 2 * BAR)} == {0, 1, 4, 6, 10, 11, 12}


@pytest.mark.parametrize("late", [0, 1, 2, 3, 7, 20, 23])
def test_ended_a_little_late_the_loop_is_still_in_time(rig, late):
    rig.live.press_record()
    rig.play(*TUNE)
    rig.clock.to(BAR + late)
    rig.live.press_record()
    rig.clock.to(3 * BAR)
    assert plain(ons(rig.synth, 2 * BAR, 3 * BAR)) == [(float(a), n) for a, n in TUNE_ONS]
    assert all((at % SIXTEENTH) == 0 for at, _ in rig.synth.events)


def start_playing(rig, until):
    rig.metro.toggle_playback()
    rig.metro.refresh_sequencer_params()
    rig.clock.to(until)
    rig.app.instrument_selection_mode.get_current_instrument_short_name.return_value = TRACK


BEAT = TICKS_PER_BEAT


@pytest.mark.parametrize("pressed, beat", [
    (-30, 0), (-5, 0), (0, 0), (1, 0), (6, 0),             # before a beat, on it or just after
    (8, 1), (12, 1), (40, 1),
])
def test_with_the_sequencer_playing_it_counts_from_the_press(rig, pressed, beat):
    start_playing(rig, 2 * BAR + BEAT + pressed)            # (not at a bar line)
    rig.live.press_record()
    origin = 2 * BAR + BEAT + beat * BEAT
    assert rig.live.recording.origin == origin and not rig.live.armed
    rig.play((0, 1, 60), (8, 1, 62), start=origin)
    rig.clock.to(origin + BAR)
    rig.live.press_record()
    rig.synth.events.clear()
    rig.clock.to(origin + 3 * BAR)
    for bar in (1, 2):
        assert ons(rig.synth, origin + bar * BAR, origin + (bar + 1) * BAR) == [(0, 60), (8, 62)]


def test_a_note_before_the_next_beat_is_kept_where_it_was_played(rig):
    start_playing(rig, 2 * BAR + 16)
    rig.live.press_record()
    assert rig.live.recording.origin == 2 * BAR + BEAT
    rig.play((2, 1, 60), start=2 * BAR)
    assert rig.live.recording.origin == 2 * BAR
    rig.clock.to(3 * BAR)
    rig.live.press_record()
    rig.synth.events.clear()
    rig.clock.to(4 * BAR)
    assert ons(rig.synth, 3 * BAR, 4 * BAR) == [(2, 60)]


def test_a_take_with_no_notes_leaves_the_pattern(rig):
    before = rig.seq.get_state()
    start_playing(rig, BAR)
    rig.live.press_record()
    assert rig.seq.live_recording
    rig.clock.to(3 * BAR)
    rig.live.poll()
    rig.live.press_record()
    assert rig.seq.get_state() == before and not rig.seq.live_recording
    assert rig.live.undo_state is None and rig.live.recording is None


def test_other_tracks_play_on(rig):
    rig.live.press_record()
    rig.play(*TUNE)
    rig.clock.to(BAR)
    assert rig.app.instruments[OTHER].midi_out_device.events


def test_undo_swaps_the_old_pattern_and_the_recording(rig):
    rig.seq.pitch[0:8] = [7] * 8
    rig.seq.locks[0][0][0] = 0.5
    rig.live.press_record()
    rig.play(*TUNE)
    rig.clock.to(BAR)
    rig.live.press_record()
    new = rig.seq.get_state()
    assert rig.seq.pitch[0] == 0 and not rig.seq.step_has_locks(0)
    assert rig.live.on_button_pressed(P.BUTTON_UNDO) is True
    assert rig.seq.pitch[0] == 7 and rig.seq.locks[0][0][0] == 0.5
    rig.live.on_button_pressed(P.BUTTON_UNDO)
    assert rig.seq.get_state() == new
    rig.synth.events.clear()
    rig.clock.to(3 * BAR)
    assert plain(ons(rig.synth, 2 * BAR, 3 * BAR)) == [(float(a), n) for a, n in TUNE_ONS]


def test_the_recording_is_saved_in_its_clip(rig):
    rig.live.press_record()
    rig.play(*TUNE)
    rig.clock.to(BAR)
    rig.live.press_record()
    recorded = rig.seq.get_state()
    rig.seq.load_state(clip=3)
    assert rig.seq.get_state() != recorded
    rig.seq.load_state(clip=0)
    assert rig.seq.get_state() == recorded


def test_stopping_ends_the_recording_and_play_starts_it_from_the_top(rig):
    rig.live.press_record()
    rig.play(*TUNE)
    rig.clock.to(BAR - 10)
    rig.metro.toggle_playback()
    assert rig.live.recording is None and rig.seq.pages == 1
    start = -(-rig.clock.position // 3) * 3
    rig.metro.toggle_playback()
    rig.metro.refresh_sequencer_params()
    rig.synth.events.clear()
    rig.clock.to(start + BAR)
    assert plain(ons(rig.synth, start, start + BAR)) == [(float(a), n) for a, n in TUNE_ONS]


def test_choosing_another_track_or_clip_keeps_what_was_played(rig):
    rig.app.instrument_selection_mode.get_current_instrument_short_name.return_value = TRACK
    for leave in (lambda: rig.live.track_selected(OTHER), lambda: rig.live.clip_leaving(TRACK)):
        rig.live.press_record()
        rig.live.note_on(TRACK, 61, 100)
        rig.live.track_selected(TRACK)
        rig.live.clip_leaving(OTHER)
        assert rig.live.recording is not None
        leave()
        assert rig.live.recording is None and not rig.seq.live_recording
        assert rig.seq.pitch[0] == 1


def test_it_ends_by_itself_when_the_clip_is_full(rig):
    rig.live.press_record()
    rig.play(*[(i, 1, 48 + i % 12) for i in range(34)])
    rig.live.poll()
    assert rig.live.recording is None and rig.seq.pages == 4


def test_record_again_before_a_note_cancels(rig):
    before = rig.seq.get_state()
    rig.live.press_record()
    rig.live.press_record()
    rig.live.note_on(TRACK, 60, 100)
    assert rig.live.recording is None and rig.live.undo_state is None and rig.seq.get_state() == before


def test_a_midi_stop_mid_take_keeps_it(rig):
    rig.live.press_record()
    rig.play(*TUNE)
    rig.live.poll()
    rig.metro.sequencer_is_playing = False
    rig.clock.reset()
    rig.live.poll()
    assert rig.live.recording is None and not rig.seq.live_recording
    assert rig.seq.octave[0] == 5


def test_record_and_undo_lights(rig, push):
    def lit(button):
        return [c for c in push.buttons.set_button_color.call_args_list if c.args[0] == button][-1]
    rig.live.update_buttons()
    assert lit(P.BUTTON_RECORD).args[1] == definitions.OFF_BTN_COLOR and lit(P.BUTTON_UNDO).args[1] == definitions.BLACK
    rig.live.press_record()
    rig.live.poll()
    assert lit(P.BUTTON_RECORD).args[1] == definitions.RED
    rig.live.note_on(TRACK, 60, 100)
    rig.clock.to(SIXTEENTH // 2)
    rig.live.poll()
    assert lit(P.BUTTON_RECORD).args[1] == definitions.WHITE           # a flash on the beat
    rig.clock.to(SIXTEENTH * 2)
    rig.live.poll()
    assert lit(P.BUTTON_RECORD).args[1] == definitions.RED
    rig.live.press_record()
    rig.live.poll()
    assert lit(P.BUTTON_RECORD).args[1] == definitions.OFF_BTN_COLOR
    assert lit(P.BUTTON_UNDO).args[1] == definitions.OFF_BTN_COLOR
