"""The sequencers' clock: step ticks, note-offs and MIDI clock out.

Replaces isobar's Timeline, which ticked 480 times a beat over every Track and
built a Track (and a thread) for every note. This thread sleeps until the next
thing is due and does nothing else.

Positions are counted on a grid of TICKS_PER_BEAT (48), the least that holds
both the sequencers' ticks (16 a beat) and MIDI clock (24 a beat).

The clock is either internal, at ``tempo``, or follows incoming MIDI clock: a
MIDI input calls tick()/start()/stop()/reset() (isobar's MidiInputDevice does,
on its ``clock_target``). Then each pulse allows two grid ticks, and the one
between pulses is timed by the measured pulse period.
"""

from __future__ import annotations

import heapq
import itertools
import logging
import os
import sys
import threading
import time
from typing import Any, Callable

logger = logging.getLogger(__name__)
# push2_python sets the root logger to ERROR, which would hide the late warnings
logger.setLevel(logging.INFO)

TICKS_PER_BEAT = 48
TICKS_PER_STEP_TICK = TICKS_PER_BEAT // 16
TICKS_PER_CLOCK = TICKS_PER_BEAT // 24
# A MIDI start is sent this long before the first clock
START_DELAY_SECONDS = 0.002
# Internal clock: further behind than this, carry on from now (no burst)
MAX_CATCH_UP_SECONDS = 0.1
# Later than this is a hiccup: logged, at most once a second
LATE_WARNING_SECONDS = 0.02
# A longer gap between pulses is a pause in the incoming clock, not a tempo
MAX_PULSE_SECONDS = 0.25
PULSE_SMOOTHING = 0.2
MIN_TEMPO = 1.0

# How long a woken thread waits for the GIL (Python's default is 5 ms)
SWITCH_INTERVAL_SECONDS = 0.001
# SCHED_FIFO priority of the clock thread. 0 turns it off.
RT_PRIORITY_ENV = "PUSHPIN_SEQ_RT_PRIORITY"
DEFAULT_RT_PRIORITY = 40


def tune_interpreter_for_timing(interval: float = SWITCH_INTERVAL_SECONDS) -> None:
    """Make a thread waiting for the GIL (the clock) ask for it within ``interval``."""
    if sys.getswitchinterval() > interval:
        sys.setswitchinterval(interval)


def rt_priority() -> int:
    """The clock thread's realtime priority from $PUSHPIN_SEQ_RT_PRIORITY (0: off)."""
    value = os.environ.get(RT_PRIORITY_ENV, "").strip()
    if not value:
        return DEFAULT_RT_PRIORITY
    if not value.isdigit():
        logger.warning("%s=%r is not a number; using %d", RT_PRIORITY_ENV, value, DEFAULT_RT_PRIORITY)
        return DEFAULT_RT_PRIORITY
    return min(int(value), 98)


def make_current_thread_realtime(priority: int) -> bool:
    """Ask for SCHED_FIFO for the calling thread (Linux only); whether it was
    granted. Threads it starts don't inherit it (SCHED_RESET_ON_FORK)."""
    if priority <= 0 or not hasattr(os, "sched_setscheduler"):
        return False
    try:
        policy = os.SCHED_FIFO | getattr(os, "SCHED_RESET_ON_FORK", 0)
        os.sched_setscheduler(0, policy, os.sched_param(priority))   # 0: this thread
    except (OSError, ValueError) as e:
        logger.info("Sequencer clock stays at normal priority (%s)", e)
        return False
    return True


class Scheduler:
    def __init__(
        self,
        tempo: float = 120,
        external: bool = False,
        realtime_priority: int | None = None,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self.external = external
        self.realtime_priority = rt_priority() if realtime_priority is None else realtime_priority
        self.output_devices: list[Any] = []
        self.step_callbacks: list[Callable[[], Any]] = []
        self._now = now
        self._cond = threading.Condition()
        self._thread: threading.Thread | None = None
        self._generation = 0            # a thread runs while it is of this generation
        self._seconds_per_tick = self._tick_seconds(tempo)
        self._pos = 0                   # the next grid tick to run
        self._current = 0               # the one running, or run last
        self._anchor = (0.0, 0.0)       # (time, position): what positions are timed from
        self._limit = 0                 # external: ticks before this one may run
        self._last_pulse: float | None = None
        self._note_offs: list[tuple[float, int, Any, int, int]] = []
        self._order = itertools.count()
        self._last_warning = float("-inf")

    # ------------------------------------------------------------ settings

    @staticmethod
    def _tick_seconds(tempo: float) -> float:
        return 60.0 / (max(float(tempo), MIN_TEMPO) * TICKS_PER_BEAT)

    @property
    def tempo(self) -> float:
        return 60.0 / (self._seconds_per_tick * TICKS_PER_BEAT)

    @tempo.setter
    def tempo(self, tempo: float) -> None:
        if self.external:
            return                      # the incoming clock's
        with self._cond:
            now = self._now()
            if self.running:
                # Carry on from the position reached so far at the new tempo
                at, pos = self._anchor
                self._anchor = (now, pos + (now - at) / self._seconds_per_tick)
            self._seconds_per_tick = self._tick_seconds(tempo)
            self._cond.notify_all()

    @property
    def current_time(self) -> float:
        """The position in beats."""
        return self._current / TICKS_PER_BEAT

    @property
    def position(self) -> int:
        """The next grid tick to run (TICKS_PER_BEAT a beat)."""
        return self._pos

    @property
    def step_tick(self) -> int:
        """The sequencer tick running, or run last."""
        return self._current // TICKS_PER_STEP_TICK

    @property
    def running(self) -> bool:
        return self._thread is not None

    def add_output_device(self, device: Any) -> None:
        """Send MIDI clock, start and stop to ``device``."""
        self.output_devices.append(device)

    def every_step_tick(self, callback: Callable[[], Any]) -> None:
        """Call ``callback`` 16 times a beat, on the clock thread."""
        self.step_callbacks.append(callback)

    # ----------------------------------------------------------- transport

    def background(self) -> None:
        """Start the clock (if it isn't running), from where it stopped."""
        if self.running and not self.external:
            return
        for device in self.output_devices:
            self._call(device.start)
        self._start_thread()

    start = background                  # (a MIDI input's name for it)

    def listen(self) -> None:
        """External: be ready for the incoming clock's pulses."""
        self._start_thread()

    def _start_thread(self) -> None:
        with self._cond:
            if self.running:
                return
            self._generation += 1
            if not self.external:
                self._anchor = (self._now() + START_DELAY_SECONDS, self._pos)
            self._thread = threading.Thread(
                target=self._run, args=(self._generation,), name="sequencer-clock", daemon=True
            )
            self._thread.start()

    def stop(self) -> None:
        """Stop, and end every note. An external clock's pulses still count."""
        if not self.external:
            with self._cond:
                thread, self._thread = self._thread, None
                self._generation += 1
                self._cond.notify_all()
            # The old thread is gone before a new one can start
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=1.0)
        self._end_notes()
        for device in self.output_devices:
            self._call(device.all_notes_off)
            self._call(device.stop)

    def reset(self) -> None:
        """Back to position 0, ending the notes that are on."""
        with self._cond:
            self._pos = self._current = 0
            self._limit = 0
            if not self.external:
                self._anchor = (self._now(), 0.0)
            self._cond.notify_all()
        self._end_notes()

    def tick(self) -> None:
        """External: one incoming MIDI clock pulse (24 a beat)."""
        with self._cond:
            now = self._now()
            if self._last_pulse is not None:
                period = now - self._last_pulse
                if 0 < period <= MAX_PULSE_SECONDS:
                    measured = period / TICKS_PER_CLOCK
                    self._seconds_per_tick += PULSE_SMOOTHING * (measured - self._seconds_per_tick)
            self._last_pulse = now
            self._anchor = (now, self._limit)
            self._limit += TICKS_PER_CLOCK
            self._cond.notify_all()

    # --------------------------------------------------------------- notes

    def play_note(self, note: int, velocity: float, gate: float, device: Any, channel: int = 0) -> None:
        """Play ``note`` now and end it ``gate`` beats on, on the device it
        started on (the track may have switched engines since)."""
        if int(velocity) <= 0 or gate <= 0:
            return
        device.note_on(note, int(velocity), channel)
        with self._cond:
            off = self._current + gate * TICKS_PER_BEAT
            heapq.heappush(self._note_offs, (off, next(self._order), device, note, channel))

    def extend_note(self, note: int, gate: float, device: Any, channel: int = 0) -> bool:
        """Hold ``note``, if it is still on, until ``gate`` beats from now
        instead of playing it again. False when it isn't on."""
        with self._cond:
            held = [n for n in self._note_offs if n[2] is device and n[3:] == (note, channel)]
            if not held:
                return False
            off = max(self._current + gate * TICKS_PER_BEAT, *(n[0] for n in held))
            self._note_offs = [n for n in self._note_offs if n not in held]
            self._note_offs.append((off, next(self._order), device, note, channel))
            heapq.heapify(self._note_offs)
            return True

    def _end_notes(self) -> None:
        with self._cond:
            notes, self._note_offs = self._note_offs, []
        for _, _, device, note, channel in notes:
            self._call(device.note_off, note, channel)

    # -------------------------------------------------------------- thread

    def _due(self, position: float) -> float:
        at, pos = self._anchor
        return at + (position - pos) * self._seconds_per_tick

    def _next(self) -> tuple[float, bool] | None:
        """(when, is it a note-off) of what comes next; None: wait for a pulse.
        A note-off comes before a tick at the same position, so a repeated
        note isn't cut by its own predecessor's end."""
        if self._note_offs and self._note_offs[0][0] <= self._pos + 1e-6:
            position, is_off = self._note_offs[0][0], True
        else:
            position, is_off = self._pos, False
        if self.external and position >= self._limit:
            return None
        return self._due(position), is_off

    def run_due(self) -> float | None:
        """Run the next thing if it is due. Seconds until it is otherwise:
        0 when something ran, None when only a pulse can bring it."""
        with self._cond:
            upcoming = self._next()
            if upcoming is None:
                return None
            due, is_off = upcoming
            late = self._now() - due
            # (the clock's resolution is finer than this)
            if late < -1e-7:
                return -late
            self._check_lateness(late)
            if is_off:
                _, _, device, note, channel = heapq.heappop(self._note_offs)
            else:
                position = self._current = self._pos
                self._pos += 1
        if is_off:
            self._call(device.note_off, note, channel)
        else:
            if position % TICKS_PER_CLOCK == 0:
                for out in self.output_devices:
                    self._call(out.tick)
            if position % TICKS_PER_STEP_TICK == 0:
                for callback in self.step_callbacks:
                    self._call(callback)
        return 0.0

    def _check_lateness(self, late: float) -> None:
        if late > LATE_WARNING_SECONDS:
            now = self._now()
            if now - self._last_warning >= 1.0:
                self._last_warning = now
                logger.warning("Sequencer clock was %.0f ms late", late * 1000)
        if late > MAX_CATCH_UP_SECONDS and not self.external:
            at, pos = self._anchor
            self._anchor = (at + late, pos)

    def _run(self, generation: int) -> None:
        make_current_thread_realtime(self.realtime_priority)
        while True:
            with self._cond:
                if generation != self._generation:
                    return
            wait = self.run_due()
            if wait == 0.0:
                continue
            with self._cond:
                if generation != self._generation:
                    return
                # Again under the lock: a pulse, reset or tempo change may
                # have come in since
                upcoming = self._next()
                if upcoming is None:
                    self._cond.wait()
                else:
                    remaining = upcoming[0] - self._now()
                    if remaining > 0:
                        self._cond.wait(remaining)

    @staticmethod
    def _call(function: Callable[..., Any], *args: Any) -> None:
        """One track's or port's error mustn't stop the clock."""
        try:
            function(*args)
        except Exception:
            logger.exception("Sequencer clock: %r failed", function)
