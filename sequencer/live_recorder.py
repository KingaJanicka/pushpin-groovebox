"""Live record (#247): turns notes played on the keyboard into a clip's stages.

Pure: no Push, clock or files. modes/live_record.py feeds it the notes.

A stage has one note (pitch, octave, velocity) and 1 to 8 pulses, each a note, a
tie (the note before, held on) or a rest. So what was played is put on the
pulses' grid one note at a time, then cut into stages wherever the pitch or
octave changes. Repeats of a note stack up in one stage however hard each was
played, to take few pages: the stage gets their average velocity.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from sequencer.scheduler import TICKS_PER_BEAT, TICKS_PER_STEP_TICK
from sequencer.sequencer_metro import (
    MAX_PAGES, STAGES, STEPS_PER_PAGE, STEPS_PER_STAGE, Gate, empty_page,
)

BAR = 4 * TICKS_PER_BEAT                  # positions are in the scheduler's ticks
MAX_STAGES = STAGES * MAX_PAGES
MAX_PULSES = MAX_STAGES * STEPS_PER_STAGE
# RECORD pressed up to this much of a loop late still ends it at the bar line
LATE_FRACTION = 1 / 8


@dataclass
class Note:
    start: float
    note: int
    velocity: int
    end: float | None = None              # None: still held


@dataclass
class Stage:
    note: tuple[int, int] | None          # (pitch, octave) as the tracks hold them
    pulses: list = field(default_factory=list)      # gates
    velocities: list[int] = field(default_factory=list)     # of the pulses with a note

    @property
    def velocity(self) -> int:
        return math.floor(sum(self.velocities) / len(self.velocities) + 0.5)


def pulse_ticks(time_scale: int) -> int:
    """How long one pulse lasts at a clip's Seq Time Scale."""
    return time_scale * TICKS_PER_STEP_TICK


def loop_unit(time_scale: int) -> int:
    """What a recording's length is a whole number of: the fewest bars that fill
    a page's 8 stages. A time scale that doesn't divide a bar gets 16 pulses."""
    pulse = pulse_ticks(time_scale)
    if BAR % pulse:
        return 2 * STAGES * pulse
    return math.lcm(BAR, STAGES * pulse)


def loop_length(elapsed: float, time_scale: int) -> int:
    """The loop for a recording ended after ``elapsed``: rounded up to whole
    units, unless it only just ran over."""
    unit = loop_unit(time_scale)
    units = max(1, math.ceil(elapsed / unit - LATE_FRACTION))
    return min(units, max(1, MAX_PULSES * pulse_ticks(time_scale) // unit)) * unit


def sequencer_note(note: int) -> tuple[int, int]:
    """A played note as the pitch and octave tracks have it. Past the octave
    track's top, the same note in its highest octave."""
    return note % 12, min(note // 12, 7)


def to_pulses(notes: list[Note], count: int, pulse: int) -> list:
    """``count`` pulses, each None (a rest) or (note, velocity track value, whether it starts there).
    One note at a time: a new one ends the one before."""
    placed: list[tuple[int, int, Note]] = []
    for played in notes:
        start = max(math.floor(played.start / pulse + 0.5), 0)
        if start >= count:
            continue
        end = count if played.end is None else max(math.floor(played.end / pulse + 0.5), start + 1)
        while placed and placed[-1][0] >= start:
            placed.pop()                  # together on one pulse: the last one
        if placed:
            before = placed[-1]
            placed[-1] = (before[0], min(before[1], start), before[2])
        placed.append((start, min(end, count), played))
    pulses: list = [None] * count
    for start, end, played in placed:
        velocity = min(max(played.velocity, 0) // 16, 7)
        for pulse_idx in range(start, end):
            pulses[pulse_idx] = (sequencer_note(played.note), velocity, pulse_idx == start)
    return pulses


def to_stages(pulses: list) -> list[Stage]:
    """The pulses in as few stages as they fit."""
    stages: list[Stage] = []
    for pulse in pulses:
        stage = stages[-1] if stages else None
        if stage is None or len(stage.pulses) == STEPS_PER_STAGE or (
                pulse is not None and stage.note not in (None, pulse[0])):
            stage = Stage(None)
            stages.append(stage)
        if pulse is None:
            stage.pulses.append(Gate.OFF)
        else:
            stage.note = pulse[0]
            stage.velocities.append(pulse[1])
            stage.pulses.append(Gate.ON if pulse[2] else Gate.TIE)
    return stages


def fill_pages(stages: list[Stage]) -> list[Stage]:
    """Split the longest stages until they fill whole pages (an unused stage
    would otherwise play), where a note starts if one does."""
    stages = list(stages)
    while len(stages) % STAGES:
        longest = max(range(len(stages)), key=lambda i: len(stages[i].pulses))
        stage = stages[longest]
        half = len(stage.pulses) / 2
        cut = min(range(1, len(stage.pulses)), key=lambda i: (stage.pulses[i] is not Gate.ON, abs(i - half)))
        stages[longest:longest + 1] = [
            Stage(stage.note, stage.pulses[:cut], stage.velocities), Stage(stage.note, stage.pulses[cut:], stage.velocities)]
    return stages


def record(notes: list[Note], elapsed: float, time_scale: int) -> tuple[list[Stage], int]:
    """The stages for ``notes`` (positions from the recording's start), and the
    loop's length. What doesn't fit a clip's 32 stages is left off the end: whole
    bars first, then notes."""
    pulse, unit = pulse_ticks(time_scale), loop_unit(time_scale)
    length = loop_length(elapsed, time_scale)
    notes = list(notes)
    while True:
        stages = to_stages(to_pulses(notes, length // pulse, pulse))
        if len(stages) <= MAX_STAGES:
            return fill_pages(stages), length
        if length > unit:
            length -= unit
        else:
            notes.pop()


def is_full(notes: list[Note], elapsed: float, time_scale: int) -> bool:
    """Whether the recording can't go on: no more pulses, or stages, in a clip."""
    pulse = pulse_ticks(time_scale)
    count = math.ceil(elapsed / pulse)
    return count >= MAX_PULSES or len(to_stages(to_pulses(notes, count, pulse))) > MAX_STAGES


def tracks_for(stages: list[Stage]) -> tuple[dict[str, list], int]:
    """Every sequencer track's list (TRACK_NAMES_METRO, all MAX_PAGES pages) for
    ``stages``, and how many pages they are."""
    tracks = {name: values * MAX_PAGES for name, values in empty_page().items()}
    names = list(tracks)
    note = next(((*stage.note, stage.velocity) for stage in stages if stage.note is not None), None)
    for idx, stage in enumerate(stages):
        if stage.note is not None:        # (a stage of rests shows the note before it)
            note = (*stage.note, stage.velocity)
        first = idx * STEPS_PER_STAGE
        steps = slice(first, first + STEPS_PER_STAGE)
        if note is not None:
            for name, value in zip(names[:3], note):
                tracks[name][steps] = [value] * STEPS_PER_STAGE
        tracks[names[3]][steps] = stage.pulses + [Gate.NONE] * (STEPS_PER_STAGE - len(stage.pulses))
    return tracks, math.ceil(len(stages) / STAGES)
