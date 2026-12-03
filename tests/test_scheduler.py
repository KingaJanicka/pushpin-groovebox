"""Scheduler: the sequencers' clock, driven by hand on a fake time, and a few
tests of the real thread. Plus the per-step savings on the clock thread."""
import threading
import time
from unittest.mock import MagicMock, patch

import pytest

from sequencer import scheduler
from sequencer.scheduler import MAX_CATCH_UP_SECONDS, Scheduler
from sequencer.sequencer_metro import SequencerMetro
from sequencer.sequencer_params import SequencerParams


class Rig:
    """A Scheduler on a fake time, "running" with no thread of its own."""

    def __init__(self, external=False, tempo=120):
        self.t = 100.0
        self.s = Scheduler(tempo, external=external, realtime_priority=0, now=lambda: self.t)
        self.s._thread = object()
        self.s._anchor = (self.t, 0)
        self.log = []
        self.s.every_step_tick(lambda: self.log.append(("step", self.t)))

    def device(self, name="dev"):
        d = MagicMock()
        d.note_on.side_effect = lambda n, v, c: self.log.append(("on", self.t, name, n, v))
        d.note_off.side_effect = lambda n, c: self.log.append(("off", self.t, name, n))
        d.tick.side_effect = lambda: self.log.append(("clock", self.t))
        return d

    def advance(self, seconds):
        end = self.t + seconds
        while True:
            wait = self.s.run_due()
            if wait == 0.0:
                continue
            if wait is None or self.t + wait > end + 1e-9:
                break
            self.t += wait
        self.t = end

    def times(self, kind):
        return [e[1] - 100.0 for e in self.log if e[0] == kind]


def test_sixteen_step_ticks_and_24_clocks_a_beat():
    r = Rig()
    r.s.add_output_device(r.device())
    r.advance(0.4999)
    assert r.times("step") == pytest.approx([i * 0.5 / 16 for i in range(16)])
    assert r.times("clock") == pytest.approx([i * 0.5 / 24 for i in range(24)])
    assert r.s.current_time == pytest.approx(47 / 48)


def test_no_drift_over_a_thousand_beats():
    r = Rig(tempo=133)
    r.advance(1000 * 60 / 133 + 1e-6)
    assert r.times("step")[-1] == pytest.approx(1000 * 60 / 133, abs=1e-6)


def test_a_note_ends_after_its_gate():
    r = Rig()
    d = r.device()
    r.advance(0.01)
    r.s.play_note(60, 100.7, 0.25, d)
    r.advance(0.5)
    assert ("on", 100.01, "dev", 60, 100) in r.log
    assert r.times("off") == pytest.approx([0.125])      # from the tick it was played on


def test_gates_are_not_rounded_to_the_grid():
    r = Rig()
    r.advance(0)
    r.s.play_note(60, 100, 0.26, r.device())
    r.advance(0.5)
    assert r.times("off") == pytest.approx([0.13])


def test_a_note_off_comes_before_a_step_at_the_same_time():
    r = Rig()
    d = r.device()
    r.s.every_step_tick(lambda: r.s.play_note(60, 100, 0.0625, d))
    r.advance(0.04)
    assert [e[0] for e in r.log if e[0] != "step"] == ["on", "off", "on"]


def test_a_silent_note_is_not_played():
    r = Rig()
    d = r.device()
    r.s.play_note(60, 0, 0.25, d)
    r.s.play_note(60, 100, 0, d)
    assert not d.note_on.called and not r.s._note_offs


def test_a_note_ends_on_the_device_it_started_on():
    r = Rig()
    a, b = r.device("a"), r.device("b")
    r.s.play_note(60, 100, 0.3, a)
    r.s.play_note(60, 100, 0.3, b)
    r.advance(0.5)
    assert sorted(e[2] for e in r.log if e[0] == "off") == ["a", "b"]


def test_tempo_change_keeps_the_position():
    r = Rig()
    r.advance(0.25)                                      # half a beat
    r.s.tempo = 60
    r.log.clear()
    r.advance(0.5)                                       # half a beat at 60
    assert r.s.current_time == pytest.approx(1.0)
    assert r.s.tempo == pytest.approx(60)


def test_tempo_is_never_zero_or_negative():
    r = Rig()
    r.s.tempo = -5
    assert r.s.tempo == pytest.approx(scheduler.MIN_TEMPO)


def test_a_short_stall_catches_up_on_the_grid():
    r = Rig()
    r.advance(0.0)
    r.t += 0.07
    r.advance(0.43)
    assert r.times("step")[-1] == pytest.approx(0.5)


def test_a_long_stall_is_not_played_as_a_burst(caplog):
    r = Rig()
    r.advance(0.0)
    r.log.clear()
    r.t += MAX_CATCH_UP_SECONDS * 10
    r.advance(0.001)
    assert len(r.times("step")) <= 1
    assert "late" in caplog.text


def test_one_failing_track_does_not_stop_the_others():
    r = Rig()
    r.s.step_callbacks.insert(0, MagicMock(side_effect=RecursionError))
    r.advance(0.1)
    assert len(r.times("step")) == 4


def test_reset_goes_back_to_zero_and_ends_notes():
    r = Rig()
    d = r.device()
    r.advance(0.3)
    r.s.play_note(60, 100, 10, d)
    r.log.clear()
    r.s.reset()
    assert [e[0] for e in r.log] == ["off"]
    r.advance(0)
    assert r.s.current_time == 0 and len(r.times("step")) == 1


# ------------------------------------------------------- incoming MIDI clock


def test_pulses_drive_evenly_spaced_steps():
    r = Rig(external=True)
    for _ in range(48):                                  # two beats at 120
        r.s.tick()
        r.advance(0.5 / 24)
    steps = r.times("step")
    assert len(steps) == 32
    # 16 a beat falls between the pulses: the half-way ones are interpolated
    assert [b - a for a, b in zip(steps, steps[1:])] == pytest.approx([0.5 / 16] * 31)


def test_the_clock_waits_for_the_next_pulse():
    r = Rig(external=True)
    r.s.tick()
    r.advance(5)
    assert r.s.current_time == pytest.approx(1 / 48)
    assert r.s.run_due() is None


def test_an_early_pulse_loses_no_ticks():
    r = Rig(external=True)
    for _ in range(24):                                  # faster than measured so far
        r.s.tick()
        r.advance(0.004)
    assert len(r.times("step")) == 16


def test_the_tempo_is_the_incoming_clocks():
    r = Rig(external=True)
    for _ in range(100):
        r.s.tick()
        r.advance(60 / 90 / 24)
    r.s.tempo = 300                                      # (the encoder: ignored)
    assert r.s.tempo == pytest.approx(90, rel=0.01)


def test_reset_realigns_to_the_next_pulse():
    r = Rig(external=True)
    for _ in range(5):
        r.s.tick()
        r.advance(0.5 / 24)
    r.s.reset()
    r.log.clear()
    assert r.s.run_due() is None
    r.s.tick()
    r.advance(0.001)
    assert len(r.times("step")) == 1


# ---------------------------------------------------------------- the thread


def clock_threads():
    return [t for t in threading.enumerate() if t.name == "sequencer-clock"]


def test_start_and_stop_on_a_real_thread():
    s = Scheduler(120, realtime_priority=0)
    d = MagicMock()
    s.add_output_device(d)
    s.every_step_tick(lambda: s.play_note(60, 100, 50, d))
    s.background()
    s.background()                                       # already running
    time.sleep(0.15)
    assert len(clock_threads()) == 1
    s.stop()
    assert clock_threads() == []
    d.start.assert_called_once()
    d.stop.assert_called_once()
    d.all_notes_off.assert_called_once()
    assert d.note_on.call_count >= 2
    assert d.note_off.call_count == d.note_on.call_count


def test_stop_then_start_leaves_one_clock():
    s = Scheduler(120, realtime_priority=0)
    for _ in range(5):
        s.background()
        s.stop()
    s.background()
    assert len(clock_threads()) == 1
    s.stop()
    assert clock_threads() == []


def test_stop_from_the_clock_thread_does_not_deadlock():
    s = Scheduler(120, realtime_priority=0)
    s.every_step_tick(s.stop)
    s.background()
    deadline = time.monotonic() + 2
    while clock_threads() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert clock_threads() == []


def test_external_stop_keeps_listening():
    s = Scheduler(external=True, realtime_priority=0)
    steps = []
    s.every_step_tick(lambda: steps.append(1))
    s.listen()
    s.stop()
    s.tick()
    time.sleep(0.05)
    assert steps
    s.external = False                                   # (so stop ends the thread)
    s.stop()


def test_rt_priority_setting(monkeypatch):
    monkeypatch.delenv(scheduler.RT_PRIORITY_ENV, raising=False)
    assert scheduler.rt_priority() == scheduler.DEFAULT_RT_PRIORITY
    monkeypatch.setenv(scheduler.RT_PRIORITY_ENV, "0")
    assert scheduler.rt_priority() == 0
    monkeypatch.setenv(scheduler.RT_PRIORITY_ENV, "high")
    assert scheduler.rt_priority() == scheduler.DEFAULT_RT_PRIORITY


def test_realtime_is_not_inherited_and_refusal_is_not_fatal(monkeypatch):
    ask = MagicMock()
    for name, value in (("sched_setscheduler", ask), ("SCHED_FIFO", 1),
                        ("SCHED_RESET_ON_FORK", 0x40000000), ("sched_param", MagicMock())):
        monkeypatch.setattr(scheduler.os, name, value, raising=False)
    assert scheduler.make_current_thread_realtime(40) is True
    assert ask.call_args[0][1] == 0x40000001
    ask.side_effect = PermissionError("no")
    assert scheduler.make_current_thread_realtime(40) is False
    assert scheduler.make_current_thread_realtime(0) is False


# ------------------------------------------- steps without p-locks are cheap


@pytest.fixture
def seq(app):
    s = SequencerMetro.__new__(SequencerMetro)
    s.app = app
    s.name = "INST1"
    instrument = MagicMock()
    instrument.slots = [None] * 16
    instrument.engine.always_shown_slots = (2, 3, 4)
    instrument.devices = MagicMock()
    app.instruments = {"INST1": instrument}
    s.locks = [[[None] * 18 for _ in range(17)] for _ in range(64)]
    s.gate = ["On"] * 64
    s.velocity = [3] * 64
    s.lock_scale = [7] * 64
    s.mutes_skips = [False] * 64
    s.pitch = [0] * 64
    s.octave = [4] * 64
    s.controls_to_reset = []
    s.next_step_index = 1
    s.step_index = 0
    s.timeline = MagicMock()
    s.params = SequencerParams(sequencer_is_playing=True)
    s.held_lock_scale = None
    return s


def test_step_has_locks(seq):
    assert not seq.step_has_locks(5)
    seq.locks[5][3][7] = 0.5
    assert seq.step_has_locks(5)
    assert not seq.step_has_locks(4)


def test_a_step_without_locks_still_plays_and_skips_the_device_walk(seq):
    instrument = seq.app.instruments["INST1"]
    with patch("sequencer.sequencer_metro.random.randint", return_value=1):   # (always plays)
        seq.evaluate_and_play_notes()
    seq.timeline.play_note.assert_called_once()
    instrument.devices.__getitem__.assert_not_called()
    assert seq.held_lock_scale == 1.0   # the lock scale still updates
