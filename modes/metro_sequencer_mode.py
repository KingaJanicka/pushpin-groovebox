import definitions
from controllers import push2_constants
import push2_python
from sequencer.sequencer_metro import Gate, SequencerMetro, LENGTH_TRACKS, MAX_PAGES, STAGES, STEPS_PER_PAGE, STEPS_PER_STAGE
from sequencer.sequencer_params import DEFAULT_TIMING, INF_STEPS
from utilities.atomic_json import write_json_atomic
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


# The note the bottom-left pad sends; pad_n - FIRST_PAD_NOTE is the pad's index
FIRST_PAD_NOTE = 36

# Gate and mutes/skips have a pad per step; every other track holds one value
# per stage (pad column)
STEP_TRACKS = (TRACK_NAMES_METRO[3], TRACK_NAMES_METRO[4])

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

def _step_items(first, last):
    """``first`` to ``last`` steps, then INF (never reset)."""
    return [
        {"$type": "menu-item", "label": label, "onselect": {"$type": "message", "address": "/", "value": n}}
        for n, label in [(n, str(n)) for n in range(first, last + 1)] + [(INF_STEPS, "INF")]
    ]


# Main Steps. scale_menu_metro.json has positions in this list, so it still
# starts at 2 and ends at 64.
_STEP_ITEMS = _step_items(2, 64)
# Seq Steps: up to four pages with all 8 pulses on every stage
MAX_SEQ_STEPS = STEPS_PER_PAGE * MAX_PAGES
_SEQ_STEP_ITEMS = _step_items(2, MAX_SEQ_STEPS)

_MAIN_RESET_ITEMS = [
    {"$type": "menu-item", "label": label, "onselect": {"$type": "message", "address": "/", "value": value}}
    for value, label in enumerate(("Off", "On"))
]
_PAGES_ITEMS = [
    {"$type": "menu-item", "label": str(n), "onselect": {"$type": "message", "address": "/", "value": n}}
    for n in range(1, MAX_PAGES + 1)
]
CLICKS_PER_ITEM = 4             # encoder clicks from one of Pages' or Main Reset's items to the next

# The SCALE page's controls that are the clip's own, by position, and their
# names in SequencerMetro.timing. The rest are the track's, or every track's.
CLIP_TIMING_CONTROLS = {2: "pages", 3: "seq_time_scale", 4: "seq_steps", 5: "main_reset"}
# Main Time Scale and Main Steps, the same on every track
MAIN_CLOCK_CONTROLS = (6, 7)
# Where scale_menu_metro.json has a track's Seq Time Scale and Seq Steps from
# before they were saved in its clips: what a clip without its own plays at.
SAVED_TRACK_TIMING = {4: "seq_time_scale", 5: "seq_steps"}

# Choosing the page the pads show, the cross of buttons read clockwise from the
# left: pages 1 to 4
PAGE_BUTTONS = [
    push2_python.constants.BUTTON_PAGE_LEFT,
    push2_python.constants.BUTTON_OCTAVE_UP,
    push2_python.constants.BUTTON_PAGE_RIGHT,
    push2_python.constants.BUTTON_OCTAVE_DOWN,
]
# With Shift, the two that move the shown page's steps a stage, and which way
SHIFT_PAGE_BUTTONS = {
    push2_python.constants.BUTTON_PAGE_LEFT: -1,
    push2_python.constants.BUTTON_PAGE_RIGHT: 1,
}

# Encoder clicks to one item of the SCALE page's lists. Never less than one: a
# click that moved further would leave values no turn stops on.
SEQ_STEPS_PER_CLICK = 2         # accelerated: 1/4 of a step when slow, up to 1
MAIN_STEPS_PER_CLICK = 1 / 2
TIME_SCALES_PER_CLICK = 1 / 3

# What a new track's SCALE page starts on. scale_menu_metro.json, which a fresh
# image starts with, has the same for every track.
DEFAULT_GATE_LEN = 0.5
DEFAULT_TIME_SCALE = DEFAULT_TIMING["seq_time_scale"]      # Main Time Scale's too
DEFAULT_STEPS = DEFAULT_TIMING["seq_steps"]                # Main Steps' too


def _item_position(items, value):
    """Where in a menu's ``items`` the one that means ``value`` is."""
    return next(i for i, item in enumerate(items) if item["onselect"]["value"] == value)


def _make_track_controls(color_func):
    """Build the 8 scale-edit controls for one instrument/track.

    Index map (relied upon by refresh_sequencer_params):
      0 = Gate Len (OSCControl range 0-1)
      1 = spacer
      2 = Pages (menu, 1-4)
      3 = Seq Time Scale (menu, 1-32)
      4 = Seq Steps     (menu, 2-256 steps or INF)
      5 = Main Reset    (menu, off or on)
      6 = Main Time Scale (menu, 1-32)
      7 = Main Steps    (menu, 2-64 steps or INF)
    """
    gate_len = OSCControl(
        {"$type": "control-range", "label": "Gate Len", "address": "/", "min": 0, "max": 1},
        color_func, None,
    )
    pages = OSCControlMenu(
        {"$type": "control-menu", "menu_label": "Pages", "items": _PAGES_ITEMS, "step": 1 / CLICKS_PER_ITEM},
        color_func, None,
    )
    seq_time_scale = OSCControlMenu(
        {"$type": "control-menu", "menu_label": "Seq Time Scale", "items": _SCALE_ITEMS,
         "step": TIME_SCALES_PER_CLICK},
        color_func, None,
    )
    seq_steps = OSCControlMenu(
        {"$type": "control-menu", "menu_label": "Seq Steps", "items": _SEQ_STEP_ITEMS,
         "step": SEQ_STEPS_PER_CLICK, "accelerate": True},
        color_func, None,
    )
    main_reset = OSCControlMenu(
        {"$type": "control-menu", "menu_label": "Main Reset", "items": _MAIN_RESET_ITEMS,
         "step": 1 / CLICKS_PER_ITEM},
        color_func, None,
    )
    main_time_scale = OSCControlMenu(
        {"$type": "control-menu", "menu_label": "Main Time Scale", "items": _SCALE_ITEMS,
         "step": TIME_SCALES_PER_CLICK},
        color_func, None,
    )
    main_steps = OSCControlMenu(
        {"$type": "control-menu", "menu_label": "Main Steps", "items": _STEP_ITEMS,
         "step": MAIN_STEPS_PER_CLICK},
        color_func, None,
    )

    gate_len.value = DEFAULT_GATE_LEN
    for menu in (seq_time_scale, main_time_scale):
        menu.value = _item_position(_SCALE_ITEMS, DEFAULT_TIME_SCALE)
    seq_steps.value = _item_position(_SEQ_STEP_ITEMS, DEFAULT_STEPS)
    main_steps.value = _item_position(_STEP_ITEMS, DEFAULT_STEPS)
    main_reset.value = _item_position(_MAIN_RESET_ITEMS, int(DEFAULT_TIMING["main_reset"]))

    return [gate_len, ControlSpacer(), pages,
            seq_time_scale, seq_steps, main_reset, main_time_scale, main_steps]


def _menu_value(control, default):
    """What a SCALE page menu is on."""
    item = control.get_active_menu_item()
    return int(item.value) if item is not None and item.value is not None else default


def _clip_timing(controls):
    """The SCALE page's clip settings, as a clip keeps them (DEFAULT_TIMING)."""
    timing = {name: _menu_value(controls[idx], DEFAULT_TIMING[name]) for idx, name in CLIP_TIMING_CONTROLS.items()}
    timing["main_reset"] = bool(timing["main_reset"])
    return timing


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
    encoder_short_press_ns = 400_000_000      # 0.4 s: shorter is a tap
    major_scale = [0, 2, 4, 5, 7, 9, 11, 12]
    scale_menu_filename = "scale_menu_metro.json"
    # SCALE page changed since it was last saved; when it was last autosaved
    scale_state_dirty = False
    _scale_autosave_at = 0.0
    # Tracks whose clip's timing changed since (saved with their clip)
    clip_timing_dirty = frozenset()
    # {track: the page of its clip the pads show, from 0} (none: the first).
    # Immutable: replaced, never changed in place.
    shown_pages: dict = {}
    # {track: {position in scale_menu_metro.json: value}}, see SAVED_TRACK_TIMING
    saved_track_timing = {}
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
        self.saved_track_timing = {}
        self.shown_pages = {}
        self.clip_timing_dirty = frozenset()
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
                seq_time_scale=_menu_value(controls[3], 1),
                pattern_len=_menu_value(controls[4], 16),
                main_reset=bool(_menu_value(controls[5], 1)),
                clip_loads=seq.clip_loads,
                main_seq_time_scale=_menu_value(controls[6], 1),
                main_pattern_len=_menu_value(controls[7], 64),
            )

    def update_pads_to_seq_state(self, instrument_short_name=None):
        """Rebuild the pad states from the sequence: every track's, or only
        ``instrument_short_name``'s. The pads are drawn once, by the main loop
        (pads_need_update); drawing them here for each track sent the whole
        grid to the Push 8 times a call."""
        names = (
            [instrument_short_name] if instrument_short_name is not None
            else self.get_all_distinct_instrument_short_names_helper()
        )
        for instrument_short_name in names:
            seq = self.instrument_sequencers[instrument_short_name]
            pad_states = self.metro_seq_pad_state[instrument_short_name]
            start = self.shown_page(instrument_short_name) * STEPS_PER_PAGE
            for track_name in TRACK_NAMES_METRO:
                values = (seq.get_track_by_name(track_name) or [])[start:start + STEPS_PER_PAGE]
                pad_state = pad_states.get(track_name)
                if not values or pad_state is None:
                    continue
                if track_name in STEP_TRACKS:
                    for step, value in enumerate(values):
                        pad_state[7 - step % 8][step // 8] = value
                else:
                    for column in range(8):
                        lit = self.pad_rows_for_value(track_name, values[column * 8])
                        for row in range(8):
                            pad_state[row][column] = row in lit

        self.app.pads_need_update = True
    
    def shown_page(self, instrument_short_name):
        """The page of the track's clip the pads show, from 0: the last one
        chosen, or the clip's last page if it has fewer."""
        pages = self.instrument_sequencers[instrument_short_name].pages
        return min(self.shown_pages.get(instrument_short_name, 0), pages - 1)

    def choose_page(self, page):
        """Show page ``page`` (from 0) of the current track's clip on the pads."""
        name = self.get_current_instrument_short_name_helper()
        pages = self.instrument_sequencers[name].pages
        if self.steps_held:
            return                  # (the held step's page stays, to lock it and let it go)
        if page >= pages:
            count = "1 page" if pages == 1 else f"{pages} pages"
            self.app.add_display_notification(f"This clip has {count}: add more with SCALE")
            return
        self.shown_pages = {**self.shown_pages, name: page}
        # After the pads already pressed on the page before (async_pad_pressed)
        self.app.queue.append(self.async_show_page(name))
        self.update_page_buttons()
        self.app.add_display_notification(f"Page {page + 1} of {pages}")

    def shift_page(self, direction):
        """Shift + Page Left / Right: move the shown page's steps, on every layer,
        a stage over. The p-locks play on the gate layer's stages, so they go
        along only from there."""
        if self.steps_held:
            return                  # (the held step would move from under its pad)
        name = self.get_current_instrument_short_name_helper()
        # After the pads already pressed, as choose_page
        self.app.queue.append(self.async_shift_page(name, self.shown_page(name), direction,
                                                    with_locks=self.selected_track == TRACK_NAMES_METRO[3]))
        self.app.add_display_notification(f"Page moved {'right' if direction > 0 else 'left'}")

    async def async_shift_page(self, instrument_short_name, page, direction, with_locks):
        self.instrument_sequencers[instrument_short_name].shift_page(page, direction, with_locks)
        self.update_pads_to_seq_state(instrument_short_name)

    async def async_show_page(self, instrument_short_name):
        self.update_pads_to_seq_state(instrument_short_name)

    def update_page_buttons(self):
        """The page shown lit white, the clip's other pages dim; all dark on a
        clip with one page. While Shift is held Page Left and Right are lit: they
        move the page's steps."""
        name = self.get_current_instrument_short_name_helper()
        pages, shown = self.instrument_sequencers[name].pages, self.shown_page(name)
        for page, button in enumerate(PAGE_BUTTONS):
            color = definitions.BLACK
            if pages > 1 and page < pages:
                color = definitions.WHITE if page == shown else definitions.OFF_BTN_COLOR
            if button in SHIFT_PAGE_BUTTONS and getattr(self, "button_tie_pressed", False):
                color = definitions.WHITE
            self.push.buttons.set_button_color(button, color)

    def clip_time_scale(self, instrument_short_name):
        """Seq Time Scale of the clip the track is on."""
        return _menu_value(self.instrument_scale_edit_controls[instrument_short_name][3], 1)

    def current_clip(self, instrument_short_name):
        """The clip the track is playing (the last pad pressed in its column on
        the clip page); 0 until one is picked."""
        try:
            pressed = self.app.clip_selection_mode.last_pad_in_column_pressed
            return int(pressed[instrument_short_name][0])
        except (AttributeError, KeyError, IndexError, TypeError, ValueError):
            return 0

    def load_state(self):
        # (first: a clip saved without a timing takes its track's from it)
        self.load_scale_state()
        # Each track's sequence, from the clip it's on
        for (
            instrument_short_name
        ) in self.get_all_distinct_instrument_short_names_helper():
            self.instrument_sequencers[instrument_short_name].load_state(
                clip=self.current_clip(instrument_short_name)
            )

    def show_clip_timing(self, instrument_short_name):
        """Put the timing of the clip a track just loaded on its SCALE page. A
        clip saved before clips had one gets what its track was on."""
        controls = self.instrument_scale_edit_controls.get(instrument_short_name)
        if not controls:
            return
        seq = self.instrument_sequencers[instrument_short_name]
        timing = seq.timing
        if timing is None:
            timing = {}
            for position, value in self.saved_track_timing.get(instrument_short_name, {}).items():
                name = SAVED_TRACK_TIMING[position]
                items = _SCALE_ITEMS if name == "seq_time_scale" else _STEP_ITEMS
                timing[name] = items[min(max(int(value), 0), len(items) - 1)]["onselect"]["value"]
        for idx, name in CLIP_TIMING_CONTROLS.items():
            menu = controls[idx]
            values = [item.value for item in menu.items]
            value = timing.get(name, DEFAULT_TIMING[name])
            menu.value = values.index(value if value in values else DEFAULT_TIMING[name])
        seq.timing = _clip_timing(controls)

    def load_scale_state(self):
        """The SCALE page's settings that aren't a clip's: Gate Len and the
        main clock's. A track missing from the file keeps its defaults; the
        others still load."""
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
            for idx, (control, value) in enumerate(zip(controls, saved)):
                if isinstance(control, ControlSpacer) or idx in CLIP_TIMING_CONTROLS or value is None:
                    continue
                control.value = value
            self.saved_track_timing = {**self.saved_track_timing, instrument_short_name: {
                idx: saved[idx] for idx in SAVED_TRACK_TIMING
                if idx < len(saved) and isinstance(saved[idx], (int, float))
            }}
        self.scale_state_dirty = False

    def get_scale_state(self):
        """Each track's SCALE page values, by control position (None for spacers
        and the clip's own), with the timing its older clips play at where the
        file always had it."""
        state = {}
        for instrument_short_name, controls in self.instrument_scale_edit_controls.items():
            state[instrument_short_name] = values = [
                None if isinstance(control, ControlSpacer) or idx in CLIP_TIMING_CONTROLS else control.value
                for idx, control in enumerate(controls)
            ]
            for idx, value in self.saved_track_timing.get(instrument_short_name, {}).items():
                values[idx] = value
        return state

    def save_scale_state(self):
        try:
            write_json_atomic(self.scale_menu_filename, self.get_scale_state())
            self.scale_state_dirty = False
        except (OSError, TypeError, ValueError) as e:
            log.warning("could not save %s: %s", self.scale_menu_filename, e)

    def autosave_scale_state(self, now=None):
        """Save the SCALE page when it changed (at most every
        SCALE_AUTOSAVE_SECONDS), and the clips whose timing did."""
        if not self.scale_state_dirty and not self.clip_timing_dirty:
            return
        now = time.monotonic() if now is None else now
        if now - self._scale_autosave_at < SCALE_AUTOSAVE_SECONDS:
            return
        self._scale_autosave_at = now
        if self.scale_state_dirty:
            self.save_scale_state()
        changed, self.clip_timing_dirty = self.clip_timing_dirty, frozenset()
        for name in changed:
            self.instrument_sequencers[name].save_state(clip=self.current_clip(name))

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

    def toggle_playback(self):
        """PLAY, on whichever page: start the sequencer, or stop it."""
        if self.sequencer_is_playing:
            self.stop_timeline()
            self.sequencer_is_playing = False
            self.app.live_record.finish()
        else:
            self.start_timeline()
            self.sequencer_is_playing = True

    def activate(self):
        self.disable_controls = False
        self.draw_pads = True
        self.app.steps_held = []
        self.steps_held = []
        self.active_track_button_on()
        self.push.buttons.set_button_color(push2_constants.BUTTON_SCALE, definitions.GRAY_DARK)
        self.update_shift_button()
        self.update_delete_button()
        self.update_page_buttons()

    def deactivate(self):
        self.app.steps_held = []
        self.steps_held = []
        self.show_scale_menu = False
        self.draw_pads = False
        self.disable_controls = False
        self.all_track_buttons_off()
        self.push.buttons.set_button_color(push2_constants.BUTTON_SCALE, definitions.GRAY_DARK)
        self.push.buttons.set_button_color(push2_constants.BUTTON_SHIFT, definitions.OFF_BTN_COLOR)
        for button in PAGE_BUTTONS:
            self.push.buttons.set_button_color(button, definitions.BLACK)
        self.update_delete_button()

    def set_scale_menu(self, shown):
        """Show the SCALE page over the devices, or close it (MainControlsMode
        has the button, which opens it from any page)."""
        self.disable_controls = shown
        self.show_scale_menu = shown
        if shown:
            self.push.buttons.set_button_color(
                push2_constants.BUTTON_SCALE, definitions.WHITE, animation=definitions.DEFAULT_ANIMATION)
        else:
            self.push.buttons.set_button_color(push2_constants.BUTTON_SCALE, definitions.GRAY_DARK)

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
        return self._tracks_active_for(self.get_current_instrument_short_name_helper())

    def _tracks_active_for(self, instrument_short_name):
        tracks_active = self.app.mute_mode.tracks_active
        if instrument_short_name not in tracks_active:
            tracks_active[instrument_short_name] = {name: True for name in TRACK_NAMES_METRO}
        return tracks_active[instrument_short_name]

    def gate_is_muted(self, instrument_short_name):
        """Whether the track's gate is muted (it plays no notes)."""
        tracks_active = self.app.mute_mode.tracks_active.get(instrument_short_name) or {}
        return tracks_active.get(TRACK_NAMES_METRO[3], True) is False

    def toggle_gate_mute(self, instrument_short_name):
        """Shift + a track button: mute that track's gate, so it plays no
        notes, or unmute it, without going to the Mute page."""
        tracks_active = self._tracks_active_for(instrument_short_name)
        gate = TRACK_NAMES_METRO[3]
        tracks_active[gate] = not tracks_active.get(gate, True)
        state = "playing" if tracks_active[gate] else "muted"
        self.app.add_display_notification(f"{definitions.track_label(instrument_short_name)}: {state}")
        self.app.buttons_need_update = True
        self.app.pads_need_update = True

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
        # The keyboard's octave buttons choose a page here
        self.update_page_buttons()

    def sequencer_on_tick(self, instrument_name, length):
        # if seq is active
        
        if self.app.is_mode_active(self.app.metro_sequencer_mode):
            self.update_pads()
        if self.get_current_instrument_short_name_helper() == instrument_name:
            self.playhead = self.instrument_sequencers[instrument_name].playhead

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
                seq = self.instrument_sequencers[instrument_name]
                first_stage = self.shown_page(instrument_name) * STAGES
                stages = seq.pages * STAGES

                gate_idx = seq.step_index
                # (stages count from the shown page's first: off the pads when
                # another page is playing)
                gate_idx_x = gate_idx // STEPS_PER_STAGE - first_stage
                gate_idx_y = 7 - gate_idx % 8    
                # The column the selected track is playing: its own when it's
                # shorter than the gate track. Columns past its length are dim.
                track_len = stages
                if self.selected_track in LENGTH_TRACKS:
                    track_len = seq.get_track_length(self.selected_track)
                    gate_idx_x = seq.track_stage(self.selected_track) - first_stage
                
                for i, value in enumerate(seq_pad_state):
                    # Gets the entire row
                    for j, value in enumerate(value):
                        idx = i * 8 + j
                        lock_index = (first_stage + j) * STEPS_PER_STAGE + 7-i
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
                                    SHORT_LAYER_LOCK_COLOR if track_len < stages
                                    else definitions.WHITE
                                )
                                pad_animations[idx] = (
                                    LOCKED_STEP_ANIMATION,
                                    TRACK_COLORS[self.selected_track],
                                )
                                lock_colors[idx] = button_colors[idx]

                        if self.selected_track != TRACK_NAMES_METRO[3] and (idx % 8) == gate_idx_x:
                            button_colors[idx] = definitions.PINK
                        
                        if seq_pad_state[i][j] == Gate.OFF:
                            button_colors[idx] = definitions.OFF_BTN_COLOR

                        if seq_pad_state[i][j] == Gate.TIE:
                            button_colors[idx] = definitions.GREEN_RGB

                        if seq_pad_state[i][j] is Gate.NONE:
                            button_colors[idx] = definitions.BLACK

                        if first_stage + j >= track_len:
                            # Past the track's length: not played
                            button_colors[idx] = (
                                definitions.GRAY_DARK
                                if seq_pad_state[i][j] is Gate.ON
                                else definitions.BLACK
                            )
                        
                if self.selected_track == TRACK_NAMES_METRO[3] and 0 <= gate_idx_x < STAGES:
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

                log.warning(f"{exception_message} {exception_type} {filename}, Line {exception_traceback.tb_lineno}")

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
            self.length_pads_held = self.length_pads_held | {pad_n - FIRST_PAD_NOTE}
            self.app.queue.append(
                self.async_set_track_length(self.selected_track, self.held_stage(pad_ij[1]) + 1)
            )
            return
        # Note the held step now, not in the queued task: the release arrives on
        # this thread straight away, and a quick tap could otherwise be released
        # before its press ran. Its step then stayed "held" for good, and every
        # later p-lock went to that step instead of the one under the finger.
        idx_n = pad_n - FIRST_PAD_NOTE
        self.steps_held.append(idx_n)
        self.app.steps_held.append(self.held_stage(self.index_to_pad_ij(idx_n)[1]))
        self.disable_controls = True
        self.update_delete_button()
        # The step edit runs on the main loop. It gets what it needs as it is
        # now (when the pad went down, which pads were held): by the time it
        # runs the release may already have been noted.
        self.app.queue.append(self.async_pad_pressed(
            pad_n=pad_n, pressed_at=time.time(), held=list(self.steps_held),
            page=self.shown_page(self.get_current_instrument_short_name_helper())))

    def held_stage(self, column):
        """The stage, counted from the clip's first page, a pad column is now."""
        return self.shown_page(self.get_current_instrument_short_name_helper()) * STAGES + column

    async def async_set_track_length(self, track_name, length):
        self.set_track_length(track_name, length)

    def pad_rows_for_value(self, track_name, value):
        """The pad rows (0 at the top) lit in a stage's column for its value
        on a one-value-per-stage track: the row ``value`` up from the bottom;
        a pitch's pad (or the two its sharp sits between). None for a value
        no pad shows."""
        if track_name == TRACK_NAMES_METRO[0]:
            return self.pad_rows_for_pitch(value)
        return [7 - int(value)] if value in range(8) else []

    def pad_rows_for_pitch(self, pitch):
        """The pads pitch_for_pad_rows() lights for ``pitch``."""
        if pitch in self.major_scale:
            return [7 - self.major_scale.index(pitch)]
        if pitch is not None and pitch - 1 in self.major_scale[:-1]:
            lower = self.major_scale.index(pitch - 1)
            return [6 - lower, 7 - lower]
        return []

    def _press_value_pad(self, seq, seq_pad_state, idx_i, idx_j, idx_n, pressed_at, start=0):
        """A pad on a page with one value per stage (octave, velocity, lock
        scale, the aux tracks): it becomes the column's only lit pad, and its
        row from the bottom the value of every step in the stage (``start``: its
        page's first step)."""
        try:
            if seq_pad_state[idx_i][idx_j] == False:
                for x in range(8):
                    seq_pad_state[x][idx_j] = False
                seq_pad_state[idx_i][idx_j] = True
            elif seq_pad_state[idx_i][idx_j] == True:
                # On already: a quick release turns nothing off here, a long
                # press is held for p-locks
                self.pads_press_time[idx_n] = pressed_at
            for x in range(8):
                seq.set_state(self.selected_track, start + idx_j * 8 + x, 7 - idx_i)
        except Exception as e:
            log.warning('%s %s', f"Exception in on_pad_pressed, {self.selected_track}", e)

    def _write_gate_pads(self, seq, seq_pad_state, start=0):
        """Every gate pad's state into the gate track (pad row 7 is a stage's
        first step), from step ``start``, its page's first."""
        for row, row_states in enumerate(seq_pad_state):
            for column, state in enumerate(row_states):
                seq.set_state(TRACK_NAMES_METRO[3], start + column * 8 + 7 - row, state)

    def _quick_tap(self, idx_n, released_at):
        """Whether the pad being released was a quick tap on a pad that was
        already on (its press noted a press time)."""
        pressed_at = self.pads_press_time[idx_n]
        return pressed_at is not False and released_at - pressed_at <= self.pad_quick_press_time

    def pitch_for_pad_rows(self, rows):
        """(pitch, pad rows to light) for pads pressed together in a pitch
        column, the latest last (rows count from the top, 0..7).

        One pad: its note of the scale. Two neighbours: the sharp of the lower
        one, both lit; where the scale has no sharp between them (E-F, B-C)
        that is the upper note, lit on its own. Two pads further apart: the
        latest, as if pressed alone. What's lit is what
        update_pads_to_seq_state shows for the pitch after a reload."""
        if len(rows) == 2 and abs(rows[0] - rows[1]) == 1:
            lower = max(rows)                      # (the higher row is the lower note)
            pitch = self.major_scale[7 - lower] + 1
            if pitch in self.major_scale:
                return pitch, [7 - self.major_scale.index(pitch)]
            return pitch, sorted(rows)
        latest = rows[-1]
        return self.major_scale[7 - latest], [latest]

    def set_track_length(self, track_name, length):
        """Set the current instrument's ``track_name`` to play ``length``
        stages (pad columns) before looping."""
        seq = self.instrument_sequencers[self.get_current_instrument_short_name_helper()]
        seq.set_track_length(track_name, length)
        self.app.pads_need_update = True

    def locks_changed(self):
        """A step gained or lost a p-lock: redraw what shows which steps and
        devices have one (the pads, and the device buttons lit white while the
        step is held, which otherwise waited for another device's press)."""
        self.app.buttons_need_update = True
        self.app.pads_need_update = True

    def held_lock_step(self):
        """The step (column) p-locks are recorded on and shown for: the first
        pad still held, or None."""
        return self.app.steps_held[0] if self.app.steps_held else None

    async def async_pad_pressed(self, pad_n, pressed_at=None, held=None, page=0):
        """The step edit for a pad pressed at ``pressed_at`` with the pads in
        ``held`` (pad indexes, this one last) down, on page ``page``."""
        start = page * STEPS_PER_PAGE
        pressed_at = time.time() if pressed_at is None else pressed_at
        held = list(self.steps_held) if held is None else held
        try:
            pad_state = self.metro_seq_pad_state[
                self.get_current_instrument_short_name_helper()
            ]
            idx_n = pad_n - FIRST_PAD_NOTE
            seq = self.instrument_sequencers[self.get_current_instrument_short_name_helper()]
            seq_pad_state = pad_state[self.selected_track]
            idx_ij = self.index_to_pad_ij(idx_n)
            idx_i = idx_ij[0]
            idx_j = idx_ij[1]
        except Exception as e:
            log.warning('Exception on_pad_pressed, init %s', e)
        # Pitch track
        if self.selected_track == TRACK_NAMES_METRO[0]:
            try:
                # Two pads down in this column: they make one note together
                pair = [self.index_to_pad_ij(step) for step in held[-2:]]
                if len(held) == 2 and pair[0][1] == pair[1][1] == idx_j:
                    rows = [pair[0][0], pair[1][0]]
                else:
                    rows = [idx_i]
                pitch_value, lit_rows = self.pitch_for_pad_rows(rows)
                for x in range(8):
                    seq_pad_state[x][idx_j] = x in lit_rows
                self.pads_press_time[idx_n] = pressed_at
                self.app.pads_need_update = True

                # Set the pitches
                for x in range(8):
                    seq.set_state(TRACK_NAMES_METRO[0], start + idx_j*8 + x, pitch_value)
            except Exception as e:
                log.warning('Exception in on_pad_pressed, pitch %s', e)

        # Gates track
        elif self.selected_track == TRACK_NAMES_METRO[3]:
            try:
                self.app.pads_need_update = True

                # SELECT held: the pad sets the height of the stage's stack
                if self.button_gate_stack:

                    # Turn all pads above step black, below grey
                    for x in range(8):
                        if x < idx_i:
                            seq_pad_state[x][idx_j] = Gate.NONE
                        if x == idx_i:
                            seq_pad_state[x][idx_j] = Gate.ON
                        if x > idx_i:
                            # Makes sure we always have pads in off state
                            # While not overriding current state
                            if seq_pad_state[x][idx_j] == Gate.NONE:
                                seq_pad_state[x][idx_j] = Gate.OFF
                            else:
                                pass
                # If it's on, save the time and cont in on_pad_released
                elif (
                    seq_pad_state[idx_i][idx_j] == Gate.ON
                    or seq_pad_state[idx_i][idx_j] == Gate.TIE
                ):
                    if self.button_tie_pressed and seq_pad_state[idx_i][idx_j] != Gate.TIE:
                        seq_pad_state[idx_i][idx_j] = Gate.TIE
                    else:                        
                        self.pads_press_time[idx_n] = pressed_at
                        return
                    #TODO: call func to show lock here


                # For normal step edit
                if (
                    seq_pad_state[idx_i][idx_j] != Gate.ON
                ):

                    # Turn pad on
                    if seq_pad_state[idx_i][idx_j] != Gate.NONE:
                        # for inputing a tie (green pad)
                        if self.button_tie_pressed:
                            seq_pad_state[idx_i][idx_j] = Gate.TIE
                        # Normal step
                        else:
                            seq_pad_state[idx_i][idx_j] = Gate.ON
                            


                self._write_gate_pads(seq, seq_pad_state, start)
            except Exception as e:
                log.warning('Exception in on_pad_pressed, gate %s', e)
        # Skips track 
        elif self.selected_track == TRACK_NAMES_METRO[4]:
            try:
                # If a pad is off
                if seq_pad_state[idx_i][idx_j] == False:
                    
                    # for skips
                    if idx_i == 7: 
                        seq.set_state(TRACK_NAMES_METRO[4], start + idx_j*8 + 7- idx_i, True)
                        seq_pad_state[idx_i][idx_j] = True
                    # for probability
                    else:
                        for x in range(7):
                            seq.set_state(TRACK_NAMES_METRO[4], start + idx_j*8 + 7- x, False)
                            seq_pad_state[x][idx_j] = False
                        
                        seq.set_state(TRACK_NAMES_METRO[4], start + idx_j*8 + 7- idx_i, True)
                        seq_pad_state[idx_i][idx_j] = True
                # If it's on, save the time and cont in on_pad_released
                elif seq_pad_state[idx_i][idx_j] == True:
                    self.pads_press_time[idx_n] = pressed_at
                    #TODO: call func to show lock here
            except Exception as e:
                log.warning('Exception in on_pad_pressed, skips %s', e)
        
        # One value per stage: octave, velocity, lock scale and the aux
        # tracks (the mute page selects those; their pads used to write into
        # the mutes/skips track)
        else:
            self._press_value_pad(seq, seq_pad_state, idx_i, idx_j, idx_n, pressed_at, start)
        # self.update_pads()
        self.app.pads_need_update = True
        self.app.osc_mode.update_buttons()

    def on_pad_released(self, pad_n, pad_ij, velocity):
        # A pad that set a track's length isn't a step: nothing to release
        if pad_n - FIRST_PAD_NOTE in self.length_pads_held:
            self.length_pads_held = self.length_pads_held - {pad_n - FIRST_PAD_NOTE}
            return
        page = self.shown_page(self.get_current_instrument_short_name_helper())
        stage = self.held_stage(pad_ij[1])
        idx_n = pad_n - FIRST_PAD_NOTE
        # Not there if the mode was switched while the pad was down (that clears
        # the held steps); removing it then raised and skipped the rest.
        if stage in self.app.steps_held:
            self.app.steps_held.remove(stage)
        if idx_n in self.steps_held:
            self.steps_held.remove(idx_n)
        self.update_delete_button()
        self.disable_controls = len(self.app.steps_held) != 0
        # The tap/long-press edit goes after the press's queued edit: run here
        # at once, a quick tap's release could come first and be ignored
        self.app.queue.append(self.async_pad_released(
            pad_n, pad_ij, released_at=time.time(), page=page))

    async def async_pad_released(self, pad_n, pad_ij, released_at, page=0):
        """The step edit for a pad released at ``released_at`` on page
        ``page``: a quick tap on a step that was already on turns it off."""
        start = page * STEPS_PER_PAGE
        pad_state = self.metro_seq_pad_state[
            self.get_current_instrument_short_name_helper()
        ]
        seq_pad_state = pad_state[self.selected_track]
        idx_i = pad_ij[0]
        idx_j = pad_ij[1]
        idx_n = pad_n - FIRST_PAD_NOTE
        seq = self.instrument_sequencers[self.get_current_instrument_short_name_helper()]
        if not self._quick_tap(idx_n, released_at):
            pass  # a long press (held for p-locks), or a pad that was off
        elif self.selected_track == TRACK_NAMES_METRO[3]:
            # A quick tap on a gate turns it off
            seq_pad_state[idx_i][idx_j] = Gate.OFF
            self.pads_press_time[idx_n] = False
            self._write_gate_pads(seq, seq_pad_state, start)
        elif self.selected_track == TRACK_NAMES_METRO[4]:
            # A quick tap turns a skip off; a probability pad stays (one is
            # always chosen)
            self.pads_press_time[idx_n] = False
            if idx_i == 7:
                seq_pad_state[idx_i][idx_j] = False
                seq.set_state(TRACK_NAMES_METRO[4], start + idx_j * 8, False)
        # (a one-value-per-stage track keeps the pad its press lit)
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
                log.warning('%s', e)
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
            self.update_page_buttons()

        elif button_name == push2_constants.BUTTON_SELECT:
            self.button_gate_stack = True

        elif button_name in SHIFT_PAGE_BUTTONS and getattr(self, "button_tie_pressed", False):
            self.shift_page(SHIFT_PAGE_BUTTONS[button_name])

        elif button_name in PAGE_BUTTONS:
            self.choose_page(PAGE_BUTTONS.index(button_name))
        elif button_name == push2_constants.BUTTON_DELETE:
            if len(self.steps_held) != 0:
                for step in self.steps_held:
                    seq.clear_all_locks_for_step(self.held_stage(step % 8))
                self.locks_changed()
        elif button_name == push2_constants.BUTTON_PLAY:
            self.toggle_playback()
        else:
            # For the other buttons, refer to the base class
            super().on_button_pressed(button_name)
            
    def on_button_released(self, button_name):
        if button_name == push2_constants.BUTTON_1_8:
            self.button_1_8_pressed = False

        elif button_name == push2_constants.BUTTON_SHIFT:
            self.button_tie_pressed = False
            self.update_page_buttons()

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
            encoder_idx = push2_constants.TRACK_ENCODERS.index(encoder_name)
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
                        low, high = 0, len(control.groups) - 1
                    elif hasattr(control, "items"):
                        low, high = 0, len(control.items)
                    else:
                        low, high = control.min, control.max
                    lock_value = seq.get_lock_state(idx, encoder_idx + page_offset)
                    lock_is_new = lock_value is None
                    if lock_is_new:
                        lock_value = control.value              # start from the sound's value
                    # Move on the first click too: it used to only copy the value,
                    # so the first turn of a new lock did nothing you could hear.
                    incr = increment * (high - low) / 100
                    value = lock_value + incr if low <= lock_value + incr <= high else lock_value
                    seq.set_lock_state(idx, encoder_idx + page_offset, value)
                    if lock_is_new:
                        self.locks_changed()
                    return
                if self.show_scale_menu == True:
                    
                    # The main clock's two are every track's, the others this one's
                    instrument_name = self.get_current_instrument_short_name_helper()
                    controls = self.instrument_scale_edit_controls[instrument_name]
                    if encoder_idx in MAIN_CLOCK_CONTROLS:
                        for track_controls in self.instrument_scale_edit_controls.values():
                            track_controls[encoder_idx].update_value(increment)
                    elif isinstance(controls[encoder_idx], OSCControlMenu):
                        controls[encoder_idx].update_value(increment)
                    elif not isinstance(controls[encoder_idx], ControlSpacer):
                        control = controls[encoder_idx]
                        value = control.value + increment * (control.max - control.min) / 100
                        control.value = min(max(value, control.min), control.max)
                    if encoder_idx in CLIP_TIMING_CONTROLS:
                        self.instrument_sequencers[instrument_name].timing = _clip_timing(controls)
                        self.clip_timing_dirty |= {instrument_name}
                        if CLIP_TIMING_CONTROLS[encoder_idx] == "pages":
                            # (the page shown may be gone)
                            self.app.queue.append(self.async_show_page(instrument_name))
                            self.app.buttons_need_update = True

                    if encoder_idx not in CLIP_TIMING_CONTROLS:
                        self.scale_state_dirty = True  # autosaved by the app loop
                    self.update_pads()
            except Exception as e:
                log.exception('%s', e)

        except Exception as e:
            log.exception("on_encoder_rotated failed")
            
    def on_encoder_touched(self, encoder_name):
        try:
            encoder_idx = push2_constants.TRACK_ENCODERS.index(encoder_name)
            self.encoders_held[encoder_idx] = time.time_ns()
        except ValueError:
            pass
            
    def on_encoder_released(self, encoder_name):
        try:
            encoder_idx = push2_constants.TRACK_ENCODERS.index(encoder_name)
            if time.time_ns() - self.encoders_held[encoder_idx] < self.encoder_short_press_ns:
                if len(self.app.steps_held) != 0 and self.encoder_incr_since_held[encoder_idx] != True:
                    for step in self.app.steps_held:
                        seq = self.instrument_sequencers[
                            self.get_current_instrument_short_name_helper()
                        ]

                        device = self.app.osc_mode.get_current_instrument_device()
                        seq.set_lock_state(step, encoder_idx + device.page*8, None)
                        self.encoders_held[encoder_idx] = False
                    self.locks_changed()
            
            self.encoder_incr_since_held[encoder_idx] = False
        except ValueError:
            pass

