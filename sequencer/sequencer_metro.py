from __future__ import annotations

import logging
import asyncio
import copy
import random
import json
import os
import traceback
from pythonosc.udp_client import SimpleUDPClient
from definitions import TRACK_NAMES_METRO
from sequencer.sequencer_params import DEFAULT_TIMING, INF_STEPS, SequencerParams
from utilities.atomic_json import write_text_atomic

logger = logging.getLogger(__name__)

# An empty clip: what a clip with no file of its own loads.
INIT_STATE_FILENAME = "init_state.json"

_init_state_cache: dict = {}


def init_state(path: str = INIT_STATE_FILENAME) -> dict | None:
    """The empty-clip state from ``path`` (read once), or None when missing.

    A fresh copy every call: a sequencer edits its track lists in place, so
    handing out the cached dict made every clip loaded without a file share
    them (an octave set on one track's step changed another's)."""
    if path not in _init_state_cache:
        try:
            with open(path) as f:
                _init_state_cache[path] = json.load(f)
        except (OSError, ValueError):
            return None
    return copy.deepcopy(_init_state_cache[path])


def lockable_controls(device):
    """(lock index, control) for every control a p-lock can be on, across all
    of the device's pages. Locks are recorded and shown at page * 8 + position
    on the page; playing only the page on screen (indexed 0..7) dropped every
    other page's locks and put page 1's on whichever page was showing."""
    pages = getattr(device, "pages", None)
    if not pages:
        yield from enumerate(device.get_visible_controls())
        return
    for page_idx, page in enumerate(pages):
        for position, control in enumerate(page):
            index = page_idx * 8 + position
            if index >= LOCKS_PER_DEVICE:
                return
            yield index, control


def lock_message(control, value):
    """The (address, value) a p-lock of ``value`` on ``control`` plays. A menu's
    locks are item positions: play the item's own message, not the position
    (most of Surge's menus send their position, but not all, and mono2k's
    MOD type sends 21/64/106)."""
    items = getattr(control, "items", None)
    if items:
        idx = min(max(int(round(float(value))), 0), len(items) - 1)
        item = items[idx]
        if item.address is not None and item.value is not None:
            return item.address, float(item.value)
    return control.address, value


class Gate:
    """What a gate pad, and the gate track's step under it, holds.

    Named values, not an Enum: clip files store them as they are (false,
    true, "Off", "Tie"), and the other tracks' pads are plain booleans, so
    the values themselves stay what they always were."""

    NONE = False   # no pad: above the stage's stack, the playhead skips it
    ON = True      # a note
    OFF = "Off"    # in the stack, but silent (a rest)
    TIE = "Tie"    # a note tied to the one before it


def clip_filename(instrument_short_name, clip):
    """The file a track's clip is saved in."""
    return f"seq_metro_{instrument_short_name}_{clip}.json"


# Where each sequencer track's list is kept. The last two tracks' names are
# one ahead of their attributes ("aux_3" is self.aux_2): the names are what
# clip files are saved under, so they stay.
TRACK_ATTRIBUTES = dict(zip(
    TRACK_NAMES_METRO,
    ("pitch", "octave", "velocity", "gate", "mutes_skips", "lock_scale", "aux_2", "aux_3"),
))

# A clip plays 1 to MAX_PAGES pages, one after the other: a page is the 8 stages
# the pads show at once. The sequence's lists always hold every page, so the
# clock thread's index is good whatever clip or page count comes along.
MAX_PAGES = 4
STEPS_PER_PAGE = 64
default_number_of_steps = STEPS_PER_PAGE * MAX_PAGES
STEP_TICKS_PER_BEAT = 16       # sequencer ticks: what the time scales count in
TIE_OVERLAP = 1.2              # a note tied to the next lasts this many steps, to overlap it
LOCKS_PER_DEVICE = 18          # the length of each device's list in self.locks
DEVICE_SLOTS = 17              # the devices (Surge's slots) a step has locks for

# The gate track's 64 steps are 8 stages (pad columns) of 8 pulses each. Every
# other track holds one value per stage and can be shorter than the gate track
# (Shift + a pad on its page): it then loops on its own, back to its first
# stage after ``length`` stages, so it drifts against the gate track until the
# pattern resets. With more pages, stages count on through them (1-32).
STAGES = 8                     # on a page
STEPS_PER_STAGE = 8
LENGTH_TRACKS = (
    TRACK_NAMES_METRO[0],      # pitch
    TRACK_NAMES_METRO[1],      # octave
    TRACK_NAMES_METRO[2],      # velocity
    TRACK_NAMES_METRO[4],      # mutes/skips
    TRACK_NAMES_METRO[5],      # lock scale
)


def stages_between(from_index, to_index, stages=STAGES):
    """How many stages the playhead moves going forward from step
    ``from_index`` to step ``to_index`` in a clip of ``stages``: skipped stages
    count, and coming back round to the same stage is a whole loop."""
    delta = (to_index // STEPS_PER_STAGE - from_index // STEPS_PER_STAGE) % stages
    if delta == 0 and to_index <= from_index:
        delta = stages
    return delta


def empty_page():
    """An empty clip's lists (TRACK_NAMES_METRO), each a page long."""
    if INIT_STATE_FILENAME not in _init_state_cache:
        init_state()
    init = _init_state_cache.get(INIT_STATE_FILENAME) or {}
    return {name: list(init.get(name) or [False] * STEPS_PER_PAGE) for name in TRACK_NAMES_METRO}


def empty_locks(steps):
    return [[[None] * LOCKS_PER_DEVICE for _ in range(DEVICE_SLOTS)] for _ in range(steps)]

from typing import Any

class SequencerMetro(object):
    tick_callback: Any = None
    send_osc_func: Any = None
    playhead = 0
    pitch: list[Any] = []
    octave: list[Any] = []
    gate: list[Any] = []
    mutes_skips: list[Any] = []
    lock_scale: list[Any] = []
    aux_2: list[Any] = []
    aux_3: list[Any] = []
    aux_4: list[Any] = []
    locks: list[Any] = []
    note: list[int | None] = []
    note_track: Any = None
    midi_out_device: Any = None
    midi_in_name: str | None = None
    index: Any = None
    # The pitch, octave and velocity of the last note played, and the last
    # p-lock scaling used: what a muted track holds them at.
    held_pitch: int | None = None
    held_octave: int | None = None
    held_velocity: int | None = None
    held_lock_scale: float | None = None
    # Each LENGTH_TRACKS track's length in stages (a missing one is STAGES),
    # and how many stages the playhead has moved since the last reset.
    track_lengths: dict[str, int] | None = None
    stages_advanced: int = 0
    # The clip's SCALE page settings, as DEFAULT_TIMING; None on a clip saved
    # before clips had their own (MetroSequencerMode.show_clip_timing fills it in)
    timing: dict[str, Any] | None = None
    # Clips loaded so far, and how many of them the clock thread has seen
    clip_loads: int = 0
    _clip_loads_played: int = 0
    # Every stage skipped: the playhead stays put and the track plays nothing
    # (set each time the next step is looked for)
    nothing_playable: bool = False
    # Live record (modes/live_record.py): the track is being recorded, so its old
    # pattern is silent; and the sequencer tick the new one's first step was at,
    # for the clock thread to play on from where it is by now (None: done)
    live_recording: bool = False
    follow_from: int | None = None

    def __init__(
        self, instrument, tick_callback, playhead, send_osc_func, global_timeline, app
    ):
        # each clip file's text as last written (save_state skips an unchanged one)
        self._saved_text: dict[str, str] = {}

        # stores values per step
        self.locks = empty_locks(default_number_of_steps)

        self.app = app
        # Immutable param snapshot refreshed each frame by the asyncio thread.
        # The MIDI clock thread reads this atomically — see SequencerParams.
        self.params: SequencerParams = SequencerParams()
        # True while waiting for the asyncio thread to call global_timeline.reset().
        # Prevents reset_index() from firing on every tick during the ~33ms gap.
        self._pending_reset: bool = False
        self.main_ticks_to_reset = 0
        self.seq_ticks_to_reset = 0
        self.prev_step_index = 0
        self.step_index = 0
        self.show_locks = False
        self.next_step_index = 1
        self.steps_held = []
        self.scale_count = 1
        self.controls_to_reset = []
        self.name = instrument.name
        # Not used for playback (note_for_step reads pitch, octave and velocity);
        # kept as loaded so clip files keep the shape they always had
        self.note = [None] * STEPS_PER_PAGE
        self.pitch = [False] * default_number_of_steps
        self.octave = [False] * default_number_of_steps
        self.velocity = [False] * default_number_of_steps
        self.gate = [False] * default_number_of_steps
        self.mutes_skips = [False] * default_number_of_steps
        self.lock_scale = [False] * default_number_of_steps
        self.aux_2 = [False] * default_number_of_steps
        self.aux_3 = [False] * default_number_of_steps
        self.track_lengths = {}
        self.stages_advanced = 0
        self.playhead = playhead
        self.send_osc_func = send_osc_func
        self.timeline = global_timeline
        self.midi_in_name = instrument.midi_in_name
        self.midi_out_device = instrument.midi_out_device

        # self.load_state()

        self.timeline.every_step_tick(self.seq_playhead_update)

    @property
    def pages(self):
        """How many pages the clip plays."""
        return (self.timing or DEFAULT_TIMING).get("pages", 1)

    def get_track_by_name(self, name):
        """The list of track ``name`` (one of TRACK_NAMES_METRO), or None."""
        attribute = TRACK_ATTRIBUTES.get(name) if isinstance(name, str) else None
        return getattr(self, attribute) if attribute is not None else None

    def get_state_filename(self, clip=0):
        return clip_filename(self.name, clip)
        
        
    def load_state(self, clip=0):
        seq_filename = self.get_state_filename(clip=clip)
        try:
            if os.path.exists(seq_filename):
                with open(seq_filename) as f:
                    dump = json.load(f)
                timing = dump.get("timing")
            else:
                dump = init_state()
                if dump is None:
                    return
                timing = dict(DEFAULT_TIMING)
            more_pages = dump.get("more_pages") or []
            locks = dump["locks"] + empty_locks(default_number_of_steps - STEPS_PER_PAGE)
            tracks = {name: list(dump[name]) for name in TRACK_ATTRIBUTES}
            for page in range(1, MAX_PAGES):
                saved = more_pages[page - 1] if page <= len(more_pages) else empty_page()
                for name, values in tracks.items():
                    values += saved[name]
                for step, slot, parameter_idx, value in saved.get("locks", ()):
                    locks[page * STEPS_PER_PAGE + step][slot][parameter_idx] = value
            self.locks = locks
            self.note = dump["note"]
            for name, attribute in TRACK_ATTRIBUTES.items():
                setattr(self, attribute, tracks[name])
            # Every stage has at least its bottom pad, and step 1 always plays
            # (reset_index). Clips made from the old init state have a blank
            # first stage: it sounded, but its pads were dark and did nothing.
            if self.gate[0] is Gate.NONE:
                self.gate[0] = Gate.ON
            self.timing = timing if isinstance(timing, dict) else None
            self.app.metro_sequencer_mode.show_clip_timing(self.name)
            self.track_lengths = {
                name: min(max(int(length), 1), STAGES * MAX_PAGES)
                for name, length in (dump.get("track_lengths") or {}).items()
                if name in LENGTH_TRACKS and isinstance(length, (int, float))
            }
            self.clip_loads += 1

            self.app.metro_sequencer_mode.update_pads_to_seq_state(self.name)
        except Exception as e:
            logger.exception('Exception in seq load_state')

    def get_state(self):
        state = {
            "locks": self.locks[:STEPS_PER_PAGE],
            "note": self.note,
            **{name: getattr(self, attribute)[:STEPS_PER_PAGE] for name, attribute in TRACK_ATTRIBUTES.items()},
        }
        # Only shortened tracks, so a clip on full lengths (and the empty
        # init state) is saved as it was before tracks had lengths
        lengths = {name: self.track_lengths[name] for name in LENGTH_TRACKS if name in (self.track_lengths or {})}
        if lengths:
            state["track_lengths"] = lengths
        # The first page as clips always had it, and the rest only when there's
        # something on them (also on those past ``pages``: they can come back)
        more_pages = [self.get_page_state(page) for page in range(1, MAX_PAGES)]
        empty = {"locks": [], **empty_page()}
        while more_pages and more_pages[-1] == empty:
            more_pages.pop()
        if more_pages:
            state["more_pages"] = more_pages
        return state

    def get_page_state(self, page):
        """Page ``page`` (from 0) as clip files have the pages after the first:
        its locks as (step, slot, parameter, value), few as they are."""
        start, end = page * STEPS_PER_PAGE, (page + 1) * STEPS_PER_PAGE
        empty = empty_page()
        return {
            "locks": [
                [step, slot, parameter_idx, value]
                for step, step_locks in enumerate(self.locks[start:end])
                for slot, device_locks in enumerate(step_locks)
                if device_locks.count(None) < len(device_locks)         # (most have none: quicker)
                for parameter_idx, value in enumerate(device_locks) if value is not None
            ],
            **{
                name: getattr(self, attribute)[start:end] or empty[name]
                for name, attribute in TRACK_ATTRIBUTES.items()
            },
        }

    def is_empty(self):
        """Whether the clip is as an empty one starts: no steps, no timing of its own."""
        return self.timing in (None, DEFAULT_TIMING) and self.get_state() == init_state()

    def get_track_length(self, name):
        """How many stages track ``name`` plays before looping. The gate track,
        and any track not shortened, is all of the clip's: 8 a page."""
        stages = STAGES * self.pages
        return min((self.track_lengths or {}).get(name, stages), stages)

    def set_track_length(self, name, length):
        """Set how many stages track ``name`` plays before looping; ignored for
        the gate track and anything that isn't a track with a length."""
        if name not in LENGTH_TRACKS:
            return
        try:
            length = min(max(int(length), 1), STAGES * self.pages)
        except (TypeError, ValueError):
            return
        lengths = dict(self.track_lengths or {})
        if length == STAGES * self.pages:
            lengths.pop(name, None)
        else:
            lengths[name] = length
        # One assignment: the clock thread reads this dict
        self.track_lengths = lengths

    def shift_page(self, track_name, page, direction):
        """Move track ``track_name``'s page ``page`` (from 0) one stage right
        (``direction`` 1) or left (-1); what goes off one end comes back at the
        other. The gate track takes the p-locks along: they play on its stages.
        A shortened track goes round in the stages it plays."""
        start = page * STEPS_PER_PAGE

        def shift(values, stages):
            end = start + stages * STEPS_PER_STAGE
            part = values[start:end]
            turn = -direction * STEPS_PER_STAGE
            # One assignment: the clock thread reads these lists
            values[start:end] = part[turn:] + part[:turn]

        played = STAGES
        if track_name in LENGTH_TRACKS:
            played = min(self.get_track_length(track_name) - page * STAGES, STAGES)
        if played > 0:
            shift(self.get_track_by_name(track_name), played)
        if track_name == TRACK_NAMES_METRO[3]:
            shift(self.locks, STAGES)
            if self.gate[0] is Gate.NONE:
                self.gate[0] = Gate.ON        # (as load_state: step 1 always plays)

    def track_stage(self, name, index=None):
        """The stage (pad column) track ``name`` plays at step ``index`` (the
        current step when None). A full-length track follows the gate track's
        stage; a shorter one counts stages on its own and loops early."""
        index = self.step_index if index is None else index
        length, stages = self.get_track_length(name), STAGES * self.pages
        if length >= stages:
            return index // STEPS_PER_STAGE
        ahead = 0 if index == self.step_index else stages_between(self.step_index, index, stages)
        return (self.stages_advanced + ahead) % length

    def track_index(self, name, index=None):
        """Where in track ``name``'s 64-long list the value for step
        ``index`` (the current step when None) is."""
        index = self.step_index if index is None else index
        if self.get_track_length(name) >= STAGES * self.pages:
            return index
        return self.track_stage(name, index) * STEPS_PER_STAGE + index % STEPS_PER_STAGE

    def save_state(self, clip=0):
        """Write the sequence to its clip's file. A clip with no file that is
        still empty (the init state) gets none, so browsing or deleting clips
        doesn't leave empty clip files behind."""
        seq_filename = self.get_state_filename(clip=clip)
        try:
            if not os.path.exists(seq_filename) and self.is_empty():
                return
            sequencer_state = self.get_state()
            # Always, on the defaults too: a file without it is from before clips had a timing
            if self.timing is not None:
                sequencer_state["timing"] = self.timing
            # json.dumps: the C encoder (json.dump to a file is the pure-Python one,
            # ~10x slower for a sequence's nested lists)
            text = json.dumps(sequencer_state)
            if not hasattr(self, "_saved_text"):
                self._saved_text = {}
            if self._saved_text.get(seq_filename) == text and os.path.exists(seq_filename):
                return  # unchanged since it was last written
            write_text_atomic(seq_filename, text)
            self._saved_text[seq_filename] = text
        except Exception as e:
            logger.exception('Exception in seq save_state')

    def read_clip(self, clip):
        """The clip's saved file, as its JSON text; None for an empty clip."""
        try:
            with open(self.get_state_filename(clip=clip)) as f:
                return f.read()
        except FileNotFoundError:
            return None

    def write_clip(self, clip, text):
        """Make ``text`` (read_clip's, of any track) the clip's file; None
        empties the clip. Doesn't touch the sequence playing: load_state does."""
        seq_filename = self.get_state_filename(clip=clip)
        # save_state compares with what it last wrote, which this replaces
        self._saved_text = getattr(self, "_saved_text", None) or {}
        self._saved_text.pop(seq_filename, None)
        if text is not None:
            write_text_atomic(seq_filename, text)
        elif os.path.exists(seq_filename):
            os.remove(seq_filename)

    def delete_state(self, clip):
        """Delete the clip's file and empty the sequence playing it, so the
        deleted pattern isn't saved back when you switch clips."""
        seq_filename = self.get_state_filename(clip=clip)
        if os.path.exists(seq_filename):
            os.remove(seq_filename)
        self.load_state(clip=clip)
        
    def advance_and_evaluate_main_tick(self):
        # Counts down ticks down to zero from length of main reset

        # Main Steps on INF: the main pattern never resets the track
        if self.params.main_pattern_len == INF_STEPS:
            return

        if self.main_ticks_to_reset <= 0:
            self.main_ticks_to_reset = self.params.main_pattern_len * self.params.main_seq_time_scale
            # Sets this to zero so it resets in the fuction below. A clip with Main
            # Reset off plays on; the countdown still runs, in step with the other tracks'
            if self.params.main_reset:
                self.seq_ticks_to_reset = 0
            
        self.main_ticks_to_reset -= 1
        
    def advance_and_evaluate_sequencer_tick(self):
        pattern_was_reset = False
        
        # This first branch for when we reset, so we don't skip over the first step
        # Seq Steps on INF: the track keeps stepping and never goes back to
        # its first step (only a main-pattern reset or stop/start does that)
        infinite = self.params.pattern_len == INF_STEPS
        if self.follow_from is not None:
            origin, self.follow_from = self.follow_from, None
            self.seek(self.timeline.step_tick - origin)
        if self.params.clip_loads != self._clip_loads_played:
            # Another clip: what's left of a longer one's loop isn't this one's to play out
            self._clip_loads_played = self.params.clip_loads
            loop = self.params.seq_time_scale * self.params.pattern_len
            if not infinite and self.seq_ticks_to_reset > loop:
                self.seq_ticks_to_reset %= loop
        if self.seq_ticks_to_reset == 0:
            pattern_len = 1 if infinite else self.params.pattern_len
            self.seq_ticks_to_reset = self.params.seq_time_scale * pattern_len
            self.reset_index()
            self.evaluate_and_play_notes()

        elif self.seq_ticks_to_reset % self.params.seq_time_scale <= 0:
            self.increment_index()
            self.increment_next_step_index(index=self.step_index)
            self.evaluate_and_play_notes()

        self.seq_ticks_to_reset -= 1
        if infinite and self.seq_ticks_to_reset == 0:
            # Count down one more step instead of reaching the reset
            self.seq_ticks_to_reset = self.params.seq_time_scale
                

    def seek(self, ticks):
        """Be where the pattern is ``ticks`` after its first step began: just
        before the step, if one starts on this tick. For a recorded pattern: on
        INF, with no stage skipped and every layer full length."""
        steps = [i for i in range(STEPS_PER_PAGE * self.pages) if self.gate[i] != Gate.NONE]
        scale = self.params.seq_time_scale
        self.step_index = steps[(ticks - 1) // scale % len(steps)]
        self.stages_advanced = self.step_index // STEPS_PER_STAGE
        self.increment_next_step_index()
        self.seq_ticks_to_reset = scale - ticks % scale

    def seq_playhead_update(self):
        # Take a single atomic reference to the param snapshot for this tick.
        # All UI-owned values are read from here, not from app/mode objects.
        params = self.params
        if not params.sequencer_is_playing:
            return
        
        self.playhead = self.get_current_playhead_value()

        self.advance_and_evaluate_main_tick()
                
        self.advance_and_evaluate_sequencer_tick()

    def get_current_playhead_value(self):
        return int(self.timeline.current_time * 4 + 0.01)

    def reset_index(self):
        self.stages_advanced = 0
        self.step_index = 0
        self.next_step_index = 0
        self.increment_next_step_index(index=self.step_index)
        

    def step_is_playable(self, index):
        """Whether the playhead can land on step ``index``: it has a gate pad
        (on, off or tied) and isn't skipped."""
        return self.gate[index] != Gate.NONE and not self.step_is_skipped(index)

    def find_playable_step(self, index, direction=1):
        """The first playable step after ``index`` going forward (direction 1)
        or back (-1), wrapping round to ``index`` itself last; None when no step
        is playable (every stage skipped). A bounded loop: the recursion this
        replaced never ended when every stage was skipped, and raised
        RecursionError on the clock thread on every tick."""
        steps = STEPS_PER_PAGE * self.pages
        for offset in range(1, steps + 1):
            candidate = (index + direction * offset) % steps
            if self.step_is_playable(candidate):
                return candidate
        return None

    def increment_index(self, index = None):
        current_index = self.step_index if index is None else index
        next_step_index = self.find_playable_step(current_index)
        if next_step_index is None:
            return  # every stage is skipped: stay put (the track is silent)
        self.stages_advanced += stages_between(self.step_index, next_step_index, STAGES * self.pages)
        self.step_index = next_step_index
        # Signal the asyncio thread to update pads — calling update_pads()
        # directly here runs push2_python USB code from the MIDI clock thread,
        # which races with the asyncio event loop doing the same.
        self.app.pads_need_update = True

    def increment_next_step_index(self, index = None):
        current_index = self.step_index if index is None else index
        next_step_index = self.find_playable_step(current_index)
        self.nothing_playable = next_step_index is None
        self.next_step_index = self.step_index if next_step_index is None else next_step_index

    def increment_previous_step_index(self, index = None):
        current_index = self.step_index if index is None else index
        prev_step_index = self.find_playable_step(current_index, direction=-1)
        if prev_step_index is not None:
            self.prev_step_index = prev_step_index

    def evaluate_and_play_notes(self):
        # Every stage skipped: the track plays nothing (not even its first
        # step, which a reset otherwise always plays)
        if self.nothing_playable or self.live_recording:
            return
        try:
            # Read all UI-owned values from the immutable snapshot — not from
            # app/mode objects directly, which are owned by the asyncio thread.
            params = self.params
            gate_track_active = params.gate_track_active

            instrument = self.app.instruments[self.name]

            if self.gate[self.step_index] != Gate.OFF and gate_track_active:
                gate = 1
                pitch, octave, velocity = self.note_for_step(params)
                pitch_and_octave = pitch + octave * 12
                gate = None

                gate_len = params.gate_len
                
                prob = self.probability_for_step(params)

                next_step_index = self.next_step_index
                
                if self.gate[next_step_index] == Gate.TIE:
                    # Past the next step's start, however long steps are: a fixed
                    # 0.3 beats ended before it at the slower time scales
                    gate = TIE_OVERLAP * params.seq_time_scale / STEP_TICKS_PER_BEAT
                else:
                    gate = 0.25 * gate_len
            
                
                if prob >= random.randint(1, 6):
                    # We need to reset values that were changed by param locks
                    for control, unlocked in self.controls_to_reset:
                        # print(control.name, control.label)
                        if control.name == "Switch":
                            control.reset_group()
                        else:
                            # Back to the knob's value now. play_lock() keeps the
                            # lock's echo off control.value, so it is the knob's
                            # live position; the value remembered when the lock
                            # played is stale if the knob was turned since, and
                            # resetting to it snapped a swept knob back. Through
                            # play_lock() so Surge's late echo of the reset can't
                            # pull the knob back either.
                            self.play_lock(control, float(control.value), instrument)
                    self.held_pitch, self.held_octave, self.held_velocity = pitch, octave, velocity
                    # the track's active engine's port (Surge's, or its mono2k port), looked up
                    # each step so an engine switch takes effect on the next note
                    device = instrument.midi_out_device
                    if not self.hold_tied_note(instrument, pitch_and_octave, gate, device):
                        self.timeline.play_note(pitch_and_octave, velocity, gate, device=device)
                    self.controls_to_reset.clear()
            
            
            # This sends the param locks, out of the prev if statement
            # so it triggers even if the gate is off
            lock_scale_value = self.lock_scale_for_step(params)
            # Most steps have no locks: skip walking every device's controls
            # (on the clock thread, delaying every track's next note)
            if not self.step_has_locks(self.step_index):
                return
            for slot_idx, slot in enumerate(instrument.slots):
                if slot != None:
                    # The device the slot shows: the one whose init message
                    # matches the slot's
                    for device in instrument.devices[slot_idx]:
                        if any(
                            command["address"] == slot["address"] and command["value"] == slot["value"]
                            for command in device.init
                        ):
                            self._play_device_locks(device, slot_idx, lock_scale_value, instrument)
                # A slot with only one device has no device address/value
                # in its init: it is always shown
                elif slot_idx in getattr(instrument.engine, "always_shown_slots", (2, 3, 4)):
                    for device in instrument.devices[slot_idx]:
                        self._play_device_locks(device, slot_idx, lock_scale_value, instrument)

        except Exception as e:
            logger.exception('Error in evaluate_and_play_notes')


    def hold_tied_note(self, instrument, note, gate, device):
        """On a step tied to the one before, at the same pitch: hold that note
        on instead of playing it again. Surge would start the note over, and
        then end it at the first one's note-off, just into the step. Another
        pitch still overlaps the note before it, for Surge's legato modes.
        mono2k is sent both notes: it plays them as a tie (or a slide) itself.
        Whether the note was held."""
        if self.gate[self.step_index] != Gate.TIE or not instrument.plays_surge:
            return False
        return self.timeline.extend_note(note, gate, device)

    def _play_device_locks(self, device, slot_idx, lock_scale_value, instrument):
        """Send ``device``'s p-locks on the current step (it's in slot
        ``slot_idx``), each scaled by the lock-scale track from the knob's own
        value towards the lock. Across all of the device's pages, so groups
        that aren't showing keep their locks."""
        step_locks = self.locks[self.step_index][slot_idx]
        for control_idx, control in lockable_controls(device):
            lock_value = step_locks[control_idx]
            if lock_value is None or not hasattr(control, "value"):
                continue
            unlocked = self.remember_unlocked(control)   # (before the lock and its echo)
            value_after_scale = (lock_value - unlocked) * lock_scale_value + unlocked
            if control.address is not None:
                self.play_lock(control, value_after_scale, instrument)
            elif control.name == "Switch":
                control.update_value_lock(value_after_scale)

    def step_has_locks(self, index):
        """Whether any device has a p-lock on step ``index``."""
        return any(
            value is not None
            for device_locks in self.locks[index]
            for value in device_locks
        )

    def note_for_step(self, params):
        """The (pitch, octave, velocity) the current step plays. A muted pitch,
        octave or velocity track holds that part at the last note played; the
        other parts still follow their tracks. Nothing played yet: the step's
        own value."""
        pitch = self.pitch[self.track_index(TRACK_NAMES_METRO[0])]
        pitch = pitch if pitch is not None else 0
        octave = self.octave[self.track_index(TRACK_NAMES_METRO[1])]
        octave = octave if octave is not None else 0
        velocity = self.velocity[self.track_index(TRACK_NAMES_METRO[2])]
        velocity = (velocity + 1) * 16 - 1 if velocity is not None else 1
        if not params.pitch_track_active and self.held_pitch is not None:
            pitch = self.held_pitch
        if not params.octave_track_active and self.held_octave is not None:
            octave = self.held_octave
        if not params.velocity_track_active and self.held_velocity is not None:
            velocity = self.held_velocity
        return pitch, octave, velocity

    def probability_for_step(self, params):
        """The current step's chance to play, out of 6 (it plays when this is
        at least a roll of 1-6). Rows 1-7 of the step's mutes/skips column
        pick it; a muted mutes/skips track always plays."""
        if not params.mutes_skips_track_active:
            return 6
        mutes_idx = self.track_stage(TRACK_NAMES_METRO[4]) * STEPS_PER_STAGE + 1
        prob = 1
        for x in range(7):
            if self.mutes_skips[mutes_idx + x] == True:
                prob = x
        return prob

    def step_is_skipped(self, index):
        """Whether the step at ``index`` is skipped: row 0 of its mutes/skips
        column. Nothing is skipped while the mutes/skips track is muted."""
        if not self.params.mutes_skips_track_active:
            return False
        return self.mutes_skips[self.track_stage(TRACK_NAMES_METRO[4], index) * STEPS_PER_STAGE] == True

    def lock_scale_for_step(self, params):
        """How much of each p-lock the current step applies, 0-1. A muted
        lock-scale track keeps the last scaling used. Nothing used yet: the
        step's own value."""
        if not params.lock_scale_track_active and self.held_lock_scale is not None:
            return self.held_lock_scale
        scale = self.lock_scale[self.track_index(TRACK_NAMES_METRO[5])]
        self.held_lock_scale = 0 if scale == 0 else scale / 7
        return self.held_lock_scale

    def set_state(self, track_name, index, value):
        """Set step ``index`` of track ``track_name`` (one of TRACK_NAMES_METRO)
        to ``value``. An unknown name raises: it used to take a one-item list
        and quietly do nothing when given the name itself."""
        track = self.get_track_by_name(track_name)
        if track is None:
            raise ValueError(f"no sequencer track {track_name!r}")
        track[index] = value

    def set_lock_state(self, index, parameter_idx, value):
        device = self.app.osc_mode.get_current_instrument_device()
        device_idx = device.slot
            
        # print(f"Set_lock_state: index {index}, device_idx {device_idx}, param_idx {parameter_idx}, value {value}")
        selected_track = self.app.metro_sequencer_mode.selected_track
        for x in range(8):
            self.locks[index * 8 + x][device_idx][parameter_idx] = value



    def get_lock_state(self, index, parameter_idx):
        # print(f"Get_lock_state: index {index}, param_idx {parameter_idx}")
        device = self.app.osc_mode.get_current_instrument_device()
        device_idx = device.slot
            
        selected_track = self.app.metro_sequencer_mode.selected_track
        return self.locks[index * 8][device_idx][parameter_idx]

    def play_lock(self, control, value, instrument):
        """Send a p-lock without moving the control's display: it keeps the
        knob's position, and the lock shows only while its pad is held. The
        synth's echo of the lock is ignored, whether it comes back at once
        (mono2k's MIDI-CC client) or later (Surge over OSC)."""
        # This runs on the clock thread while the encoders turn controls on
        # another: put the knob back only if it wasn't turned during the send
        # (writing back unconditionally undid a turn made meanwhile)
        turns = getattr(control, "turns", 0)
        knob = control.value
        address, sent = lock_message(control, value)
        echoes = getattr(control, "lock_echoes", None) or getattr(control, "recent_sends", None)
        if echoes is not None:
            echoes.add(sent)
        self.app.send_osc(address, sent, instrument.name)
        if getattr(control, "turns", 0) == turns:
            control.value = knob

    def remember_unlocked(self, control):
        """A lock is about to be sent to ``control``: note that it needs a reset
        after its step, and return the knob's value now (play_lock() keeps
        lock echoes off control.value): the base a scaled lock is measured
        from, and what saving a sound keeps instead of the lock."""
        self.controls_to_reset = [(c, v) for c, v in self.controls_to_reset if c is not control]
        self.controls_to_reset.append((control, control.value))
        return control.value

    def clear_all_locks(self):
        """Every step's p-locks: they are stored by page position, so they
        mean other parameters once the track plays another engine."""
        for step_locks in self.locks:
            for device_locks in step_locks:
                for parameter_idx in range(len(device_locks)):
                    device_locks[parameter_idx] = None

    def clear_all_locks_for_step(self, index):
        """Every p-lock on stage ``index`` (its 8 steps), on every device and
        every lockable parameter (all LOCKS_PER_DEVICE of them: clearing only
        the first 16 left the last two locked)."""
        for step in range(index * STEPS_PER_STAGE, (index + 1) * STEPS_PER_STAGE):
            for device_locks in self.locks[step]:
                device_locks[:] = [None] * len(device_locks)
            

    