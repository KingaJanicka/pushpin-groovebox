"""MIX: every track's levels at once, laid out like a device page (#109).

Every track shows two faders side by side, its synth level then its fader,
whichever slot is shown. The two slots above the display, picked with the
upper-row button under each as a synth's devices are, choose which of them
encoders 1-8 turn (for tracks 1-8); that fader is drawn a little bigger:

* **Synth** (slot 1): each track's synth volume (``Instrument.set_global_volume``:
  Surge XT's global volume, or a scale on the mono2k sound's LEVL). It's the
  level *before* the split to another track's Audio In, so it also sets how
  much of the track that track gets.
* **Post-fader** (slot 2): each track's post-synth fader (``PyshaApp.volumes``, on
  the Pd volume node), the level after that split, shown in dB.

Two more slots turn the master bus (``master_bus.py``), every track summed
through a compressor and saturation, laid out as a synth's device
page (encoder N turns the Nth knob):

* **Master Comp** (slot 3): the compressor (Airwindows Pressure5): pressure,
  speed, mewiness, pawclaw, output, mix.
* **Master Drive** (slot 4): the saturation (Airwindows Inflamer): drive,
  curve, mix.

The bus keeps its settings itself (``MasterBus.save`` on exit). If it isn't
running its pages say so; the knobs still change its settings, for the next
start.

* **MNM Reverb** (slot 5): the Monomachine tracks' shared reverb
  (``m2k_reverb.py``), two pages: decay, damping, size, pre-delay, low cut,
  modulation, shimmer, return; then width, duck, crunch, freeze.

Slots 3 to 5 are devices (``OSCDevice``), as a synth's are: the same knobs, pages,
other page previewed along the bottom, Page Left / Page Right and the slot's
button pressed again to turn the page. Left / Right switch between rows of slots there; the mixer has
one row, so here they're dark and do nothing. MIX closes the mixer, and so does a button that opens another mode (NOTE, SESSION,
BROWSE, ...). The Tempo, Swing and Master encoders still do what they do on the
device pages (the mixer shows the change), and the lower row still selects a
track (the track strip along the bottom stays).
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Callable

import cairo
import push2_python
from pythonosc.dispatcher import Dispatcher

import definitions
import m2k_reverb
import master_bus
from modes.osc_device import OSCDevice, draw_device_tabs, light_page_buttons, page_after
from osc_controls import OSCControl
from user_interface.display_utils import draw_text_at, show_text
from utilities.volume_taper import FADER_DB_RANGE, step_fader

MIX = push2_python.constants.BUTTON_MIX
BROWSE = push2_python.constants.BUTTON_BROWSE
PAGE_LEFT = push2_python.constants.BUTTON_PAGE_LEFT
PAGE_RIGHT = push2_python.constants.BUTTON_PAGE_RIGHT
LEFT = push2_python.constants.BUTTON_LEFT
RIGHT = push2_python.constants.BUTTON_RIGHT

TRACK_ENCODERS = [
    push2_python.constants.ENCODER_TRACK1_ENCODER,
    push2_python.constants.ENCODER_TRACK2_ENCODER,
    push2_python.constants.ENCODER_TRACK3_ENCODER,
    push2_python.constants.ENCODER_TRACK4_ENCODER,
    push2_python.constants.ENCODER_TRACK5_ENCODER,
    push2_python.constants.ENCODER_TRACK6_ENCODER,
    push2_python.constants.ENCODER_TRACK7_ENCODER,
    push2_python.constants.ENCODER_TRACK8_ENCODER,
]

# Above the display: the slot buttons. The first five pick Synth, Post-fader,
# Master Comp, Master Drive and MNM Reverb; the rest do nothing (the device page underneath mustn't change while hidden)
UPPER_ROW = [
    push2_python.constants.BUTTON_UPPER_ROW_1,
    push2_python.constants.BUTTON_UPPER_ROW_2,
    push2_python.constants.BUTTON_UPPER_ROW_3,
    push2_python.constants.BUTTON_UPPER_ROW_4,
    push2_python.constants.BUTTON_UPPER_ROW_5,
    push2_python.constants.BUTTON_UPPER_ROW_6,
    push2_python.constants.BUTTON_UPPER_ROW_7,
    push2_python.constants.BUTTON_UPPER_ROW_8,
]

# Buttons that open another mode: they close the mixer, then do their own job
# (those modes rebuild the mode stack and would end up under or over it)
LEAVING_BUTTONS = [
    push2_python.constants.BUTTON_NOTE,
    push2_python.constants.BUTTON_SESSION,
    push2_python.constants.BUTTON_MUTE,
    push2_python.constants.BUTTON_BROWSE,
    push2_python.constants.BUTTON_SETUP,
    push2_python.constants.BUTTON_ADD_TRACK,
    push2_python.constants.BUTTON_ADD_DEVICE,
]

SYNTH_PAGE = 0
FADER_PAGE = 1
COMP_PAGE = 2
DRIVE_PAGE = 3
REVERB_PAGE = 4
PAGE_NAMES = ["Synth", "Post-fader", "Master Comp", "Master Drive", "MNM Reverb"]
LAST_PAGE = len(PAGE_NAMES) - 1
# Where a master page says the bus isn't running
NOT_RUNNING_Y = 100
N_TRACKS = 8

# The device pages' layout: the track strip at the bottom
TRACK_STRIP_HEIGHT = 20

# A track's two faders, side by side: OSCControl's knob turned upright. The
# one the encoder turns (the slot shown) is drawn a little bigger than the other
# A track's name sits where a device page puts a control's name, the same size
# (OSCControl.draw: a 20 px row at y = 25, so a 16 px font), so nothing jumps
# switching between the mixer and a synth's pages
FADER_LABEL_Y = 25
FADER_TEXT_H = 20
FADER_BOTTOM = 134
FADER_LENGTH = 56
FADER_THIN_WIDTH = 1.5
FADER_BAR_WIDTH = 4.5
FADER_TRIANGLE_SIZE = 6
FADER_TRIANGLE_PADDING = 4
ACTIVE_SCALE = 1.2
INACTIVE_SCALE = 0.6
# The other fader's arrow is smaller still, so the turned one stands out
INACTIVE_ARROW_SCALE = 0.5
# Where each fader's bar stands in its track's column (the arrow is to its left)
FADER_X = {SYNTH_PAGE: 46, FADER_PAGE: 92}
# Each fader's value, above it: the turned one's in a bigger font
# The turned value on the line and in the size of a device page's value
# (OSCControl.draw: a 20 px row at y = 45, 16 px font, baseline at 61)
VALUE_BASELINE = 61
VALUE_FONT_ACTIVE = 16
VALUE_FONT_INACTIVE = 11
VALUE_MARGIN = 2
VALUE_GAP = 7


def fader_arrow_width(scale: float) -> float:
    """How far left of its bar a fader's arrow reaches."""
    return (FADER_TRIANGLE_PADDING + 2 * FADER_TRIANGLE_SIZE) * scale


def text_width(ctx: Any, text: str, font_size: float) -> float:
    ctx.save()
    ctx.select_font_face("Arial", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
    ctx.set_font_size(font_size)
    width = ctx.text_extents(text)[2]
    ctx.restore()
    return width


def place_values(column_x: float, column_w: float,
                 left: tuple[float, float], right: tuple[float, float]) -> tuple[float, float]:
    """Where a track's two values start: each centred over its fader if it can
    be, kept inside the column, and at least VALUE_GAP apart. ``left`` and
    ``right`` are (centre, width)."""
    lo, hi = column_x + VALUE_MARGIN, column_x + column_w - VALUE_MARGIN
    (lc, lw), (rc, rw) = left, right
    lx = min(max(lc - lw / 2, lo), hi - lw)
    rx = min(max(rc - rw / 2, lo), hi - rw)
    overlap = lx + lw + VALUE_GAP - rx
    if overlap > 0:                                   # the left one moves left first,
        shift = min(overlap, lx - lo)
        lx -= shift
        rx = min(rx + overlap - shift, hi - rw)       # then the right one right
    return lx, rx


def draw_value(ctx: Any, x: float, text: str, font_size: float, color: str) -> None:
    ctx.save()
    ctx.select_font_face("Arial", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
    ctx.set_font_size(font_size)
    ctx.set_source_rgb(*definitions.get_color_rgb_float(color))
    ctx.move_to(x, VALUE_BASELINE)
    ctx.show_text(text)
    ctx.restore()


def fader_db_text(position: float) -> str:
    """A fader position (0..1) as the dB the volume node applies."""
    if position <= 0.0:
        return "-inf dB"
    db = (min(position, 1.0) - 1.0) * FADER_DB_RANGE
    return f"{db:+.1f} dB" if db < 0 else "0.0 dB"


class LevelKnob(OSCControl):
    """A track's level, drawn as a device's knob is (OSCControl.draw) but turned
    a quarter turn anticlockwise into a fader: the line runs bottom to top and
    the arrow sits to its left, pointing at it. Its value reads as a
    percentage, or dB for a fader."""

    def __init__(self, label: str, color: str, in_db: bool) -> None:
        super().__init__(
            {"$type": "control-range", "label": label, "address": None, "min": 0.0, "max": 1.0},
            get_color_func=lambda: color,
        )
        self.in_db = in_db

    @property
    def has_value_labels(self) -> bool:
        return True  # centred: words don't ride along with the knob

    def display_text(self, value: float) -> str:
        return fader_db_text(value) if self.in_db else str(round(value * 100))

    def draw_fader(self, ctx: Any, xc: float, scale: float = 1.0, arrow_scale: float | None = None) -> None:
        """The level as an upright fader whose bar stands at ``xc``: the line runs
        bottom to top, the arrow to its left points at the level; ``scale``
        sizes the bar, ``arrow_scale`` (default: ``scale``) the arrow."""
        color = self.get_color_func()
        arrow_scale = scale if arrow_scale is None else arrow_scale
        triangle = FADER_TRIANGLE_SIZE * arrow_scale
        bottom = FADER_BOTTOM
        top = bottom - FADER_LENGTH
        level_y = bottom - FADER_LENGTH * self.fraction(self.value)

        ctx.save()
        # The whole range, thin
        ctx.move_to(xc, bottom)
        ctx.line_to(xc, top)
        ctx.set_source_rgb(*definitions.get_color_rgb_float(definitions.GRAY_LIGHT))
        ctx.set_line_width(FADER_THIN_WIDTH * scale)
        ctx.stroke()
        # Up to the level, in the track's colour
        ctx.move_to(xc, bottom)
        ctx.line_to(xc, level_y)
        ctx.set_source_rgb(*definitions.get_color_rgb_float(color))
        ctx.set_line_width(FADER_BAR_WIDTH * scale)
        ctx.stroke()
        # The arrow, left of the bar, pointing right at the level
        tip = xc - FADER_TRIANGLE_PADDING * arrow_scale
        ctx.move_to(tip, level_y)
        ctx.line_to(tip - 2 * triangle, level_y - triangle)
        ctx.line_to(tip - 2 * triangle, level_y + triangle)
        ctx.close_path()
        ctx.fill()
        ctx.restore()


class MixDevice(OSCDevice):
    """A slot of the mixer that's one of a synth's devices in all but whose it is:
    white, not a track's colour, and with no p-locks (a held step's are the
    synth's underneath). ``effect()`` has its knobs' ``values``, and is told a
    turned one's through ``turned(key, value)``."""

    def __init__(self, definition: dict[str, Any], app: Any, effect: Callable[[], Any],
                 turned: Callable[[str, float], None], not_running: str) -> None:
        client = SimpleNamespace(send_message=lambda address, value: turned(address.lstrip("/"), value))
        super().__init__(definition, {"client": client, "dispatcher": Dispatcher()}, app=app,
                         get_color=lambda: definitions.WHITE, osc_in_port="mix", osc_out_port="mix")
        self.effect = effect
        self.not_running = not_running

    def held_step(self) -> None:
        return None

    def read_values(self) -> None:
        values = self.effect().values
        for control in self.controls:
            control.value = values[control.address.lstrip("/")]

    def draw(self, ctx: Any) -> None:
        super().draw(ctx)
        if getattr(self.effect(), "available", False) is not True:
            # In place of the other page's knobs
            ctx.save()
            ctx.set_source_rgb(0, 0, 0)
            ctx.rectangle(0, NOT_RUNNING_Y - 4, push2_python.constants.DISPLAY_LINE_PIXELS,
                          push2_python.constants.DISPLAY_N_LINES - TRACK_STRIP_HEIGHT - NOT_RUNNING_Y + 4)
            ctx.fill()
            ctx.restore()
            # (show_text would shrink it to fit a column)
            draw_text_at(ctx, 4, NOT_RUNNING_Y + 16, self.not_running, 16,
                         definitions.get_color_rgb_float(definitions.GRAY_LIGHT))


class MixerMode(definitions.PyshaMode):
    page = SYNTH_PAGE                   # the slot shown

    def initialize(self, settings: dict[str, Any] | None = None) -> None:
        def turn_bus(key: str, value: float) -> None:
            self.app.master_bus.set_value(key, value)
            self.app.master_bus.schedule_flush(self.app.queue)

        def turn_reverb(key: str, value: float) -> None:
            self.app.m2k_reverb.set_value(key, value)

        bus = (self.app, lambda: self.app.master_bus, turn_bus, "Master bus not running: tracks go straight out")
        self.devices: dict[int, MixDevice] = {
            COMP_PAGE: MixDevice(master_bus.COMP_DEVICE, *bus),
            DRIVE_PAGE: MixDevice(master_bus.DRIVE_DEVICE, *bus),
            REVERB_PAGE: MixDevice(m2k_reverb.DEVICE, self.app, lambda: self.app.m2k_reverb, turn_reverb,
                                   "The Monomachine engine isn't running"),
        }

    def get_settings_to_save(self) -> dict[str, Any]:
        return {}

    # ------------------------------------------------------------- helpers

    def track_info(self, index: int) -> dict[str, Any] | None:
        infos = self.app.instrument_selection_mode.instruments_info
        return infos[index] if index < len(infos) else None

    def instrument_at(self, index: int) -> Any:
        info = self.track_info(index)
        if info is None:
            return None
        return self.app.instruments.get(info["instrument_short_name"], None)

    def level(self, index: int, page: int | None = None) -> float | None:
        """Track ``index``'s level (0..1) on ``page`` (default: the one shown);
        None for a slot with no track."""
        page = self.page if page is None else page
        if page == FADER_PAGE:
            volumes = self.app.volumes
            return volumes[index * 2] if index * 2 < len(volumes) else None
        instrument = self.instrument_at(index)
        return instrument.instrument_global_volume if instrument is not None else None

    def adjust(self, index: int, increment: int) -> None:
        """Turn track ``index``'s level on the page shown by ``increment`` clicks."""
        if self.page == FADER_PAGE:
            if self.level(index) is not None:
                self.app.adjust_track_volume_at(index, increment)
            return
        instrument = self.instrument_at(index)
        if instrument is not None:
            instrument.set_global_volume(step_fader(instrument.instrument_global_volume, increment))

    def knob(self, index: int, page: int) -> LevelKnob | None:
        info = self.track_info(index)
        value = self.level(index, page)
        if info is None or value is None:
            return None
        knob = LevelKnob(definitions.track_label(info["instrument_short_name"]), info["color"],
                         in_db=page == FADER_PAGE)
        knob.value = value
        return knob

    @property
    def device(self) -> MixDevice | None:
        """The shown slot's device; None on the two fader slots."""
        return self.devices.get(self.page)

    def set_page(self, page: int, device_page: int = 0) -> None:
        self.page = min(max(page, SYNTH_PAGE), LAST_PAGE)
        if self.device is not None:
            self.device.set_page(device_page)
            self.device.read_values()
        self.update_buttons()

    def close(self) -> None:
        if self.app.is_mode_active(self):
            self.app.toggle_mixer_mode()

    # ------------------------------------------------------------ the mode

    def activate(self) -> None:
        if self.device is not None:
            self.device.read_values()
        self.update_buttons()

    def deactivate(self) -> None:
        for button_name in [PAGE_LEFT, PAGE_RIGHT, LEFT, RIGHT] + UPPER_ROW:
            self.push.buttons.set_button_color(button_name, definitions.BLACK)
        # The page underneath lights its own buttons again
        self.app.buttons_need_update = True

    def update_buttons(self) -> None:
        # As on a device page, but white like the slot names (the mixer's, not
        # a track's): the shown slot's button bright, the others dim; Page Left
        # and Right white where the slot has another page, Left and Right dark
        # (they go between rows of slots, and there's one)
        for i, button_name in enumerate(UPPER_ROW):
            if i == self.page:
                color = definitions.WHITE
            elif i < len(PAGE_NAMES):
                color = definitions.OFF_BTN_COLOR
            else:
                color = definitions.BLACK
            self.push.buttons.set_button_color(button_name, color)
        for button_name in (PAGE_LEFT, PAGE_RIGHT, LEFT, RIGHT):
            self.push.buttons.set_button_color(button_name, definitions.BLACK)
        if self.device is not None:
            light_page_buttons(self.push.buttons, self.device)

    def update_display(self, ctx: Any, w: int, h: int) -> None:
        # Over the device page underneath, keeping the track strip at the bottom
        ctx.save()
        ctx.set_source_rgb(0, 0, 0)
        ctx.rectangle(0, 0, w, h - TRACK_STRIP_HEIGHT)
        ctx.fill()
        ctx.restore()

        # In white, not the selected track's colour: they're the mixer's, not any
        # one track's
        draw_device_tabs(ctx, PAGE_NAMES, self.page, definitions.WHITE)

        if self.device is not None:
            self.device.draw(ctx)
            return

        # Each track: its name and both its faders (synth, then post-synth),
        # each with its value above it; the one the encoder turns a little bigger
        part_w = w // N_TRACKS
        for i in range(N_TRACKS):
            active = self.knob(i, self.page)
            if active is None:
                continue
            show_text(ctx, i, FADER_LABEL_Y, active.label, height=FADER_TEXT_H,
                      font_color=definitions.WHITE, center_horizontally=True)
            # Both faders, the one the encoder turns bigger, and each one's value
            # above it (kept apart, so a long dB value never runs into the other)
            values = {}
            for page in (SYNTH_PAGE, FADER_PAGE):
                fader = active if page == self.page else self.knob(i, page)
                if fader is None:
                    continue
                turned = page == self.page
                scale = ACTIVE_SCALE if turned else INACTIVE_SCALE
                arrow_scale = ACTIVE_SCALE if turned else INACTIVE_ARROW_SCALE
                xc = part_w * i + FADER_X[page]
                fader.draw_fader(ctx, xc, scale, arrow_scale)
                text = fader.display_text(fader.value)
                size = VALUE_FONT_ACTIVE if turned else VALUE_FONT_INACTIVE
                values[page] = (text, size, fader.get_color_func(),
                                xc - fader_arrow_width(arrow_scale) / 2, text_width(ctx, text, size))
            if len(values) == 2:
                left, right = values[SYNTH_PAGE], values[FADER_PAGE]
                xs = place_values(part_w * i, part_w, left[3:], right[3:])
                for (text, size, color, _, _), x in zip((left, right), xs):
                    draw_value(ctx, x, text, size, color)

    def on_button_pressed(self, button_name: str) -> bool | None:
        if button_name == MIX:
            self.close()
            return True
        if button_name in (PAGE_LEFT, PAGE_RIGHT):
            if self.device is not None:
                self.set_page(self.page, page_after(button_name, self.device, self.device.page))
            return True
        if button_name in (LEFT, RIGHT):
            return True
        if button_name in UPPER_ROW:
            slot = UPPER_ROW.index(button_name)
            if slot == self.page and self.device is not None:       # again: its other page
                self.set_page(slot, page_after(button_name, self.device, self.device.page))
            elif slot < len(PAGE_NAMES):
                self.set_page(slot)
            return True
        if button_name == BROWSE and self.app.is_mode_active(self.app.preset_selection_mode):
            self.close()                # the presets were open under the mixer: there they are
            return True
        if button_name in LEAVING_BUTTONS:
            self.close()
        return None

    def on_button_released(self, button_name: str) -> bool | None:
        if button_name in UPPER_ROW or button_name in (MIX, PAGE_LEFT, PAGE_RIGHT, LEFT, RIGHT):
            return True
        return None

    def on_encoder_rotated(self, encoder_name: str, increment: int) -> bool | None:
        if encoder_name in TRACK_ENCODERS:
            if self.device is not None:
                self.device.turn(TRACK_ENCODERS.index(encoder_name), increment)
            else:
                self.adjust(TRACK_ENCODERS.index(encoder_name), increment)
            return True
        # Tempo, Swing and Master go on to the page underneath
        return None

    def on_encoder_touched(self, encoder_name: str) -> bool | None:
        return True if encoder_name in TRACK_ENCODERS else None

    def on_encoder_released(self, encoder_name: str) -> bool | None:
        return True if encoder_name in TRACK_ENCODERS else None
