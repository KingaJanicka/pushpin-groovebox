"""The web page's sequence editor: a clip as a table of stages, and edits to it.

A clip's tracks hold 64 steps a page: 8 stages of 8. The gate track uses all 8
of a stage's steps (its pulses, from the bottom pad up); pitch, octave,
velocity and lock scale hold one value a stage (in all 8 of its steps); the
mutes/skips track has the skip in a stage's first step and its probability in
the other 7 (the one that's on). The aux tracks play nothing and aren't shown.

A clip a track is on is edited in its sequencer, so the edit plays at once
(and the Push's pads follow); any other clip in its file, so that nothing but
the edited values changes in it (its locks, its timing).
"""
from __future__ import annotations

import json
from typing import Any

import definitions
from definitions import TRACK_NAMES_METRO
from sequencer import sequencer_metro
from sequencer.sequencer_metro import (
    LENGTH_TRACKS, MAX_PAGES, STAGES, STEPS_PER_PAGE, STEPS_PER_STAGE, Gate,
)
from sequencer.sequencer_params import DEFAULT_TIMING

PITCH, OCTAVE, VELOCITY, GATE, SKIPS, LOCK_SCALE = TRACK_NAMES_METRO[:6]
VALUE_LAYERS = (PITCH, OCTAVE, VELOCITY, LOCK_SCALE)
PITCHES = 13                   # semitones 0-12: the scale's 8 notes and their sharps
PROBABILITIES = 7              # out of 6: 0 (never) to 6 (always)
GATE_NAMES = {Gate.NONE: "none", Gate.ON: "on", Gate.OFF: "off", Gate.TIE: "tie"}
GATES = {name: value for value, name in GATE_NAMES.items()}


def colors() -> dict[str, str]:
    """The colours the Push's pads use on each sequencer page, as CSS: each
    layer's own, and the gate page's rest, tie and empty pads."""
    from modes.metro_sequencer_mode import TRACK_COLORS     # (it imports the sequencer)

    def css(rgb: list[int]) -> str:
        return "#%02x%02x%02x" % tuple(int(c) for c in rgb)
    out = {layer: css(definitions.get_color_rgb(name)) for layer, name in TRACK_COLORS.items()}
    out.update({
        "rest": css(definitions.get_color_rgb(definitions.OFF_BTN_COLOR)),
        "tie": css(definitions.GREEN_RGB),
        "none": css(definitions.BLACK_RGB),
        "past": css(definitions.GRAY_DARK_RGB),
    })
    return out


def refused(text: str) -> definitions.ActionRefused:
    return definitions.ActionRefused(text)


# ------------------------------------------------------------ the two clips

class LiveClip:
    """The clip a track is on: its sequencer's lists (a whole clip long)."""

    def __init__(self, seq: Any) -> None:
        self.seq = seq

    @property
    def pages(self) -> int:
        return self.seq.pages

    def get(self, name: str) -> list[Any]:
        return self.seq.get_track_by_name(name)

    def set(self, name: str, index: int, value: Any) -> None:
        self.seq.set_state(name, index, value)

    def length(self, name: str) -> int:
        return self.seq.get_track_length(name)

    def set_length(self, name: str, length: int) -> None:
        self.seq.set_track_length(name, length)

    def has_locks(self, step: int) -> bool:
        return any(v is not None for device in self.seq.locks[step] for v in device)


class FileClip:
    """A clip in its file (or, with none, the empty clip): the first page in
    the top-level lists, the others in "more_pages"."""

    def __init__(self, dump: dict[str, Any]) -> None:
        self.dump = dump

    @property
    def pages(self) -> int:
        timing = self.dump.get("timing")
        pages = (timing if isinstance(timing, dict) else DEFAULT_TIMING).get("pages", 1)
        return min(max(int(pages), 1), MAX_PAGES)

    def page_dict(self, page: int, make: bool = False) -> dict[str, Any] | None:
        if page == 0:
            return self.dump
        more = self.dump.setdefault("more_pages", []) if make else self.dump.get("more_pages") or []
        while make and len(more) < page:
            more.append({"locks": [], **sequencer_metro.empty_page()})
        return more[page - 1] if page <= len(more) else None

    def get(self, name: str) -> list[Any]:
        values = []
        for page in range(self.pages):
            d = self.page_dict(page)
            values += list(d[name]) if d is not None else sequencer_metro.empty_page()[name]
        return values

    def set(self, name: str, index: int, value: Any) -> None:
        self.page_dict(index // STEPS_PER_PAGE, make=True)[name][index % STEPS_PER_PAGE] = value

    def length(self, name: str) -> int:
        stages = STAGES * self.pages
        return min((self.dump.get("track_lengths") or {}).get(name, stages), stages)

    def set_length(self, name: str, length: int) -> None:
        lengths = dict(self.dump.get("track_lengths") or {})
        if length >= STAGES * self.pages:
            lengths.pop(name, None)
        else:
            lengths[name] = length
        if lengths:
            self.dump["track_lengths"] = lengths
        else:
            self.dump.pop("track_lengths", None)

    def has_locks(self, step: int) -> bool:
        page, at = divmod(step, STEPS_PER_PAGE)
        if page == 0:
            locks = self.dump.get("locks") or []
            return at < len(locks) and any(v is not None for device in locks[at] for v in device)
        d = self.page_dict(page)
        return d is not None and any(lock[0] == at for lock in d.get("locks", ()))


def open_clip(app: Any, track: str, clip: int) -> tuple[Any, bool]:
    """(the clip, whether its track is on it)."""
    clips = app.clip_selection_mode
    if clips.last_pad_in_column_pressed[track][0] == clip:
        return LiveClip(clips.sequencer(track)), True
    text = clips.sequencer(track).read_clip(clip)
    dump = json.loads(text) if text is not None else sequencer_metro.init_state()
    if not isinstance(dump, dict):
        raise refused("That clip can't be read")
    return FileClip(dump), False


# ----------------------------------------------------------------- the table

def _number(value: Any, top: int) -> int:
    """A stored value as a number (False and None are 0, as the sequencer plays them)."""
    try:
        return min(max(int(value or 0), 0), top)
    except (TypeError, ValueError):
        return 0


def table(app: Any, track: str, clip: int) -> dict[str, Any]:
    c, playing = open_clip(app, track, clip)
    stages = STAGES * c.pages
    lists = {name: c.get(name) for name in (PITCH, OCTAVE, VELOCITY, GATE, SKIPS, LOCK_SCALE)}
    first = [s * STEPS_PER_STAGE for s in range(stages)]

    def probability(s: int) -> int:
        on = [x for x in range(PROBABILITIES) if lists[SKIPS][first[s] + 1 + x] is True]
        return on[-1] if on else 1        # (as probability_for_step: none on is 1)

    names = app.clip_selection_mode
    return {
        "track": track, "clip": clip, "playing": playing,
        "name": names.clip_name(track, clip),
        "pages": c.pages, "stages": stages,
        "lengths": {name: c.length(name) for name in LENGTH_TRACKS},
        "pitch": [_number(lists[PITCH][i], PITCHES - 1) for i in first],
        "octave": [_number(lists[OCTAVE][i], 7) for i in first],
        "velocity": [_number(lists[VELOCITY][i], 7) for i in first],
        "lock_scale": [_number(lists[LOCK_SCALE][i], 7) for i in first],
        "gate": [[GATE_NAMES.get(lists[GATE][i + k], "none") for k in range(STEPS_PER_STAGE)] for i in first],
        "skip": [lists[SKIPS][i] is True for i in first],
        "probability": [probability(s) for s in range(stages)],
        "locks": [any(c.has_locks(i + k) for k in range(STEPS_PER_STAGE)) for i in first],
        "colors": colors(),
    }


# ------------------------------------------------------------------- editing

def _check_int(value: Any, top: int, what: str) -> int:
    if type(value) is not int or not 0 <= value <= top:
        raise refused(f"No such {what}")
    return value


def edit(app: Any, track: str, clip: int, change: Any) -> str:
    """One change: {"layer", "stage", "value"}, or {"length": layer, "value"}."""
    if not isinstance(change, dict):
        raise refused("No such change")
    c, playing = open_clip(app, track, clip)
    stages = STAGES * c.pages
    if "length" in change:
        layer = change["length"]
        if layer not in LENGTH_TRACKS:
            raise refused("That row has no length")
        length = _check_int(change.get("value"), stages, "length")
        if length < 1:
            raise refused("No such length")
        c.set_length(layer, length)
        said = f"{layer.replace('_', ' ')} plays {length} stages"
    else:
        layer = change.get("layer")
        stage = _check_int(change.get("stage"), stages - 1, "stage")
        start = stage * STEPS_PER_STAGE
        value = change.get("value")
        if layer in VALUE_LAYERS:
            value = _check_int(value, PITCHES - 1 if layer == PITCH else 7, "value")
            for k in range(STEPS_PER_STAGE):
                c.set(layer, start + k, value)
        elif layer == "gate":
            pulses = _gate_pulses(value)
            for k, pulse in enumerate(pulses):
                c.set(GATE, start + k, pulse)
        elif layer == "skip":
            if not isinstance(value, bool):
                raise refused("No such value")
            c.set(SKIPS, start, value)
        elif layer == "probability":
            value = _check_int(value, PROBABILITIES - 1, "probability")
            for x in range(PROBABILITIES):
                c.set(SKIPS, start + 1 + x, x == value)
        else:
            raise refused("No such row")
        said = f"Stage {stage + 1}: {layer.replace('_', ' ')}"
    _save(app, track, clip, c, playing)
    return said


def _gate_pulses(value: Any) -> list[Any]:
    """A stage's 8 pulses from the bottom: a stack of on/off/tie with nothing
    above it, at least one pulse high (as the pads keep it)."""
    if not isinstance(value, list) or len(value) != STEPS_PER_STAGE or any(v not in GATES for v in value):
        raise refused("No such gate")
    height = next((k for k, v in enumerate(value) if v == "none"), STEPS_PER_STAGE)
    if height == 0 or any(v != "none" for v in value[height:]):
        raise refused("A stage's pulses go up from its first, with nothing above the top one")
    return [GATES[v] for v in value]


def _save(app: Any, track: str, clip: int, c: Any, playing: bool) -> None:
    clips = app.clip_selection_mode
    if playing:
        # (saved to its file with the others; the pads show the edit)
        metro = app.metro_sequencer_mode
        metro.update_pads_to_seq_state(track)
        app.pads_need_update = True
    else:
        if c.dump.get("gate") and c.dump["gate"][0] is Gate.NONE:
            c.dump["gate"][0] = Gate.ON          # (as load_state: step 1 always plays)
        clips.replace_clip(track, clip, json.dumps(c.dump), clips.clip_name(track, clip))
