"""push2_python for the browser: the same API Pushpin uses, over a JS bridge.

The real push2_python (0.6) can't run in Pyodide: it starts threads, opens
rtmidi ports, talks USB through pyusb and imports Flask for its simulator.
This stand-in keeps its behaviour where Pushpin can see it (palette
bookkeeping, colour names to indices, pad-state caching, the MIDI bytes it
sends) and hands those bytes to the page:

  * LEDs, palette, aftertouch, touchstrip mode: MIDI bytes go out through
    ``pushpin_bridge.midi_send``; the page passes them to the Push over Web MIDI
    (web/push2-spike/push2-midi.js) and to its drawn Push.
  * Input: the page parses the Push's MIDI (push2-midi.js) and calls
    ``Push2.trigger_action`` with push2_python's action names and arguments.
  * Display: Pushpin's update_push2_display is overridden in pushpin_web.py,
    so ``display`` here only needs to exist.

Constants and the control map (constants.py, push2_map.py) are push2_python's
own, unchanged (MIT, see LICENSE).
"""

from __future__ import annotations

import logging
from collections import defaultdict

from . import constants
from .constants import (
    ACTION_BUTTON_PRESSED, ACTION_BUTTON_RELEASED, ACTION_DISPLAY_CONNECTED, ACTION_DISPLAY_DISCONNECTED,
    ACTION_ENCODER_RELEASED, ACTION_ENCODER_ROTATED, ACTION_ENCODER_TOUCHED, ACTION_MIDI_CONNECTED,
    ACTION_MIDI_DISCONNECTED, ACTION_PAD_AFTERTOUCH, ACTION_PAD_PRESSED, ACTION_PAD_RELEASED,
    ACTION_SUSTAIN_PEDAL, ACTION_TOUCHSTRIP_TOUCHED, ANIMATION_DEFAULT, ANIMATION_STATIC, DEFAULT_BW_COLOR,
    DEFAULT_COLOR_PALETTE, DEFAULT_RGB_COLOR, DISPLAY_LINE_PIXELS, DISPLAY_N_LINES, PUSH2_SYSEX_END_BYTES,
    PUSH2_SYSEX_PREFACE_BYTES,
)
from .push2_map import push2_map

logger = logging.getLogger(__name__)

action_handler_registry: dict[str, list] = defaultdict(list)


def _bridge_send(data: list[int]) -> None:
    import pushpin_bridge  # registered by the page (or the Node harness)

    pushpin_bridge.midi_send(data)


class _Event:
    """push2_python's f_stop (a threading.Event); nothing waits on it here."""

    def __init__(self):
        self._set = False

    def set(self):
        self._set = True

    def is_set(self):
        return self._set


class _Section:
    def __init__(self, push: "Push2"):
        self.push = push


class Push2Pads(_Section):
    def __init__(self, push):
        super().__init__(push)
        self.current_pads_state: dict[int, dict] = {}

    def reset_current_pads_state(self):
        self.current_pads_state = {}

    @staticmethod
    def pad_ij_to_pad_n(i, j):
        clamp = lambda v: max(0, min(v, 7))  # noqa: E731
        return 92 - (clamp(i) * 8) + clamp(j)

    @staticmethod
    def pad_n_to_pad_ij(n):
        return (99 - n) // 8, 7 - (99 - n) % 8

    def set_pad_color(self, pad_ij, color="white", animation=ANIMATION_DEFAULT,
                      optimize_num_messages=True, animation_end_color="black"):
        pad = self.pad_ij_to_pad_n(pad_ij[0], pad_ij[1])
        color = self.push.get_rgb_color(color)
        state = self.current_pads_state.get(pad)
        if optimize_num_messages and state and state["color"] == color and state["animation"] == animation:
            return
        if animation != ANIMATION_STATIC:
            self.push.send_bytes([0x90, pad, self.push.get_rgb_color(animation_end_color)])
        self.push.send_bytes([0x90 | animation, pad, color])
        self.current_pads_state[pad] = {"color": color, "animation": animation}

    def set_pads_color(self, color_matrix, animation_matrix=None):
        for i, line in enumerate(color_matrix):
            for j, color in enumerate(line):
                animation, end = ANIMATION_DEFAULT, "black"
                if animation_matrix is not None:
                    element = animation_matrix[i][j]
                    if isinstance(element, tuple):
                        animation, end = element
                    else:
                        animation = element
                self.set_pad_color((i, j), color=color, animation=animation, animation_end_color=end)

    def set_all_pads_to_color(self, color="white", animation=ANIMATION_DEFAULT, animation_end_color="black"):
        self.set_pads_color(
            [[color] * 8 for _ in range(8)],
            [[(animation, animation_end_color)] * 8 for _ in range(8)],
        )

    def set_all_pads_to_black(self, **kw):
        self.set_all_pads_to_color("black", **kw)

    def set_polyphonic_aftertouch(self):
        self.push.send_sysex([0x1E, 0x01])

    def set_channel_aftertouch(self):
        self.push.send_sysex([0x1E, 0x00])

    def set_channel_aftertouch_range(self, range_start=401, range_end=2048):
        lo = [range_start % 128, range_start // 128]
        hi = [range_end % 128, range_end // 128]
        self.push.send_sysex([0x1B, 0x00, 0x00, 0x00, 0x00] + lo + hi)

    def set_velocity_curve(self, velocities):
        for start in range(0, 128, 16):
            self.push.send_sysex([0x20, start] + list(velocities[start:start + 16]))


class Push2Buttons(_Section):
    def __init__(self, push):
        super().__init__(push)
        parts = push2_map["Parts"]["Buttons"]
        self.button_map = {b["Number"]: b for b in parts}
        self.button_names_index = {b["Name"]: b["Number"] for b in parts}
        self.button_names_list = list(self.button_names_index)

    @property
    def available_names(self):
        return self.button_names_list

    def button_name_to_button_n(self, button_name):
        return self.button_names_index.get(button_name)

    def set_button_color(self, button_name, color="white", animation=ANIMATION_DEFAULT, animation_end_color="black"):
        n = self.button_name_to_button_n(button_name)
        if n is None:
            return
        if self.button_map[n]["Color"]:
            idx, black = self.push.get_rgb_color(color), self.push.get_rgb_color(animation_end_color)
        else:
            idx, black = self.push.get_bw_color(color), self.push.get_bw_color(animation_end_color)
        if animation != ANIMATION_STATIC:
            self.push.send_bytes([0xB0, n, black])
        self.push.send_bytes([0xB0 | animation, n, idx])

    def set_all_buttons_color(self, color="white", animation=ANIMATION_DEFAULT, animation_end_color="black"):
        for name in self.available_names:
            self.set_button_color(name, color=color, animation=animation, animation_end_color=animation_end_color)


class Push2Encoders(_Section):
    def __init__(self, push):
        super().__init__(push)
        parts = push2_map["Parts"]["RotaryEncoders"]
        self.encoder_names_index = {e["Name"]: e["Number"] for e in parts}
        self.encoder_names_list = list(self.encoder_names_index)

    @property
    def available_names(self):
        return self.encoder_names_list

    def encoder_name_to_encoder_n(self, encoder_name):
        return self.encoder_names_index.get(encoder_name)


class Push2TouchStrip(_Section):
    def set_modulation_wheel_mode(self):
        self.push.send_sysex([0x17, 0x0C])

    def set_pitch_bend_mode(self):
        self.push.send_sysex([0x17, 0x68])


class Push2Display(_Section):
    """Frames are drawn by the page; see pushpin_web.WebApp.update_push2_display."""

    def make_black_frame(self):
        import numpy

        return numpy.zeros((DISPLAY_LINE_PIXELS, DISPLAY_N_LINES), dtype=numpy.uint16)

    def prepare_frame(self, frame, input_format=None):
        return frame

    def send_to_display(self, prepared_frame):
        pass

    def display_frame(self, frame, input_format=None):
        pass


class Push2:
    midi_in_port = None
    midi_out_port = None
    use_user_midi_port = False
    last_active_sensing_received = None
    simulator_controller = None

    def __init__(self, use_user_midi_port=False, **_ignored):
        self.use_user_midi_port = use_user_midi_port
        self.push2_map = push2_map
        self.color_palette = DEFAULT_COLOR_PALETTE.copy()
        self.display = Push2Display(self)
        self.pads = Push2Pads(self)
        self.buttons = Push2Buttons(self)
        self.encoders = Push2Encoders(self)
        self.touchstrip = Push2TouchStrip(self)
        self.f_stop = _Event()
        self.function_call_interval_limit_overwrite = constants.PUSH2_RECONNECT_INTERVAL
        # The page owns the MIDI connection; from here it is always "configured"
        self.midi_in_port = self.midi_out_port = "pushpin_bridge"

    # ── connection (the page's job) ─────────────────────────────────────

    def configure_midi(self, skip_midi_out=False, skip_midi_in=False):
        pass

    def configure_midi_in(self):
        pass

    def configure_midi_out(self):
        pass

    def midi_is_configured(self):
        return True

    def display_is_configured(self):
        return True

    def set_push2_reconnect_call_interval(self, new_interval):
        self.function_call_interval_limit_overwrite = new_interval

    def stop_active_sensing_thread(self):
        self.f_stop.set()

    # ── output ──────────────────────────────────────────────────────────

    def send_bytes(self, data):
        _bridge_send([int(b) for b in data])

    def send_sysex(self, payload):
        self.send_bytes(PUSH2_SYSEX_PREFACE_BYTES + list(payload) + PUSH2_SYSEX_END_BYTES)

    def send_midi_to_push(self, msg):
        self.send_bytes(msg.bytes())

    # ── palette ─────────────────────────────────────────────────────────

    def set_color_palette_entry(self, color_idx, color_name, rgb=None, bw=None, allow_overwrite=False):
        assert 0 <= color_idx <= 127
        names = [color_name, color_name] if isinstance(color_name, str) else list(color_name)

        def to_byte(c):
            if isinstance(c, float):
                c = int(round(c * 255))
            return max(0, min(255, c))

        if rgb is not None:
            r, g, b = (to_byte(c) for c in rgb)
        else:
            r = g = b = to_byte(bw)
        w = to_byte(bw) if bw is not None else to_byte(int((r + g + b) / 3))
        two = lambda v: [v % 128, v // 128]  # noqa: E731
        self.send_sysex([0x03, color_idx] + two(r) + two(g) + two(b) + two(w))
        self.color_palette[color_idx] = names

    def reapply_color_palette(self):
        self.send_sysex([0x05])

    def get_rgb_color(self, color_name):
        if isinstance(color_name, int):
            return color_name
        for idx, (rgb_name, _) in self.color_palette.items():
            if color_name == rgb_name:
                return idx
        return DEFAULT_RGB_COLOR

    def get_bw_color(self, color_name):
        if isinstance(color_name, int):
            return color_name
        for idx, (_, bw_name) in self.color_palette.items():
            if color_name == bw_name:
                return idx
        return DEFAULT_BW_COLOR

    # ── input (called by the page) ──────────────────────────────────────

    def trigger_action(self, *args, **kwargs):
        action_name = args[0]
        # Names from the page are new strings; push2_python hands over the ones in its
        # constants and map, and code comparing with `is` relies on that
        rest = tuple(_CANONICAL.get(a, a) if isinstance(a, str) else a for a in args[1:])
        for func in action_handler_registry.get(action_name, [])[:1]:
            func(self, *rest, **kwargs)


# Each control name push2_python knows, as its own string object (its constants
# first, then the map's names)
_CANONICAL: dict[str, str] = {}
for _part in ("Buttons", "RotaryEncoders"):
    for _item in push2_map["Parts"].get(_part, []):
        if isinstance(_item, dict) and isinstance(_item.get("Name"), str):
            _CANONICAL.setdefault(_item["Name"], _item["Name"])
for _value in vars(constants).values():
    if isinstance(_value, str):
        _CANONICAL[_value] = _value


def _action(name):
    def decorator_factory(*_specific, **_kw):
        # Pushpin only uses the generic handlers (no per-button/pad/encoder ones)
        def wrapper(func):
            action_handler_registry[name].append(func)
            return func

        return wrapper

    return decorator_factory


on_button_pressed = _action(ACTION_BUTTON_PRESSED)
on_button_released = _action(ACTION_BUTTON_RELEASED)
on_touchstrip = _action(ACTION_TOUCHSTRIP_TOUCHED)
on_pad_pressed = _action(ACTION_PAD_PRESSED)
on_pad_released = _action(ACTION_PAD_RELEASED)
on_pad_aftertouch = _action(ACTION_PAD_AFTERTOUCH)
on_encoder_rotated = _action(ACTION_ENCODER_ROTATED)
on_encoder_touched = _action(ACTION_ENCODER_TOUCHED)
on_encoder_released = _action(ACTION_ENCODER_RELEASED)
on_display_connected = _action(ACTION_DISPLAY_CONNECTED)
on_display_disconnected = _action(ACTION_DISPLAY_DISCONNECTED)
on_midi_connected = _action(ACTION_MIDI_CONNECTED)
on_midi_disconnected = _action(ACTION_MIDI_DISCONNECTED)
on_sustain_pedal = _action(ACTION_SUSTAIN_PEDAL)
