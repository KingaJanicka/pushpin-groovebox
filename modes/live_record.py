"""RECORD and UNDO: record what's played on the keyboard into the clip (#247).

RECORD opens the keyboard. With the sequencer stopped it waits: the first note
starts it, and is step 1. With it playing, the recording counts from the press, on
the beat. The track's old pattern is silent meanwhile. RECORD again turns what was played into the clip's new pattern, which
plays on in time. UNDO swaps the pattern from before back in.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field

import push2_python.constants

import definitions
from modes.clip_selection_mode import has_locks, without_locks
from sequencer import live_recorder
from sequencer.live_recorder import BAR, Note
from sequencer.scheduler import TICKS_PER_BEAT, TICKS_PER_STEP_TICK
from sequencer.sequencer_metro import TRACK_ATTRIBUTES, default_number_of_steps, empty_locks
from sequencer.sequencer_params import DEFAULT_TIMING, INF_STEPS

log = logging.getLogger("live_record")

# RECORD pressed up to this long after a beat counts from it, later from the next
LATE_PRESS = TICKS_PER_BEAT // 8

RECORD_BUTTON = push2_python.constants.BUTTON_RECORD
UNDO_BUTTON = push2_python.constants.BUTTON_UNDO


def step_tick(position):
    """The first sequencer tick at or after ``position``."""
    return -(-position // TICKS_PER_STEP_TICK)


@dataclass
class Recording:
    track: str
    clip: int
    origin: int                           # the position its first step is at
    last: int                             # the latest position seen
    notes: list[Note] = field(default_factory=list)


class LiveRecord:
    def __init__(self, app):
        self.app = app
        self.armed = False
        self.recording: Recording | None = None
        # What UNDO puts back: track, clip, engine, the clip's text, and where
        # its first step was (None: wherever the playhead is)
        self.undo_state: dict | None = None
        # Where beats are counted from (a recording that started the clock moves it)
        self.beat_origin = 0
        # Pads, buttons and MIDI in come on other threads than the main loop
        self._lock = threading.RLock()
        self._shown = None

    @property
    def metro(self):
        return self.app.metro_sequencer_mode

    @property
    def position(self):
        return self.app.global_timeline.position

    def time_scale(self, track):
        return self.metro.clip_time_scale(track)

    # --------------------------------------------------------------- buttons

    def on_button_pressed(self, button_name):
        if button_name == RECORD_BUTTON:
            self.press_record()
            return True
        if button_name == UNDO_BUTTON and self.undo_state is not None:
            self.undo()
            return True
        return None

    def press_record(self):
        with self._lock:
            if self.recording is not None:
                self.finish()
            elif self.armed:
                self.armed = False
                self.app.add_display_notification("Recording cancelled")
            else:
                self.app.set_melodic_mode()
                self.app.pads_need_update = True
                if self.metro.sequencer_is_playing:
                    self.start(self.app.instrument_selection_mode.get_current_instrument_short_name())
                else:
                    self.armed = True
                    self.app.add_display_notification("Ready to record: play a note to start")
        self.app.buttons_need_update = True

    def light(self):
        """What RECORD shows: off, waiting, or recording with a flash on the beat."""
        if self.recording is not None:
            beat = (self.position - self.recording.origin) % TICKS_PER_BEAT
            return "beat" if beat < TICKS_PER_BEAT // 4 else "recording"
        return "armed" if self.armed else "off"

    def update_buttons(self):
        shown = self.light()
        self._shown = shown
        color, animation = {
            "off": (definitions.OFF_BTN_COLOR, push2_python.constants.ANIMATION_STATIC),
            "armed": (definitions.RED, definitions.DEFAULT_ANIMATION),
            "recording": (definitions.RED, push2_python.constants.ANIMATION_STATIC),
            "beat": (definitions.WHITE, push2_python.constants.ANIMATION_STATIC),
        }[shown]
        buttons = self.app.push.buttons
        buttons.set_button_color(RECORD_BUTTON, color, animation=animation)
        buttons.set_button_color(
            UNDO_BUTTON, definitions.BLACK if self.undo_state is None else definitions.OFF_BTN_COLOR)

    # ----------------------------------------------------------------- notes

    def note_on(self, track, note, velocity):
        with self._lock:
            if self.armed and self.recording is None:
                self.start(track)
            recording = self.recording
            if recording is None or recording.track != track:
                return
            if not recording.notes:
                # Played before the beat the count was to start on: from the one before
                early = live_recorder.pulse_ticks(self.time_scale(track)) / 2
                while self.position - 0.5 < recording.origin - early:
                    recording.origin -= TICKS_PER_BEAT
            at = self.played_at(recording)
            self.end_note(recording, note, at)
            recording.notes.append(Note(at, note, velocity))

    def note_off(self, track, note):
        with self._lock:
            if self.recording is not None and self.recording.track == track:
                self.end_note(self.recording, note, self.played_at(self.recording))

    def played_at(self, recording):
        # (position is the next tick to run: now is between the last and that)
        return max(self.position - 0.5 - recording.origin, 0)

    @staticmethod
    def end_note(recording, note, at):
        for played in recording.notes:
            if played.note == note and played.end is None:
                played.end = at

    def start(self, track):
        """Start recording the track. Step 1 is about now: the next beat, or the
        one just gone; with the sequencer stopped, the moment it starts."""
        self.armed = False
        metro = self.metro
        position = self.position
        playing = metro.sequencer_is_playing
        if playing:
            since = position - LATE_PRESS - self.beat_origin
            origin = self.beat_origin - (-since // TICKS_PER_BEAT) * TICKS_PER_BEAT
        else:
            # From a sequencer tick
            origin = step_tick(position) * TICKS_PER_STEP_TICK
            self.beat_origin = origin
        self.recording = Recording(track, metro.current_clip(track), origin, position)
        metro.instrument_sequencers[track].live_recording = True
        if not playing:
            metro.toggle_playback()
            metro.refresh_sequencer_params()
        self.app.add_display_notification("Recording: press RECORD again to loop it")
        self.app.buttons_need_update = True

    # ------------------------------------------------------------ the pattern

    def finish(self):
        """End the recording: what was played becomes its clip's pattern."""
        with self._lock:
            recording, self.recording = self.recording, None
            if recording is None:
                return
            self.app.buttons_need_update = True
            sequencer = self.metro.instrument_sequencers[recording.track]
            if not recording.notes:                 # nothing played: the pattern stays
                sequencer.live_recording = False
                self.app.add_display_notification("Recording cancelled")
                return
            try:
                position = self.position
                # The clock went back to 0 (MIDI stop): what was played counts up to then
                was_reset = position < recording.last
                end = recording.last if was_reset else position
                time_scale = self.time_scale(recording.track)
                stages, length = live_recorder.record(recording.notes, end - recording.origin, time_scale)
                before = self.clip_state(recording.track, recording.clip)
                pages = self.write_pattern(recording.track, stages)
                # Play on from where the loop is by now, or from the top once it starts
                origin = 0 if was_reset else recording.origin
                if was_reset:
                    self.beat_origin = 0
                if not self.metro.sequencer_is_playing:
                    origin = position
                sequencer.follow_from = step_tick(origin)
                sequencer.save_state(clip=recording.clip)
                self.undo_state = {**before, "origin": None, "redo_origin": origin}
                self.app.clip_selection_mode.list_clips()
                bars = length / BAR
                size = f"{bars:g} bar{'' if bars == 1 else 's'}" if bars == int(bars) else \
                    f"{length // live_recorder.pulse_ticks(time_scale)} steps"
                self.app.add_display_notification(
                    f"Recorded {size} on {pages} page{'' if pages == 1 else 's'}. UNDO for the old pattern")
            except Exception:
                log.exception("could not turn the recording into a pattern")
                self.app.add_display_notification("Recording failed")
            finally:
                sequencer.live_recording = False

    def write_pattern(self, track, stages):
        metro = self.metro
        sequencer = metro.instrument_sequencers[track]
        tracks, pages = live_recorder.tracks_for(stages)
        # The old pattern's locks and layer lengths were for its own stages
        sequencer.locks = empty_locks(default_number_of_steps)
        sequencer.track_lengths = {}
        for name, attribute in TRACK_ATTRIBUTES.items():
            setattr(sequencer, attribute, tracks[name])
        sequencer.timing = {**(sequencer.timing or DEFAULT_TIMING), "pages": pages, "seq_steps": INF_STEPS}
        metro.show_clip_timing(track)
        metro.shown_pages = {**metro.shown_pages, track: 0}
        metro.update_pads_to_seq_state(track)
        # The clock thread has the new timing before it's told where to play from
        metro.refresh_sequencer_params()
        return pages

    def clip_state(self, track, clip):
        clips = self.app.clip_selection_mode
        return {"track": track, "clip": clip, "engine": clips.engine_name(track),
                "text": clips.read_clip(track, clip)}

    def undo(self):
        """Swap the pattern from before the recording back in; again, the recording."""
        with self._lock:
            if self.recording is not None:
                return
            state = self.undo_state
            track, clip, text = state["track"], state["clip"], state["text"]
            clips = self.app.clip_selection_mode
            now = self.clip_state(track, clip)
            if state["engine"] != now["engine"] and has_locks(text):
                text = without_locks(text)              # (they'd turn other controls)
            clips.replace_clip(track, clip, text, clips.clip_name(track, clip))
            clips.list_clips()
            if state["origin"] is not None and self.metro.current_clip(track) == clip:
                self.metro.refresh_sequencer_params()
                self.metro.instrument_sequencers[track].follow_from = step_tick(state["origin"])
            self.undo_state = {**now, "origin": state["redo_origin"], "redo_origin": state["origin"]}
            self.app.add_display_notification(
                f"{definitions.track_label(track)} clip {clip + 1}: "
                + ("old pattern back" if state["origin"] is None else "recording back"))
            self.app.buttons_need_update = True

    # ------------------------------------------------------ what can end it

    def track_selected(self, track):
        """Another track's notes wouldn't be recorded: keep what there is."""
        if self.recording is not None and self.recording.track != track:
            self.finish()

    def clip_leaving(self, track):
        """Before a track goes to another clip."""
        if self.recording is not None and self.recording.track == track:
            self.finish()

    def poll(self):
        """Every frame, on the main loop."""
        with self._lock:
            recording = self.recording
            if recording is not None:
                position = self.position
                elapsed = position - recording.origin
                if (not self.metro.sequencer_is_playing or position < recording.last
                        or live_recorder.is_full(recording.notes, elapsed, self.time_scale(recording.track))):
                    self.finish()
                else:
                    recording.last = position
        if self.light() != self._shown:
            self.update_buttons()
