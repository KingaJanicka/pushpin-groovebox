from __future__ import annotations

import asyncio
import copy
import isobar as iso
import random
import json
import os
import traceback
from pythonosc.udp_client import SimpleUDPClient
from definitions import TRACK_NAMES_METRO
from sequencer.sequencer_params import INF_STEPS, SequencerParams
from utilities.atomic_json import write_text_atomic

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


def clip_filename(instrument_short_name, clip):
    """The file a track's clip is saved in."""
    return f"seq_metro_{instrument_short_name}_{clip}.json"


default_number_of_steps = 64
LOCKS_PER_DEVICE = 18          # the length of each device's list in self.locks

# The gate track's 64 steps are 8 stages (pad columns) of 8 pulses each. Every
# other track holds one value per stage and can be shorter than the gate track
# (Shift + a pad on its page): it then loops on its own, back to its first
# stage after ``length`` stages, so it drifts against the gate track until the
# pattern resets.
STAGES = 8
STEPS_PER_STAGE = 8
LENGTH_TRACKS = (
    TRACK_NAMES_METRO[0],      # pitch
    TRACK_NAMES_METRO[1],      # octave
    TRACK_NAMES_METRO[2],      # velocity
    TRACK_NAMES_METRO[4],      # mutes/skips
    TRACK_NAMES_METRO[5],      # lock scale
)


def stages_between(from_index, to_index):
    """How many stages the playhead moves going forward from step
    ``from_index`` to step ``to_index``: skipped stages count, and coming back
    round to the same stage is a whole loop (8)."""
    delta = (to_index // STEPS_PER_STAGE - from_index // STEPS_PER_STAGE) % STAGES
    if delta == 0 and to_index <= from_index:
        delta = STAGES
    return delta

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
    midi_in_device: Any = None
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
    # Every stage skipped: the playhead stays put and the track plays nothing
    # (set each time the next step is looked for)
    nothing_playable: bool = False

    def __init__(
        self, instrument, tick_callback, playhead, send_osc_func, global_timeline, app
    ):
        self.locks = []
        # each clip file's text as last written (save_state skips an unchanged one)
        self._saved_text: dict[str, str] = {}

        # stores values per step
        for step_idx in range(default_number_of_steps):
            self.locks.append([])
            for device_idx in range(17):
                self.locks[step_idx].append(
                    [None] * LOCKS_PER_DEVICE
                )
        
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
        self.note = [None] * default_number_of_steps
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
        for item in iso.io.midi.get_midi_input_names():
            if item.startswith(self.name) == True:
                self.midi_in_name = item

        self.midi_in_device = instrument.midi_out_device
        self.midi_in_name = instrument.midi_in_name
        self.midi_out_device = instrument.midi_out_device

        # self.load_state()

        self.timeline.every_step_tick(self.seq_playhead_update)

    def get_track_by_name(self, name):
        if name == TRACK_NAMES_METRO[0]:
            return self.pitch
        elif name == TRACK_NAMES_METRO[1]:
            return self.octave
        elif name == TRACK_NAMES_METRO[2]:
            return self.velocity
        elif name == TRACK_NAMES_METRO[3]:
            return self.gate
        elif name == TRACK_NAMES_METRO[4]:
            return self.mutes_skips
        elif name == TRACK_NAMES_METRO[5]:
            return self.lock_scale
        elif name == TRACK_NAMES_METRO[6]:
            return self.aux_2
        elif name == TRACK_NAMES_METRO[7]:
            return self.aux_3
        
    def get_state_filename(self, clip=0):
        return clip_filename(self.name, clip)
        
        
    def load_state(self, clip=0):
        seq_filename = self.get_state_filename(clip=clip)
        try:
            if os.path.exists(seq_filename):
                with open(seq_filename) as f:
                    dump = json.load(f)
            else:
                dump = init_state()
                if dump is None:
                    return
            self.locks = dump["locks"]
            self.note = dump["note"]
            self.pitch = dump[TRACK_NAMES_METRO[0]]
            self.octave = dump[TRACK_NAMES_METRO[1]]
            self.velocity = dump[TRACK_NAMES_METRO[2]]
            self.gate = dump[TRACK_NAMES_METRO[3]]
            # Every stage has at least its bottom pad, and step 1 always plays
            # (reset_index). Clips made from the old init state have a blank
            # first stage: it sounded, but its pads were dark and did nothing.
            if self.gate[0] is False:
                self.gate[0] = True
            self.mutes_skips = dump[TRACK_NAMES_METRO[4]]
            self.lock_scale = dump[TRACK_NAMES_METRO[5]]
            self.aux_2 = dump[TRACK_NAMES_METRO[6]]
            self.aux_3 = dump[TRACK_NAMES_METRO[7]]
            self.track_lengths = {}
            for name, length in (dump.get("track_lengths") or {}).items():
                self.set_track_length(name, length)

            self.app.metro_sequencer_mode.update_pads_to_seq_state()
        except Exception as e:
            print("Exception in seq load_state")
            traceback.print_exc()

    def get_state(self):
        state = {
            "locks": self.locks,
            "note": self.note,
            TRACK_NAMES_METRO[0]: self.pitch,
            TRACK_NAMES_METRO[1]: self.octave,
            TRACK_NAMES_METRO[2]: self.velocity,
            TRACK_NAMES_METRO[3]: self.gate,
            TRACK_NAMES_METRO[4]: self.mutes_skips,
            TRACK_NAMES_METRO[5]: self.lock_scale,
            TRACK_NAMES_METRO[6]: self.aux_2,
            TRACK_NAMES_METRO[7]: self.aux_3,
        }
        # Only shortened tracks, so a clip on full lengths (and the empty
        # init state) is saved as it was before tracks had lengths
        lengths = {
            name: self.get_track_length(name)
            for name in LENGTH_TRACKS
            if self.get_track_length(name) != STAGES
        }
        if lengths:
            state["track_lengths"] = lengths
        return state

    def get_track_length(self, name):
        """How many stages track ``name`` plays before looping (1-8). The gate
        track, and any track not shortened, is the full 8."""
        return (self.track_lengths or {}).get(name, STAGES)

    def set_track_length(self, name, length):
        """Set how many stages track ``name`` plays before looping; ignored for
        the gate track and anything that isn't a track with a length."""
        if name not in LENGTH_TRACKS:
            return
        try:
            length = min(max(int(length), 1), STAGES)
        except (TypeError, ValueError):
            return
        lengths = dict(self.track_lengths or {})
        if length == STAGES:
            lengths.pop(name, None)
        else:
            lengths[name] = length
        # One assignment: the clock thread reads this dict
        self.track_lengths = lengths

    def track_stage(self, name, index=None):
        """The stage (pad column) track ``name`` plays at step ``index`` (the
        current step when None). A full-length track follows the gate track's
        stage; a shorter one counts stages on its own and loops early."""
        index = self.step_index if index is None else index
        length = self.get_track_length(name)
        if length >= STAGES:
            return index // STEPS_PER_STAGE
        ahead = 0 if index == self.step_index else stages_between(self.step_index, index)
        return (self.stages_advanced + ahead) % length

    def track_index(self, name, index=None):
        """Where in track ``name``'s 64-long list the value for step
        ``index`` (the current step when None) is."""
        index = self.step_index if index is None else index
        if self.get_track_length(name) >= STAGES:
            return index
        return self.track_stage(name, index) * STEPS_PER_STAGE + index % STEPS_PER_STAGE

    def save_state(self, clip=0):
        """Write the sequence to its clip's file. A clip with no file that is
        still empty (the init state) gets none, so browsing or deleting clips
        doesn't leave empty clip files behind."""
        seq_filename = self.get_state_filename(clip=clip)
        try:
            sequencer_state = self.get_state()
            if not os.path.exists(seq_filename) and sequencer_state == init_state():
                return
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
            print("Exception in seq save_state")
            traceback.print_exc()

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
            # Sets this to zero so it resets in the fuction below
            self.seq_ticks_to_reset = 0
            
        self.main_ticks_to_reset -= 1
        
    def advance_and_evaluate_sequencer_tick(self):
        pattern_was_reset = False
        
        # This first branch for when we reset, so we don't skip over the first step
        # Seq Steps on INF: the track keeps stepping and never goes back to
        # its first step (only a main-pattern reset or stop/start does that)
        infinite = self.params.pattern_len == INF_STEPS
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
        return self.gate[index] != False and not self.step_is_skipped(index)

    def find_playable_step(self, index, direction=1):
        """The first playable step after ``index`` going forward (direction 1)
        or back (-1), wrapping round to ``index`` itself last; None when no step
        is playable (every stage skipped). A bounded loop: the recursion this
        replaced never ended when every stage was skipped, and raised
        RecursionError on the clock thread on every tick."""
        for offset in range(1, default_number_of_steps + 1):
            candidate = (index + direction * offset) % default_number_of_steps
            if self.step_is_playable(candidate):
                return candidate
        return None

    def increment_index(self, index = None):
        current_index = self.step_index if index is None else index
        next_step_index = self.find_playable_step(current_index)
        if next_step_index is None:
            return  # every stage is skipped: stay put (the track is silent)
        self.stages_advanced += stages_between(self.step_index, next_step_index)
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
        if self.nothing_playable:
            return
        try:
            # Read all UI-owned values from the immutable snapshot — not from
            # app/mode objects directly, which are owned by the asyncio thread.
            params = self.params
            gate_track_active = params.gate_track_active

            instrument = self.app.instruments[self.name]

            if self.gate[self.step_index] != "Off" and gate_track_active:
                gate = 1
                pitch, octave, velocity = self.note_for_step(params)
                pitch_and_octave = pitch + octave * 12
                gate = None

                gate_len = params.gate_len
                
                prob = self.probability_for_step(params)

                next_step_index = self.next_step_index
                
                if self.gate[next_step_index] == "Tie":
                    gate = 0.3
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
                    self.timeline.play_note(
                        pitch_and_octave, velocity, gate,
                        # the track's active engine's port (Surge's, or its mono2k port), looked up
                        # each step so an engine switch takes effect on the next note
                        device=instrument.midi_out_device
                    )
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
                    for device_idx, device in enumerate(instrument.devices[slot_idx]):
                        for command in enumerate(device.init):
                            
                            if command[1]["address"] == slot["address"] and command[1]["value"] == slot["value"]:
                                # we have the right device
                                # Now we just need to enum the controls and send the values 
                                # This needs to go through VISIBLE controls, so that groups don't get shafted
                                for control_idx, control in lockable_controls(device):
                                    lock_address = control.address
                                    lock_value = None
                                    if self.locks[self.step_index][slot_idx][control_idx] != None:
                                        lock_value = self.locks[self.step_index][slot_idx][control_idx] 
                                        if hasattr(control, "value"):
                                            unlocked = self.remember_unlocked(control)   # (before the lock and its echo)
                                            lock_offset = lock_value - unlocked
                                            value_after_scale = lock_offset * lock_scale_value + unlocked
                                            
                                            if lock_value != None and lock_address != None:
                                                self.play_lock(control, value_after_scale, instrument)
                                            elif lock_value != None and control.name == "Switch":
                                                    control.update_value_lock(value_after_scale)
                                            
                                                
                                    else:
                                        lock_value = 0
                # This elif branch is for slots that have only one device and therefore
                # don't have the device address/val in the init
                elif slot_idx in getattr(instrument.engine, "always_shown_slots", (2, 3, 4)):
                    for device_idx, device in enumerate(instrument.devices[slot_idx]):
                        # we have the right device
                        # Now we just need to enum the controls and send the values 
                        # Visible controls so we don't ommit groups
                        for control_idx, control in lockable_controls(device):
                            lock_address = control.address
                            lock_value = None
                            if self.locks[self.step_index][slot_idx][control_idx] != None:
                                lock_value = self.locks[self.step_index][slot_idx][control_idx] 
                                if hasattr(control, "value"):
                                    unlocked = self.remember_unlocked(control)   # (before the lock and its echo)
                                    lock_offset = lock_value - unlocked
                                    value_after_scale = lock_offset * lock_scale_value + unlocked
                                    
                                    if lock_value != None and lock_address != None:
                                        self.play_lock(control, value_after_scale, instrument)
                                    elif lock_value != None and control.name == "Switch":
                                            control.update_value_lock(value_after_scale)
                                    
                            else:
                                lock_value = 0


        except Exception as e:
            print("Error in evaluate_and_play_notes")
            traceback.print_exc()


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

    def update_notes(self):
        for idx, note in enumerate(self.note):
            if self.pitch[idx] == True:
                self.note[idx] = 64

            if self.pitch[idx] == False:
                self.note[idx] = None

    def get_track(self, lane):
        if lane == TRACK_NAMES_METRO[0]:
            return self.pitch
        elif lane == TRACK_NAMES_METRO[1]:
            return self.octave
        elif lane == TRACK_NAMES_METRO[2]:
            return self.velocity
        elif lane == TRACK_NAMES_METRO[3]:
            return self.gate
        elif lane == TRACK_NAMES_METRO[4]:
            return self.mutes_skips
        elif lane == TRACK_NAMES_METRO[5]:
            return self.lock_scale
        elif lane == TRACK_NAMES_METRO[6]:
            return self.aux_2
        elif lane == TRACK_NAMES_METRO[7]:
            return self.aux_3

    def get_current_instrument_short_name_helper(self):
        return self.app.instrument_selection_mode.get_current_instrument_short_name()

    def set_states(self, lane, values):
        for index, value in enumerate(values):
            self.set_state(lane, index, value)

    def set_state(self, lane, index, value):
        # print(f"lane: {lane} index: {index} value: {value}")s
        
        # print(device.label, device.slot)
        self.update_notes()
        lane = lane[0]
        if lane == TRACK_NAMES_METRO[0]:
            self.pitch[index] = value
        elif lane == TRACK_NAMES_METRO[1]:
            self.octave[index] = value
        elif lane == TRACK_NAMES_METRO[2]:
            self.velocity[index] = value
        elif lane == TRACK_NAMES_METRO[3]:
            self.gate[index] = value
        elif lane == TRACK_NAMES_METRO[4]:
            self.mutes_skips[index] = value
        elif lane == TRACK_NAMES_METRO[5]:
            self.lock_scale[index] = value
        elif lane == TRACK_NAMES_METRO[6]:
            self.aux_2[index] = value
        elif lane == TRACK_NAMES_METRO[7]:
            self.aux_3[index] = value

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
            

    