import definitions
from controllers import push2_constants
import push2_python
from sequencer.sequencer_metro import SequencerMetro, LENGTH_TRACKS, STAGES
from sequencer.sequencer_params import INF_STEPS
from modes.melodic_mode import MelodicMode
import isobar as iso
import os
import sys
import time
import json
import traceback
from user_interface.display_utils import show_text
from osc_controls import (
    OSCControl,
    ControlSpacer,
    OSCControlSwitch,
    OSCGroup,
    OSCControlMenu,
)
from definitions import TRACK_NAMES_METRO
import logging

log = logging.getLogger("metro_sequencer_mode")

EMPTY_PATTERN = []

# The SCALE page is saved this often (seconds) at most while it's being changed
SCALE_AUTOSAVE_SECONDS = 2.0

TRACK_COLORS = {
    TRACK_NAMES_METRO[0]: definitions.GREEN,
    TRACK_NAMES_METRO[1]: definitions.ORANGE,
    TRACK_NAMES_METRO[2]: definitions.YELLOW,
    TRACK_NAMES_METRO[3]: definitions.TURQUOISE,
    TRACK_NAMES_METRO[4]: definitions.RED,
    TRACK_NAMES_METRO[5]: definitions.BLUE,
    TRACK_NAMES_METRO[6]: definitions.CYAN,
    TRACK_NAMES_METRO[7]: definitions.CYAN,
}

# The page buttons of the pages not shown: mid gray when the track plays, the
# usual dark gray when it's muted
UNMUTED_TRACK_COLOR = definitions.GRAY_MID
MUTED_TRACK_COLOR = definitions.GRAY_DARK
# A lit pad whose stage has p-locks, on a layer shorter than the gate's 8
# stages: the locks follow the gate's stages, not this layer's playhead
SHORT_LAYER_LOCK_COLOR = definitions.GRAY_MID
# A locked step: white (or the shorter layer's gray) and the step's own colour in turn,
# the slowest blink (a half note at 120 BPM)
LOCKED_STEP_ANIMATION = push2_python.constants.ANIMATION_BLINKING_HALF


def shown_track_color(track_name):
    """The page shown: its colour at full brightness, so it stands out from
    the gray of the other pages."""
    return TRACK_COLORS[track_name] + "_bright"


def muted_shown_track_color(track_name):
    """The page shown when its track is muted: a dimmed version of its colour."""
    return TRACK_COLORS[track_name] + "_darker1"


track_button_names = [
    push2_python.constants.BUTTON_1_32T,
    push2_python.constants.BUTTON_1_32,
    push2_python.constants.BUTTON_1_16T,
    push2_python.constants.BUTTON_1_16,
    push2_python.constants.BUTTON_1_8T,
    push2_python.constants.BUTTON_1_8,
    # push2_python.constants.BUTTON_1_4T,
    # push2_python.constants.BUTTON_1_4,
]



# ---------------------------------------------------------------------------
# Module-level menu-item data -- replaces the three ~600-line inline literals
# that were embedded inside initialize().
# ---------------------------------------------------------------------------

_SCALE_ITEMS = [
    {
        "$type": "menu-item",
        "label": "{n}/32".format(n=n),
        "onselect": {"$type": "message", "address": "/", "value": n},
    }
    for n in range(1, 33)
]

# Seq Steps / Main Steps: 2/32 .. 32/32, then 1+1/32 .. 1+32/32, then INF
# (never reset). INF is last so saved SCALE pages keep their positions.
_STEP_ITEMS = [
    {
        "$type": "menu-item",
        "label": "{n}/32".format(n=n),
        "onselect": {"$type": "message", "address": "/", "value": n},
    }
    for n in range(2, 33)
] + [
    {
        "$type": "menu-item",
        "label": "1+{n}/32".format(n=n),
        "onselect": {"$type": "message", "address": "/", "value": 32 + n},
    }
    for n in range(1, 33)
] + [
    {
        "$type": "menu-item",
        "label": "INF",
        "onselect": {"$type": "message", "address": "/", "value": INF_STEPS},
    }
]

# What a new track's SCALE page starts on. scale_menu_metro.json, which a fresh
# image starts with, has the same for every track.
DEFAULT_GATE_LEN = 0.5
DEFAULT_TIME_SCALE = 4          # 4/32, for Seq and Main Time Scale
DEFAULT_STEPS = INF_STEPS       # for Seq and Main Steps


def _item_position(items, value):
    """Where in a menu's ``items`` the one that means ``value`` is."""
    return next(i for i, item in enumerate(items) if item["onselect"]["value"] == value)


def _make_track_controls(color_func):
    """Build the 8 scale-edit controls for one instrument/track.

    Index map (relied upon by refresh_sequencer_params):
      0 = Gate Len (OSCControl range 0-1)
      1-3 = spacers
      4 = Seq Time Scale (menu, 1-32)
      5 = Seq Steps     (menu, 2-64 steps or INF)
      6 = Main Time Scale (menu, 1-32)
      7 = Main Steps    (menu, 2-64 steps or INF)
    """
    gate_len = OSCControl(
        {"$type": "control-range", "label": "Gate Len", "address": "/", "min": 0, "max": 1},
        color_func, None,
    )
    seq_time_scale = OSCControlMenu(
        {"$type": "control-menu", "menu_label": "Seq Time Scale", "items": _SCALE_ITEMS},
        color_func, None,
    )
    seq_steps = OSCControlMenu(
        {"$type": "control-menu", "menu_label": "Seq Steps", "items": _STEP_ITEMS},
        color_func, None,
    )
    main_time_scale = OSCControlMenu(
        {"$type": "control-menu", "menu_label": "Main Time Scale", "items": _SCALE_ITEMS},
        color_func, None,
    )
    main_steps = OSCControlMenu(
        {"$type": "control-menu", "menu_label": "Main Steps", "items": _STEP_ITEMS},
        color_func, None,
    )

    gate_len.value = DEFAULT_GATE_LEN
    for menu in (seq_time_scale, main_time_scale):
        menu.value = _item_position(_SCALE_ITEMS, DEFAULT_TIME_SCALE)
    for menu in (seq_steps, main_steps):
        menu.value = _item_position(_STEP_ITEMS, DEFAULT_STEPS)

    return [gate_len, ControlSpacer(), ControlSpacer(), ControlSpacer(),
            seq_time_scale, seq_steps, main_time_scale, main_steps]


class MetroSequencerMode(MelodicMode):
    # Immutable configuration -- safe to keep at class scope.
    sequencer_pad_matrix = [
        range(92, 100),
        range(84, 92),
        range(76, 84),
        range(68, 76),
        range(60, 68),
        range(52, 60),
        range(44, 52),
        range(36, 44),
    ]
    pad_quick_press_time = 0.400
    encoder_short_press_time = 400000000
    major_scale = [0, 2, 4, 5, 7, 9, 11, 12]
    scale_menu_filename = "scale_menu_metro.json"
    # SCALE page changed since it was last saved; when it was last autosaved
    scale_state_dirty = False
    _scale_autosave_at = 0.0
    # Pads pressed with Shift to set a track's length (not steps to edit).
    # Immutable: replaced, never changed in place.
    length_pads_held = frozenset()

    def initialize(self, settings):
        # -- instance-level mutable state (was class-level, caused cross-test bleed) --
        self.button_1_8_pressed = False
        self.button_tie_pressed = False
        self.button_gate_stack = False
        self.playhead = 0
        self.seq_tick = 0
        self.sequencer_is_playing = False
        self.current_selected_section_and_page = {}
        self.instrument_sequencers = {}
        self.tempo = 120
        self.show_scale_menu = False
        self.global_timeline = None
        self.selected_track = TRACK_NAMES_METRO[0]
        self.pads_press_time = [False] * 64
        self.disable_controls = False
        self.draw_pads = True
        self.instrument_scale_edit_controls = {}
        self.scale_edit_controls = []
        self.metro_seq_pad_state = {}
        self.steps_held = []
        self.encoders_held = [False] * 8
        self.encoder_incr_since_held = [False] * 8
        self.length_pads_held = frozenset()

        super().initialize(settings)
        self.global_timeline = self.app.global_timeline

        for instrument_short_name in self.get_all_distinct_instrument_short_names_helper():
            self._init_instrument(instrument_short_name)

    @staticmethod
    def _default_pad_state():
        """Return a fresh 8x8 pad state grid (bottom row active, rest off)."""
        state = [[False] * 8 for _ in range(7)]
        state.append([True] * 8)
        return state

    def _init_instrument(self, instrument_short_name):
        """Initialise all per-instrument state for one instrument short name."""
        self.instrument_sequencers[instrument_short_name] = SequencerMetro(
            self.app.instruments[instrument_short_name],
            self.sequencer_on_tick,
            self.playhead,
            self.send_osc_func,
            self.global_timeline,
            self.app,
        )
        self.instrument_scale_edit_controls[instrument_short_name] = (
            _make_track_controls(self.get_current_instrument_color_helper)
        )
        self.metro_seq_pad_state[instrument_short_name] = {
            track_name: self._default_pad_state()
            for track_name in TRACK_NAMES_METRO
        }

    def refresh_sequencer_params(self) -> None:
        """Push a fresh SequencerParams snapshot to every active sequencer.

        Called from the asyncio thread (app.check_for_delayed_actions) so that
        the MIDI clock thread can read UI-owned values without touching mode
        objects directly.
        """
        from sequencer.sequencer_params import SequencerParams

        for name, seq in self.instrument_sequencers.items():
            controls = self.instrument_scale_edit_controls.get(name)
            if not controls:
                continue

            def _menu_int(idx: int, default: int) -> int:
                item = controls[idx].get_active_menu_item()
                if item is not None and item.value is not None:
                    return int(item.value)
                return default

            tracks_active = self.app.mute_mode.tracks_active.get(name, {})

            seq.params = SequencerParams(
                sequencer_is_playing=self.sequencer_is_playing,
                gate_track_active=bool(tracks_active.get("gate", True)),
                pitch_track_active=bool(tracks_active.get("pitch", True)),
                octave_track_active=bool(tracks_active.get("octave", True)),
                velocity_track_active=bool(tracks_active.get("velocity", True)),
                mutes_skips_track_active=bool(tracks_active.get("mutes_skips", True)),
                lock_scale_track_active=bool(tracks_active.get("lock_scale", True)),
                gate_len=float(controls[0].value),
                seq_time_scale=_menu_int(4, 1),
                pattern_len=_menu_int(5, 16),
                main_seq_time_scale=_menu_int(6, 1),
                main_pattern_len=_menu_int(7, 64),
            )

    def update_pads_to_seq_state(self):
        for (
            instrument_short_name
        ) in self.get_all_distinct_instrument_short_names_helper():
            seq = self.instrument_sequencers[instrument_short_name]
            
            # this updates all the pitch tracks
            pitch_track_name = TRACK_NAMES_METRO[0]
            pitch_seq_track = seq.get_track_by_name(pitch_track_name)
            pitch_pad_state = self.metro_seq_pad_state[instrument_short_name][pitch_track_name]
            
            for idx in range(8):
                pitch_val = pitch_seq_track[idx * 8]
                
                # for single pads
                if pitch_val in self.major_scale:
                    pitch_val_idx = self.major_scale.index(pitch_val)
                    for y in range(8):
                        if pitch_val_idx == y: 
                            pitch_pad_state[7 - y][idx] = True
                        else:
                            pitch_pad_state[7 - y][idx] = False
                
                # for double pads
                else:
                    # Turn off all pads, turn on the two we need
                    pitch_val_idx = self.major_scale.index(pitch_val - 1)
                    for y in range(8):
                        pitch_pad_state[7-y][idx] = False
                    pitch_pad_state[7 - pitch_val_idx][idx] = True
                    pitch_pad_state[6 - pitch_val_idx][idx] = True
                            
                        
            
            # this updates all the octave tracks
            octave_track_name = TRACK_NAMES_METRO[1]
            octave_seq_track = seq.get_track_by_name(octave_track_name)
            octave_pad_state = self.metro_seq_pad_state[instrument_short_name][octave_track_name]
            
            for idx in range(8):
                octave_val = octave_seq_track[idx * 8]
                for y in range(8):
                    if octave_val == y: 
                        octave_pad_state[7 - y][idx] = True
                    else:
                        octave_pad_state[7 - y][idx] = False
                        
            # this updates all the velocity tracks
            velocity_track_name = TRACK_NAMES_METRO[2]
            velocity_seq_track = seq.get_track_by_name(velocity_track_name)
            velocity_pad_state = self.metro_seq_pad_state[instrument_short_name][velocity_track_name]
            
            for idx in range(8):
                vel_val = velocity_seq_track[idx * 8]
                for y in range(8):
                    if vel_val == y: 
                        velocity_pad_state[7 - y][idx] = True
                    else:
                        velocity_pad_state[7 - y][idx] = False
            
            # this loop updates all the gate tracks
            gate_track_name = TRACK_NAMES_METRO[3]
            gate_seq_track = seq.get_track_by_name(gate_track_name)
            gate_pad_state = self.metro_seq_pad_state[instrument_short_name][gate_track_name]
            for step_idx, step in enumerate(gate_seq_track):
                step_x = int(step_idx / 8)
                step_y = 7 - step_idx % 8    
                gate_pad_state[step_y][step_x] = step
            
            # this loop updates all the mutes/skips tracks
            mute_skip_track_name = TRACK_NAMES_METRO[4]
            mute_skip_seq_track = seq.get_track_by_name(mute_skip_track_name)
            mute_skip_pad_state = self.metro_seq_pad_state[instrument_short_name][mute_skip_track_name]
            for step_idx, step in enumerate(mute_skip_seq_track):
                step_x = int(step_idx / 8)
                step_y = 7 - step_idx % 8    
                mute_skip_pad_state[step_y][step_x] = step
            
                
            # this updates all the velocity tracks
            lock_scale_track_name = TRACK_NAMES_METRO[5]
            lock_scale_seq_track = seq.get_track_by_name(lock_scale_track_name)
            lock_scale_pad_state = self.metro_seq_pad_state[instrument_short_name][lock_scale_track_name]
            
            for idx in range(8):
                lock_val = lock_scale_seq_track[idx * 8]
                for y in range(8):
                    if lock_val == y: 
                        lock_scale_pad_state[7 - y][idx] = True
                    else:
                        lock_scale_pad_state[7 - y][idx] = False
            
                
            self.update_pads()
            self.app.pads_need_update = True
    
    def current_clip(self, instrument_short_name):
        """The clip the track is playing (the last pad pressed in its column on
        the clip page); 0 until one is picked."""
        try:
            pressed = self.app.clip_selection_mode.last_pad_in_column_pressed
            return int(pressed[instrument_short_name][0])
        except (AttributeError, KeyError, IndexError, TypeError, ValueError):
            return 0

    def load_state(self):
        # Each track's sequence, from the clip it's on
        for (
            instrument_short_name
        ) in self.get_all_distinct_instrument_short_names_helper():
            self.instrument_sequencers[instrument_short_name].load_state(
                clip=self.current_clip(instrument_short_name)
            )
        self.load_scale_state()

    def load_scale_state(self):
        """The SCALE page's settings (global, not per clip). A track missing
        from the file keeps its defaults; the others still load."""
        if not os.path.exists(self.scale_menu_filename):
            return
        try:
            with open(self.scale_menu_filename) as f:
                dump = json.load(f)
        except (OSError, ValueError) as e:
            log.warning("could not load %s: %s", self.scale_menu_filename, e)
            return
        if not isinstance(dump, dict):
            return
        for instrument_short_name, controls in self.instrument_scale_edit_controls.items():
            saved = dump.get(instrument_short_name)
            if not isinstance(saved, list):
                continue
            for control, value in zip(controls, saved):
                if isinstance(control, ControlSpacer) or value is None:
                    continue
                control.value = value
        self.scale_state_dirty = False

    def get_scale_state(self):
        """Each track's SCALE page values, by control position (None for spacers)."""
        return {
            instrument_short_name: [
                None if isinstance(control, ControlSpacer) else control.value
                for control in controls
            ]
            for instrument_short_name, controls in self.instrument_scale_edit_controls.items()
        }

    def save_scale_state(self):
        tmp = self.scale_menu_filename + ".tmp"
        try:
            with open(tmp, "w") as f:
                json.dump(self.get_scale_state(), f)
            os.replace(tmp, self.scale_menu_filename)  # a crash mid-save leaves the old file
            self.scale_state_dirty = False
        except (OSError, TypeError, ValueError) as e:
            log.warning("could not save %s: %s", self.scale_menu_filename, e)

    def autosave_scale_state(self, now=None):
        """Save the SCALE page when it changed (at most every SCALE_AUTOSAVE_SECONDS)."""
        if not self.scale_state_dirty:
            return
        now = time.monotonic() if now is None else now
        if now - self._scale_autosave_at < SCALE_AUTOSAVE_SECONDS:
            return
        self._scale_autosave_at = now
        self.save_scale_state()

    def save_sequences(self):
        """Each track's sequence, into the clip it's on."""
        for (
            instrument_short_name
        ) in self.get_all_distinct_instrument_short_names_helper():
            self.instrument_sequencers[instrument_short_name].save_state(
                clip=self.current_clip(instrument_short_name)
            )

    def save_state(self):
        self.save_sequences()
        self.save_scale_state()

    def start_timeline(self):
        self.global_timeline.background()

    def stop_timeline(self):
        self.global_timeline.stop()

    def activate(self):
        self.disable_controls = False
        self.draw_pads = True
        self.app.steps_held = []
        self.steps_held = []
        self.active_track_button_on()
        self.push.buttons.set_button_color(push2_constants.BUTTON_SCALE, definitions.GRAY_DARK)
        self.update_shift_button()
        self.update_delete_button()

    def deactivate(self):
        self.app.steps_held = []
        self.steps_held = []
        self.show_scale_menu = False
        self.draw_pads = False
        self.disable_controls = False
        self.all_track_buttons_off()
        self.push.buttons.set_button_color(push2_constants.BUTTON_SCALE, definitions.BLACK)
        self.push.buttons.set_button_color(push2_constants.BUTTON_SHIFT, definitions.OFF_BTN_COLOR)
        self.update_delete_button()

    def update_delete_button(self):
        """DELETE lights white while a step is held: it then clears that
        step's p-locks (on_button_pressed). Off otherwise."""
        color = definitions.WHITE if self.steps_held else definitions.BLACK
        self.push.buttons.set_button_color(push2_constants.BUTTON_DELETE, color)
        
    def active_track_button_on(self):
        """The page buttons: the page shown in its track's colour at full
        brightness (dimmed when the track is muted); the others mid gray, or dark gray when their track
        is muted."""
        for idx, track_button in enumerate(track_button_names):
            track_name = TRACK_NAMES_METRO[idx]
            active = self.track_is_active(track_name)
            if track_name != self.selected_track:
                color = UNMUTED_TRACK_COLOR if active else MUTED_TRACK_COLOR
                self.push.buttons.set_button_color(track_button, color)
            elif active:
                self.push.buttons.set_button_color(track_button, shown_track_color(track_name))
            else:
                self.push.buttons.set_button_color(track_button, muted_shown_track_color(track_name))

    def _current_tracks_active(self):
        """The current instrument's track mutes (MuteMode's, which the Mute
        page shows and refresh_sequencer_params plays): track name -> active."""
        tracks_active = self.app.mute_mode.tracks_active
        instrument_short_name = self.get_current_instrument_short_name_helper()
        if instrument_short_name not in tracks_active:
            tracks_active[instrument_short_name] = {name: True for name in TRACK_NAMES_METRO}
        return tracks_active[instrument_short_name]

    def track_is_active(self, track_name):
        """Whether the current instrument's ``track_name`` is playing (not muted)."""
        try:
            return self._current_tracks_active().get(track_name, True) is not False
        except (AttributeError, KeyError, TypeError):    # no Mute page (yet)
            return True

    def toggle_track_mute(self, track_name):
        """Mute the current instrument's ``track_name``, or unmute it."""
        tracks_active = self._current_tracks_active()
        tracks_active[track_name] = not tracks_active.get(track_name, True)
        state = "on" if tracks_active[track_name] else "muted"
        self.app.add_display_notification(
            "{}: {}".format(track_name.replace("_", " ").title(), state)
        )
        self.active_track_button_on()
        self.app.buttons_need_update = True
        self.app.pads_need_update = True

    def all_track_buttons_off(self):
        for idx in range(0, 6):
            track_button = track_button_names[idx]
            self.push.buttons.set_button_color(track_button, definitions.BLACK)
        
    def get_settings_to_save(self):
        return {}

    def pad_ij_to_midi_note(self, pad_ij):
        return self.sequencer_pad_matrix[pad_ij[0]][pad_ij[1]]

    def index_to_pad_ij(self, index):
        pad_j = index % 8
        pad_i = 7 - int(index / 8)
        pad_ij = [pad_i, pad_j]
        return pad_ij

    def ij_to_index(self, i, j):
        idx = self.sequencer_pad_matrix[i][j] - 36
        return idx

    def update_octave_buttons(self):
        # Rhythmic does not have octave buttons
        pass

    def sequencer_on_tick(self, instrument_name, length):
        # if seq is active
        
        if self.app.is_mode_active(self.app.metro_sequencer_mode):
            self.update_pads()
        if self.get_current_instrument_short_name_helper() == instrument_name:
            self.playhead = self.instrument_sequencers[instrument_name].playhead

    def get_all_distinct_instrument_short_names_helper(self):
        return (
            self.app.instrument_selection_mode.get_all_distinct_instrument_short_names()
        )

    def get_current_instrument_short_name_helper(self):
        return self.app.instrument_selection_mode.get_current_instrument_short_name()

    def get_current_instrument_osc_port(self):
        return self.app.instrument_selection_mode.get_current_instrument_info()[
            "osc_out_port"
        ]

    def get_current_instrument_color_helper(self):
        return self.app.instrument_selection_mode.get_current_instrument_color()

    def new_instrument_selected(self):
        instrument_index = self.app.instrument_selection_mode.selected_instrument % 8
        instrument_index = int(
            (self.app.instrument_selection_mode.selected_instrument - instrument_index)
            / 8
        )

        self.selected_instrument = TRACK_NAMES_METRO[0]

        device = self.app.osc_mode.get_current_instrument_device()
        device.disable_controls = self.disable_controls
        # print(self.selected_instrument)
        # print(self.app.osc_mode.get_current_instrument_osc_address_sections())

    def set_pitch_for_column(self, i):
        
        # Get pitch pads value
        # get octave
        
        # pitch + 12*octave
        # set pitch in batches of eight to cover for the up to 8 tall gate stacks
        
        pass

    def update_display(self, ctx, w, h):
        if self.show_scale_menu == True:
            background_colour = self.get_current_instrument_color_helper()
            instrument_name = self.get_current_instrument_short_name_helper()
            controls = self.instrument_scale_edit_controls[instrument_name]
        
            # ctx.save()
            ctx.move_to(0, 0)
            ctx.line_to(0, 135)
            ctx.line_to(960, 135)
            ctx.line_to(960, 0)
            ctx.set_source_rgb(0, 0, 0)
            ctx.close_path()
            ctx.fill_preserve()
            offset = 0
            for control in controls:
                control.draw(ctx, offset)
                offset += 1

            # ctx.restore()

    def update_pads(self):
        if self.draw_pads == True:
            try:
                instrument_name = self.get_current_instrument_short_name_helper()
                pad_state = self.metro_seq_pad_state[instrument_name]
                seq_pad_state = pad_state[self.selected_track]
                button_colors = [definitions.OFF_BTN_COLOR] * 64
                # Static, or (animation, the colour it alternates with)
                pad_animations = [push2_python.constants.ANIMATION_STATIC] * 64
                lock_colors = [None] * 64     # the colour each locked step blinks
                selected_scale_controls = self.instrument_scale_edit_controls[
                    instrument_name
                ]
                track_length = 64
                
                seq = self.instrument_sequencers[instrument_name]
                
                gate_idx = seq.step_index
                gate_idx_x = int(gate_idx / 8)
                gate_idx_y = 7 - gate_idx % 8    
                # The column the selected track is playing: its own when it's
                # shorter than the gate track. Columns past its length are dim.
                track_len = STAGES
                if self.selected_track in LENGTH_TRACKS:
                    track_len = seq.get_track_length(self.selected_track)
                    gate_idx_x = seq.track_stage(self.selected_track)
                
                for i, value in enumerate(seq_pad_state):
                    # Gets the entire row
                    for j, value in enumerate(value):
                        idx = i * 8 + j
                        lock_index = j*8 + 7-i
                        locks = seq.locks[lock_index]
                        draw_lock = False
                        for device in locks:
                            for param in device:
                                if param != None:
                                    # print("True")
                                    draw_lock = True



                        # Set pad colours for on/off states of the seq
                        if seq_pad_state[i][j] is True:
                            # A step in the selected track's colour; with p-locks it
                            # blinks white over that colour, so the step still shows.
                            # Locks play on the gate's stages, so on a shorter layer,
                            # whose own stages drift from the gate's, the white is dimmer.
                            if draw_lock == False:
                                button_colors[idx] = TRACK_COLORS[self.selected_track]
                            else:
                                button_colors[idx] = (
                                    SHORT_LAYER_LOCK_COLOR if track_len < STAGES
                                    else definitions.WHITE
                                )
                                pad_animations[idx] = (
                                    LOCKED_STEP_ANIMATION,
                                    TRACK_COLORS[self.selected_track],
                                )
                                lock_colors[idx] = button_colors[idx]

                        if self.selected_track != TRACK_NAMES_METRO[3] and (idx % 8) == gate_idx_x:
                            button_colors[idx] = definitions.PINK
                        
                        if seq_pad_state[i][j] == "Off":
                            button_colors[idx] = definitions.OFF_BTN_COLOR

                        if seq_pad_state[i][j] == "Tie":
                            button_colors[idx] = definitions.GREEN_RGB

                        if seq_pad_state[i][j] is False:
                            button_colors[idx] = definitions.BLACK

                        if j >= track_len:
                            # Past the track's length: not played
                            button_colors[idx] = (
                                definitions.GRAY_DARK
                                if seq_pad_state[i][j] is True
                                else definitions.BLACK
                            )
                        
                if self.selected_track == TRACK_NAMES_METRO[3]:
                    # Draw the playhead
                    button_colors[gate_idx_y * 8 + gate_idx_x] = definitions.PINK
                # Anything drawn over a locked step after it (the playhead,
                # Off, a tie) is static
                for idx, color in enumerate(button_colors):
                    if color != lock_colors[idx]:
                        pad_animations[idx] = push2_python.constants.ANIMATION_STATIC
                # makes the values into multi-dimensional arrays
                button_colors_array = [button_colors[r * 8:r * 8 + 8] for r in range(8)]
                pad_animations_array = [pad_animations[r * 8:r * 8 + 8] for r in range(8)]

                self.forget_changed_blinks(pad_animations)
                self.push.pads.set_pads_color(button_colors_array, pad_animations_array)
            except Exception as exception:
                exception_message = str(exception)
                exception_type, exception_object, exception_traceback = sys.exc_info()
                filename = os.path.split(exception_traceback.tb_frame.f_code.co_filename)[1]

                print(
                    f"{exception_message} {exception_type} {filename}, Line {exception_traceback.tb_lineno}"
                )

    # The colour each pad last blinked against (index -> colour or None)
    pad_blink_alts: dict = {}

    def forget_changed_blinks(self, pad_animations):
        """push2_python skips a pad whose colour and animation it already sent,
        though the colour a blink alternates with may have changed (another
        page's colour, the same white). Forget those pads so they're resent."""
        alts = {
            idx: anim[1] if isinstance(anim, tuple) else None
            for idx, anim in enumerate(pad_animations)
        }
        sent = getattr(self.push.pads, "current_pads_state", None)
        if isinstance(sent, dict):
            for idx, alt in alts.items():
                if alt != self.pad_blink_alts.get(idx):
                    i, j = idx // 8, idx % 8     # the rows set_pads_color gets, top first
                    sent.pop(self.push.pads.pad_ij_to_pad_n(i, j), None)
        self.pad_blink_alts = alts

    def on_pad_pressed(self, pad_n, pad_ij, velocity):
        # Shift + a pad on any page but the gate page (where Shift ties steps):
        # the track plays up to that pad's column, then loops
        if getattr(self, "button_tie_pressed", False) and self.selected_track in LENGTH_TRACKS:
            self.length_pads_held = self.length_pads_held | {pad_n - 36}
            self.app.queue.append(
                self.async_set_track_length(self.selected_track, pad_ij[1] + 1)
            )
            return
        # Note the held step now, not in the queued task: the release arrives on
        # this thread straight away, and a quick tap could otherwise be released
        # before its press ran. Its step then stayed "held" for good, and every
        # later p-lock went to that step instead of the one under the finger.
        idx_n = pad_n - 36
        self.steps_held.append(idx_n)
        self.app.steps_held.append(self.index_to_pad_ij(idx_n)[1])
        self.disable_controls = True
        self.update_delete_button()
        # TODO: VERY RUDE but IG it works???
        self.app.queue.append(self.async_pad_pressed(pad_n=pad_n))

    async def async_set_track_length(self, track_name, length):
        self.set_track_length(track_name, length)

    def set_track_length(self, track_name, length):
        """Set the current instrument's ``track_name`` to play ``length``
        stages (pad columns) before looping."""
        seq = self.instrument_sequencers[self.get_current_instrument_short_name_helper()]
        seq.set_track_length(track_name, length)
        self.app.pads_need_update = True

    def held_lock_step(self):
        """The step (column) p-locks are recorded on and shown for: the first
        pad still held, or None."""
        return self.app.steps_held[0] if self.app.steps_held else None

    async def async_pad_pressed(self, pad_n):
        try:
            pad_state = self.metro_seq_pad_state[
                self.get_current_instrument_short_name_helper()
            ]
            idx_n = pad_n - 36
            seq = self.instrument_sequencers[self.get_current_instrument_short_name_helper()]
            seq_pad_state = pad_state[self.selected_track]
            idx_ij = self.index_to_pad_ij(idx_n)
            idx_i = idx_ij[0]
            idx_j = idx_ij[1]
        except Exception as e:
            print("Exception on_pad_pressed, init", e)
        # Pitch track
        if self.selected_track == TRACK_NAMES_METRO[0]:
            try:
                pitch_value = None
                if len(self.steps_held) == 2:
                    step_0_ij = self.index_to_pad_ij(self.steps_held[-1])
                    step_1_ij = self.index_to_pad_ij(self.steps_held[-2])
                # Two pads, this is so the if only activates when
                # the two pads are in the same column
                # for all other cases see else statement
                if len(self.steps_held) == 2 and step_0_ij[1] == step_1_ij[1]:
                    # print("two pads")
                    step_a_idx = self.steps_held[-1]
                    step_a_ij = self.index_to_pad_ij(step_a_idx)
                    step_a_i = step_a_ij[0]
                    step_a_j = step_a_ij[1]

                    step_b_idx = self.steps_held[-2]
                    step_b_ij = self.index_to_pad_ij(step_b_idx)
                    step_b_i = step_b_ij[0]
                    step_b_j = step_b_ij[1]
                    
                    # For both take the value of the lower step and sharpen it
                    pitch_value = self.major_scale[min(7-step_a_i, 7-step_b_i)] + 1
                    
                    # check pad_i for both to see if they're adjecent
                    if abs(step_a_i - step_b_i) == 1:

                        # If either pad if off turn both on
                        if (
                            seq_pad_state[step_a_i][step_a_j] == True
                            or seq_pad_state[step_b_i][step_b_j] == True
                        ):

                            # Turn off all other pads in the column
                            for x in range(8):
                                seq_pad_state[x][idx_j] = False

                            # Turn on target pads
                            seq_pad_state[step_a_i][step_a_j] = True
                            seq_pad_state[step_b_i][step_b_j] = True

                        # if both are on save time and cont in on_pad_released
                        elif (
                            seq_pad_state[step_a_i][step_a_j] == True
                            and seq_pad_state[step_b_i][step_b_j] == True
                        ):
                            self.pads_press_time[step_a_idx] = time.time()
                            self.pads_press_time[step_b_idx] = time.time()

                    # if they're not adjecent turn on just the latest one
                    if abs(step_a_i - step_b_i) > 1:

                        if seq_pad_state[step_a_i][step_a_j] == False:
                            # Turn off all other pads in the column
                            for x in range(8):
                                seq_pad_state[x][idx_j] = False

                            # Turn on target pads
                            seq_pad_state[step_a_i][step_a_j] = True

                        # If it's on save time and cont in on_pad_released
                        elif seq_pad_state[step_a_i][step_a_j] == False:
                            self.pads_press_time[step_a_idx] = time.time()
                    self.app.pads_need_update = True
                
                else:
                    # print("Single pad")
                    # Turn off all other pads in the column
                    for x in range(8):
                        seq_pad_state[x][idx_j] = False
                    # If a pad is off, turn it on
                    seq_pad_state[idx_i][idx_j] = True
                    
                    # Set pitch step according to scale
                    idx = 7 - idx_i
                    pitch_value = self.major_scale[idx]
                    
                    # If it's on, save the time and cont in on_pad_released
                    if seq_pad_state[idx_i][idx_j] == True:
                        self.pads_press_time[idx_n] = time.time()
                        #TODO: call func to show lock here

                # Set the pitches
                for x in range(8):
                    seq.set_state([TRACK_NAMES_METRO[0]], idx_j*8 + x, pitch_value)
            except Exception as e:
                print("Exception in on_pad_pressed, pitch", e)
        
        # Octaves track
        elif self.selected_track == TRACK_NAMES_METRO[1]:
            try:
                # If a pad is off, turn it on
                if seq_pad_state[idx_i][idx_j] == False:
                    # Turn off all other pads in the column
                    for x in range(8):
                        seq_pad_state[x][idx_j] = False
                    seq_pad_state[idx_i][idx_j] = True

                # If it's on, save the time and cont in on_pad_released
                elif seq_pad_state[idx_i][idx_j] == True:
                    self.pads_press_time[idx_n] = time.time()
                    #TODO: call func to show lock here
                # Set the oct values
                for x in range(8):
                    seq.set_state([TRACK_NAMES_METRO[1]], idx_j*8 + x, 7- idx_i)
            except Exception as e:   
                print("Exception in on_pad_pressed, oct", e) 
        # Vel track
        elif self.selected_track == TRACK_NAMES_METRO[2]:
            try:
                # If a pad is off, turn it on
                if seq_pad_state[idx_i][idx_j] == False:
                    # Turn off all other pads in the column
                    for x in range(8):
                        seq_pad_state[x][idx_j] = False
                    seq_pad_state[idx_i][idx_j] = True

                # If it's on, save the time and cont in on_pad_released
                elif seq_pad_state[idx_i][idx_j] == True:
                    self.pads_press_time[idx_n] = time.time()
                    #TODO: call func to show lock here
                # Set the oct values
                for x in range(8):
                    seq.set_state([TRACK_NAMES_METRO[2]], idx_j*8 + x, 7- idx_i)
            except Exception as e:
                print("Exceptio in on_pad_pressed, vel", e)

        # Gates track
        elif self.selected_track == TRACK_NAMES_METRO[3]:
            try:
                self.app.pads_need_update = True

                # SELECT held: the pad sets the height of the stage's stack
                if (self.button_gate_stack == True):

                    # Turn all pads above step black, below grey
                    for x in range(8):
                        if x < idx_i:
                            seq_pad_state[x][idx_j] = False
                        if x == idx_i:
                            seq_pad_state[x][idx_j] = True
                        if x > idx_i:
                            # Makes sure we always have pads in off state
                            # While not overriding current state
                            if seq_pad_state[x][idx_j] == False:
                                seq_pad_state[x][idx_j] = "Off"
                            else:
                                pass
                # If it's on, save the time and cont in on_pad_released
                elif (
                    seq_pad_state[idx_i][idx_j] == True
                    or seq_pad_state[idx_i][idx_j] == "Tie"
                ):
                    if self.button_tie_pressed == True and seq_pad_state[idx_i][idx_j] != "Tie":
                        seq_pad_state[idx_i][idx_j] = "Tie"
                    else:                        
                        self.pads_press_time[idx_n] = time.time()
                        return
                    #TODO: call func to show lock here


                # For normal step edit
                if (
                    seq_pad_state[idx_i][idx_j] != True
                ):

                    # Turn pad on
                    if seq_pad_state[idx_i][idx_j] != False:
                        # for inputing a tie (green pad)
                        if self.button_tie_pressed == True:
                            seq_pad_state[idx_i][idx_j] = "Tie"
                        # Normal step
                        else:
                            seq_pad_state[idx_i][idx_j] = True
                            


                # sets pad state
                for idx_i, i in enumerate(seq_pad_state):
                    for idx_j, j in enumerate(i):
                        seq.set_state([TRACK_NAMES_METRO[3]], idx_j*8 + 7 - idx_i, j)
            except Exception as e:
                print("Exception in on_pad_pressed, gate", e)
        # Skips track 
        elif self.selected_track == TRACK_NAMES_METRO[4]:
            try:
                # If a pad is off
                if seq_pad_state[idx_i][idx_j] == False:
                    
                    # for skips
                    if idx_i == 7: 
                        seq.set_state([TRACK_NAMES_METRO[4]], idx_j*8 + 7- idx_i, True)
                        seq_pad_state[idx_i][idx_j] = True
                    # for probability
                    else:
                        for x in range(7):
                            seq.set_state([TRACK_NAMES_METRO[4]], idx_j*8 + 7- x, False)
                            seq_pad_state[x][idx_j] = False
                        
                        seq.set_state([TRACK_NAMES_METRO[4]], idx_j*8 + 7- idx_i, True)
                        seq_pad_state[idx_i][idx_j] = True
                # If it's on, save the time and cont in on_pad_released
                elif seq_pad_state[idx_i][idx_j] == True:
                    self.pads_press_time[idx_n] = time.time()
                    #TODO: call func to show lock here
            except Exception as e:
                print("Exception in on_pad_pressed, skips", e)
        
        # Plock track
        elif self.selected_track == TRACK_NAMES_METRO[5]:
            try:
                # If a pad is off, turn it on
                if seq_pad_state[idx_i][idx_j] == False:
                    # Turn off all other pads in the column
                    for x in range(8):
                        seq_pad_state[x][idx_j] = False
                    seq_pad_state[idx_i][idx_j] = True

                # If it's on, save the time and cont in on_pad_released
                elif seq_pad_state[idx_i][idx_j] == True:
                    self.pads_press_time[idx_n] = time.time()
                    #TODO: call func to show lock here
                # Set the oct values
                for x in range(8):
                    seq.set_state([TRACK_NAMES_METRO[5]], idx_j*8 + x, 7- idx_i)
            except Exception as e:
                print("Exception in on_pad_pressed, plocks", e)
        else:
            # If a pad is off, turn it on
            if seq_pad_state[idx_i][idx_j] == False:
                # Turn off all other pads in the column
                for x in range(8):
                    seq_pad_state[x][idx_j] = False
                    seq.set_state([TRACK_NAMES_METRO[4]], idx_j*8 + x, 7- idx_i)
                seq_pad_state[idx_i][idx_j] = True

            # If it's on, save the time and cont in on_pad_released
            elif seq_pad_state[idx_i][idx_j] == True:
                self.pads_press_time[idx_n] = time.time()
                #TODO: call func to show lock here
        # self.update_pads()
        self.app.pads_need_update = True
        self.app.osc_mode.update_buttons()

    def on_pad_released(self, pad_n, pad_ij, velocity):
        # A pad that set a track's length isn't a step: nothing to release
        if pad_n - 36 in self.length_pads_held:
            self.length_pads_held = self.length_pads_held - {pad_n - 36}
            return
        pad_state = self.metro_seq_pad_state[
            self.get_current_instrument_short_name_helper()
        ]
        seq_pad_state = pad_state[self.selected_track]
        idx_i = pad_ij[0]
        idx_j = pad_ij[1]
        idx_n = pad_n - 36
        epoch_time = time.time()
        press_time = epoch_time - self.pads_press_time[idx_n]
        seq = self.instrument_sequencers[self.get_current_instrument_short_name_helper()]
        # Not there if the mode was switched while the pad was down (that clears
        # the held steps); removing it then raised and skipped the rest.
        if idx_j in self.app.steps_held:
            self.app.steps_held.remove(idx_j)
        if idx_n in self.steps_held:
            self.steps_held.remove(idx_n)
        self.update_delete_button()

        self.disable_controls = len(self.app.steps_held) != 0
        if self.selected_track == TRACK_NAMES_METRO[0] or self.selected_track == TRACK_NAMES_METRO[1] or self.selected_track == TRACK_NAMES_METRO[2] or self.selected_track == TRACK_NAMES_METRO[5]:
            pass

        elif self.selected_track == TRACK_NAMES_METRO[3]:
            # Short Press - turn the pad off, reset the timer
            if (
                press_time <= self.pad_quick_press_time
                and self.pads_press_time[idx_n] != False
            ):
                seq_pad_state[idx_i][idx_j] = "Off"
                self.pads_press_time[idx_n] = False
                
                # sets pad state
                for idx_i, i in enumerate(seq_pad_state):
                    for idx_j, j in enumerate(i):
                        seq.set_state([TRACK_NAMES_METRO[3]], idx_j*8 + 7 - idx_i, j)

            # Long Press - keep the pad on, trigger a lock preview
            elif press_time > self.pad_quick_press_time:
                pass
                # seq.set_state(self.selected_track, idx, False

        elif self.selected_track == TRACK_NAMES_METRO[4]:
            # Short press - turn pad off, reset timer
            if (
                press_time <= self.pad_quick_press_time
                and self.pads_press_time[idx_n] != False
            ):
                # The skips need to be able to turn on and off,
                # But for probablility this would not makes sense
                self.pads_press_time[idx_n] = False
                if idx_i == 7:
                    seq_pad_state[idx_i][idx_j] = False
                    seq.set_state([TRACK_NAMES_METRO[4]], idx_j*8 + 7- idx_i,False)
                else:
                    pass
            # Long Press - keep the pad on, trigger a lock preview
            # TODO: trigger a lock preview here
            elif press_time > self.pad_quick_press_time:
                pass
                # seq.set_state(self.selected_track, idx, False

        
        else:
            # Short press - turn pad off, reset timer
            if (
                press_time <= self.pad_quick_press_time
                and self.pads_press_time[idx_n] != False
            ):
                seq_pad_state[idx_i][idx_j] = False
                self.pads_press_time[idx_n] = False

            # Long Press - keep the pad on, trigger a lock preview
            elif press_time > self.pad_quick_press_time:
                pass
                # seq.set_state(self.selected_track, idx, False
        self.app.osc_mode.update_buttons()
        self.app.pads_need_update = True
    def update_buttons(self):
        super().update_buttons()
        # The page buttons show the current instrument's mutes
        self.active_track_button_on()

    def update_modulation_wheel_mode_button(self):
        # Shift isn't the touchstrip toggle here: it ties steps on the gate layer
        self.update_shift_button()

    def update_shift_button(self):
        """Shift: white on the pages where it does something with the pads (it
        ties steps on the gate layer and sets the track's length on the others);
        dimly lit otherwise (Shift + Master is the master volume)."""
        shift_pages = (TRACK_NAMES_METRO[3],) + LENGTH_TRACKS
        color = definitions.WHITE if self.selected_track in shift_pages else definitions.OFF_BTN_COLOR
        self.push.buttons.set_button_color(push2_constants.BUTTON_SHIFT, color)

    def update_accent_button(self):
        # Passing because we need to make this inherited func inert
        pass

    def on_button_pressed(self, button_name):
        seq = self.instrument_sequencers[
            self.get_current_instrument_short_name_helper()
        ]
        if button_name in track_button_names and getattr(self, "button_tie_pressed", False):
            # Shift + a page button: mute or unmute that track, staying on this page
            self.toggle_track_mute(TRACK_NAMES_METRO[track_button_names.index(button_name)])

        elif button_name in track_button_names:
            idx = track_button_names.index(button_name)
            self.selected_track = TRACK_NAMES_METRO[idx]
            try:
                self.all_track_buttons_off()
            except Exception as e:
                print(e)
            self.active_track_button_on()
            self.app.buttons_need_update = True
            self.app.pads_need_update = True
            if button_name == push2_constants.BUTTON_1_16:
                self.push.buttons.set_button_color(push2_constants.BUTTON_SELECT, definitions.WHITE)
            else:
                self.push.buttons.set_button_color(push2_constants.BUTTON_SELECT, definitions.BLACK)
            self.update_shift_button()

        elif button_name == push2_constants.BUTTON_1_8:
            self.button_1_8_pressed = True

        elif button_name == push2_constants.BUTTON_SHIFT:
            self.button_tie_pressed = True

        elif button_name == push2_constants.BUTTON_SELECT:
            self.button_gate_stack = True

        elif (
            button_name == push2_constants.BUTTON_OCTAVE_UP
            or button_name == push2_constants.BUTTON_OCTAVE_DOWN
        ):
            # Don't react to octave up/down buttons as these are not used in rhythm mode
            
            seq = self.instrument_sequencers[self.get_current_instrument_short_name_helper()]
            pass
        elif button_name == push2_constants.BUTTON_DELETE:
            if len(self.steps_held) != 0:
                for step in self.steps_held:
                    seq.clear_all_locks_for_step(step%8)
        elif button_name == push2_constants.BUTTON_PLAY:
            
            if self.sequencer_is_playing == False:
                self.start_timeline()
                self.sequencer_is_playing = True

            elif self.sequencer_is_playing == True:
                self.stop_timeline()
                self.sequencer_is_playing = False
        elif button_name == push2_constants.BUTTON_SCALE:
            # self.disable_controls = True if self.show_scale_menu == False else False
            # self.show_scale_menu = True if self.show_scale_menu == False else False
            try:
                if self.show_scale_menu == False:
                    self.disable_controls = True
                    self.show_scale_menu = True
                    self.push.buttons.set_button_color(push2_constants.BUTTON_SCALE, definitions.WHITE, animation=definitions.DEFAULT_ANIMATION)
                
                else: 
                    self.disable_controls = False
                    self.show_scale_menu = False
                    self.push.buttons.set_button_color(push2_constants.BUTTON_SCALE, definitions.GRAY_DARK)
            except Exception as e:
                print("Error in on_button_pressed, metro", e)
        else:
            # For the other buttons, refer to the base class
            super().on_button_pressed(button_name)
            
    def on_button_released(self, button_name):
        if button_name == push2_constants.BUTTON_1_8:
            self.button_1_8_pressed = False

        elif button_name == push2_constants.BUTTON_SHIFT:
            self.button_tie_pressed = False

        elif button_name == push2_constants.BUTTON_SELECT:
            self.button_gate_stack = False
        else:
            super().on_button_released(button_name)

    def on_encoder_rotated(self, encoder_name, increment):
        try:
            if encoder_name == push2_constants.ENCODER_SWING_ENCODER:
                return
            if encoder_name == push2_constants.ENCODER_TEMPO_ENCODER:
                return
            if encoder_name == push2_constants.ENCODER_MASTER_ENCODER:
                return
            encoder_idx = [
                push2_python.constants.ENCODER_TRACK1_ENCODER,
                push2_python.constants.ENCODER_TRACK2_ENCODER,
                push2_python.constants.ENCODER_TRACK3_ENCODER,
                push2_python.constants.ENCODER_TRACK4_ENCODER,
                push2_python.constants.ENCODER_TRACK5_ENCODER,
                push2_python.constants.ENCODER_TRACK6_ENCODER,
                push2_python.constants.ENCODER_TRACK7_ENCODER,
                push2_python.constants.ENCODER_TRACK8_ENCODER,
            ].index(encoder_name)
            # Check for state of pads here, if pads are being touched, set lock
            seq = self.instrument_sequencers[
                self.get_current_instrument_short_name_helper()
            ]
            self.encoder_incr_since_held[encoder_idx] = True
            try:
                if len(self.app.steps_held) != 0:
                    device = None
                    
                    for mode in self.app.active_modes:
                        # TODO: We will need to modify this code to make locks work with other devices
                        # TODO: make active page offset the encoder by 8
                        device = self.app.osc_mode.get_current_instrument_device()

                    # The same step the display shows and a tap clears (it was
                    # self.steps_held[0], which could be a different pad).
                    idx = self.held_lock_step()
                    page_offset = int(device.page) * 8
                    # The control under the encoder on the page shown: device.controls
                    # is the flat list, which a switch's group or an earlier page
                    # shifts away from the encoders (#67, undone by #68).
                    visible_controls = device.get_visible_controls()
                    if encoder_idx >= len(visible_controls):
                        return
                    control = visible_controls[encoder_idx]
                    if not hasattr(control, "value"):
                        return                                  # a spacer
                    if hasattr(control, "groups"):
                        min, max = 0, len(control.groups) - 1
                    elif hasattr(control, "items"):
                        min, max = 0, len(control.items)
                    else:
                        min, max = control.min, control.max
                    lock_value = seq.get_lock_state(idx, encoder_idx + page_offset)
                    if lock_value is None:
                        lock_value = control.value              # start from the sound's value
                    # Move on the first click too: it used to only copy the value,
                    # so the first turn of a new lock did nothing you could hear.
                    incr = increment * (max - min) / 100
                    value = lock_value + incr if min <= lock_value + incr <= max else lock_value
                    seq.set_lock_state(idx, encoder_idx + page_offset, value)
                    return
                if self.show_scale_menu == True:
                    
                    # Update scale menu controls
                    if encoder_idx == 6 or encoder_idx == 7:
                        for instrument_name in self.instrument_scale_edit_controls:
                            current_instrument_name = self.get_current_instrument_short_name_helper()
                            controls = self.instrument_scale_edit_controls[instrument_name]
                            control = controls[encoder_idx]
                            current_control = self.instrument_scale_edit_controls[instrument_name][encoder_idx]
                            min = control.min if hasattr(control, "min") else 0
                            max = control.max if hasattr(control, "max") else len(control.items) - 1
                            range = max - min
                            incr = increment * range / 100
                            if min < control.value + incr < max:
                                control.value = current_control.value + incr
                            if min >= (control.value + incr):
                                control.value = min
                            if max < (control.value + incr):
                                control.value = max

                    
                    
                    else:
                        instrument_name = self.get_current_instrument_short_name_helper()
                        controls = self.instrument_scale_edit_controls[instrument_name]
                        control = controls[encoder_idx]
                        control_final = control
                        min = control.min if hasattr(control, "min") else 0
                        max = control.max if hasattr(control, "max") else len(control.items) - 0.1
                        range = max - min
               
                        # if control.name == "Menu":
                            # x = control.get_active_menu_item()
               
                        incr = increment * range / 100
                        if min < control.value + incr < max:
                            control.value = control.value + incr
                        if min >= (control.value + incr):
                            control.value = min
                        if max < (control.value + incr):
                            control.value = max

                    self.scale_state_dirty = True  # autosaved by the app loop
                    self.update_pads()
                # elif len(self.app.steps_held) == 0 and self.show_scale_menu == False:
                #     current_device = self.app.instrument_selection_mode.get_current_instrument_device()
                #     current_device.on_encoder_rotated(encoder_name, increment)
            except Exception as e:
                print(e)
                traceback.print_exc()

        except Exception as e:
            traceback.print_exc()
            
    def on_encoder_touched(self, encoder_name):
        try:
            encoder_idx = [
                push2_python.constants.ENCODER_TRACK1_ENCODER,
                push2_python.constants.ENCODER_TRACK2_ENCODER,
                push2_python.constants.ENCODER_TRACK3_ENCODER,
                push2_python.constants.ENCODER_TRACK4_ENCODER,
                push2_python.constants.ENCODER_TRACK5_ENCODER,
                push2_python.constants.ENCODER_TRACK6_ENCODER,
                push2_python.constants.ENCODER_TRACK7_ENCODER,
                push2_python.constants.ENCODER_TRACK8_ENCODER,
            ].index(encoder_name)
            self.encoders_held[encoder_idx] = time.time_ns()
        except ValueError:
            pass
            
    def on_encoder_released(self, encoder_name):
        try:
            encoder_idx = [
                push2_python.constants.ENCODER_TRACK1_ENCODER,
                push2_python.constants.ENCODER_TRACK2_ENCODER,
                push2_python.constants.ENCODER_TRACK3_ENCODER,
                push2_python.constants.ENCODER_TRACK4_ENCODER,
                push2_python.constants.ENCODER_TRACK5_ENCODER,
                push2_python.constants.ENCODER_TRACK6_ENCODER,
                push2_python.constants.ENCODER_TRACK7_ENCODER,
                push2_python.constants.ENCODER_TRACK8_ENCODER,
            ].index(encoder_name)
            if time.time_ns() - self.encoders_held[encoder_idx] < self.encoder_short_press_time:
                if len(self.app.steps_held) != 0 and self.encoder_incr_since_held[encoder_idx] != True:
                    for step in self.app.steps_held:
                        seq = self.instrument_sequencers[
                            self.get_current_instrument_short_name_helper()
                        ]

                        device = self.app.osc_mode.get_current_instrument_device()
                        seq.set_lock_state(step, encoder_idx + device.page*8, None)
                        self.encoders_held[encoder_idx] = False
            
            self.encoder_incr_since_held[encoder_idx] = False
        except ValueError:
            pass

