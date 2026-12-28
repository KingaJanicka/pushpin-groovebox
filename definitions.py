from __future__ import annotations

import push2_python
import colorsys
from os import path, makedirs
from typing import Any

DELAYED_ACTIONS_APPLY_TIME = (
    1.0  # Encoder changes won't be applied until this time has passed since last moved
)

LAYOUT_MELODIC = "lmelodic"
LAYOUT_RHYTHMIC = "lrhythmic"
LAYOUT_SLICES = "lslices"
LAYOUT_SEQUENCER = "lseq"
NOTIFICATION_TIME = 3
# A track's volume readout in its box at the bottom of the display ("Synth Vol: 80"):
# shown while the Swing or Master encoder is touched, and this long after it's
# let go of, or after its last click when no touch came (seconds)
VOLUME_READOUT_AFTER_RELEASE = 0.5
VOLUME_READOUT_AFTER_TURN = 1.5

BLACK_RGB = [0, 0, 0]
GRAY_DARK_RGB = [30, 30, 30]
GRAY_LIGHT_RGB = [180, 180, 180]
GRAY_MID_RGB = [140, 140, 140]
WHITE_RGB = [255, 255, 255]
YELLOW_RGB = [255, 241, 0]
ORANGE_RGB = [255, 140, 0]
RED_RGB = [232, 17, 35]
PINK_RGB = [236, 0, 140]
PURPLE_RGB = [104, 33, 122]
BLUE_RGB = [0, 24, 143]
CYAN_RGB = [0, 188, 242]
TURQUOISE_RGB = [0, 178, 148]
GREEN_RGB = [0, 158, 73]
LIME_RGB = [186, 216, 10]

BLACK = "black"
GRAY_DARK = "gray_dark"
GRAY_LIGHT = "gray_light"
GRAY_MID = "gray_mid"
WHITE = "white"
YELLOW = "yellow"
ORANGE = "orange"
RED = "red"
PINK = "pink"
PURPLE = "purple"
BLUE = "blue"
CYAN = "cyan"
TURQUOISE = "turquoise"
GREEN = "green"
LIME = "lime"

COLORS_NAMES = [
    ORANGE,
    YELLOW,
    TURQUOISE,
    LIME,
    RED,
    PINK,
    PURPLE,
    BLUE,
    CYAN,
    GREEN,
    BLACK,
    GRAY_DARK,
    GRAY_LIGHT,
    WHITE,
    # Last: instrument colours are picked by position in the first 8
    GRAY_MID,
]


def get_color_rgb(color_name: str) -> list[int]:
    return globals().get("{0}_RGB".format(color_name.upper()), [0, 0, 0])


def get_color_rgb_float(color_name: str) -> list[float]:
    return [x / 255 for x in get_color_rgb(color_name)]


# Dimmed colours that aren't just their colour scaled down. The Push's LEDs lean
# green when dim: orange at 0.35 keeps its red:green ratio on paper, (89, 49, 0),
# but lights up green (issue 233), so it has less green.
DARKER1_RGB = {ORANGE: [89, 28, 0]}

# Create darker1, darker2, bright and muted versions of each color in COLOR_NAMES, add new colors back to COLOR_NAMES
to_add_in_color_names = []
for name in COLORS_NAMES:

    # Create darker 1
    color_mod = 0.35  # < 1 means make colour darker, > 1 means make colour brighter
    c = colorsys.rgb_to_hls(*get_color_rgb_float(name))
    darker_color = colorsys.hls_to_rgb(c[0], max(0, min(1, color_mod * c[1])), c[2])
    new_color_name = f"{name}_darker1"
    globals()[new_color_name.upper()] = new_color_name
    if new_color_name not in COLORS_NAMES:
        to_add_in_color_names.append(new_color_name)
    new_color_rgb_name = f"{name}_darker1_rgb"
    globals()[new_color_rgb_name.upper()] = DARKER1_RGB.get(name, [c * 255 for c in darker_color])

    # Create darker 2
    color_mod = 0.05  # < 1 means make colour darker, > 1 means make colour brighter
    c = colorsys.rgb_to_hls(*get_color_rgb_float(name))
    darker_color = colorsys.hls_to_rgb(c[0], max(0, min(1, color_mod * c[1])), c[2])
    new_color_name = f"{name}_darker2"
    globals()[new_color_name.upper()] = new_color_name
    if new_color_name not in COLORS_NAMES:
        to_add_in_color_names.append(new_color_name)
    new_color_rgb_name = f"{name}_darker2_rgb"
    globals()[new_color_rgb_name.upper()] = list([c * 255 for c in darker_color])

    # Create bright: the same hue at the LEDs' full brightness (its strongest
    # channel at 255); a colour already at full brightness, or black, is unchanged
    rgb = get_color_rgb(name)
    scale = 255 / max(rgb) if max(rgb) > 0 else 1
    new_color_name = f"{name}_bright"
    globals()[new_color_name.upper()] = new_color_name
    if new_color_name not in COLORS_NAMES:
        to_add_in_color_names.append(new_color_name)
    globals()[f"{name}_bright_rgb".upper()] = [round(v * scale) for v in rgb]

    # Create muted: that at 15 %, for a track button that has to look off next to
    # the bright ones (darker1 of yellow or lime still looks lit). Where darker1
    # has a hand-made hue, the same one.
    r, g, b = DARKER1_RGB.get(name, rgb)
    scale = 0.15 * 255 / max(r, g, b) if max(r, g, b) > 0 else 1
    new_color_name = f"{name}_muted"
    globals()[new_color_name.upper()] = new_color_name
    if new_color_name not in COLORS_NAMES:
        to_add_in_color_names.append(new_color_name)
    globals()[f"{name}_muted_rgb".upper()] = [round(v * scale) for v in (r, g, b)]

COLORS_NAMES += to_add_in_color_names  # Update list of color names with darkified versiond of existing colors

FONT_COLOR_DELAYED_ACTIONS = ORANGE
FONT_COLOR_DISABLED = GRAY_LIGHT
OFF_BTN_COLOR = GRAY_DARK
NOTE_ON_COLOR = GREEN

DEFAULT_ANIMATION = push2_python.constants.ANIMATION_PULSING_QUARTER
DEFINITIONS_FOLDER = "definitions"
INSTRUMENT_DEFINITION_FOLDER = DEFINITIONS_FOLDER +"/"+"instrument_definitions"
DEVICE_DEFINITION_FOLDER = DEFINITIONS_FOLDER +"/"+"device_definitions"
EFFECT_DEFINITION_FOLDER = DEFINITIONS_FOLDER +"/"+"effect_definitions"
MODULATION_DEFINITIONS_FOLDER = DEFINITIONS_FOLDER +"/"+"modulation_definitions"
INSTRUMENT_LISTING_PATH = "definitions/instrument_listing.json"
# mono2k's device pages (every track's mono2k voice; see modes/instrument.py)
M2K_DEFINITION_FOLDER = "engines/m2k/definitions"
SURGE_XT_ROOT = (
    f"{path.expanduser('~')}/.local/share/surge-xt"
    if path.isdir(f"{path.expanduser('~')}/.local/share/surge-xt")
    else "/usr/share/surge-xt"
)
FACTORY_PATCHES_FOLDER = f"{SURGE_XT_ROOT}/patches_factory"
THIRD_PARTY_PATCHES_FOLDER = f"{SURGE_XT_ROOT}/patches_3rdparty"
USER_PATCHES_FOLDER = f"{path.expanduser('~')}/Documents/Surge XT/Patches"
USER_CONFIG_FOLDER = f"{path.expanduser('~')}/.local/share/pushpin"

# makedirs, not mkdir: on a fresh Lite image (no desktop login) ~/.local/share
# doesn't exist yet, and a plain mkdir crashed the app on import.
makedirs(USER_CONFIG_FOLDER, exist_ok=True)

SURGE_STATE_FOLDER = f"{path.expanduser('~')}/s/music_devices/pushpin-groovebox/surge_state" # Root is ~/Documents/Surge XT/Patches
# mono2k sounds (m2k_state.py): each track's 8 preset slots, and presets saved
# with "Save to New" (the browser's User folder)
M2K_STATE_FOLDER = f"{USER_CONFIG_FOLDER}/m2k_state"
M2K_USER_PRESETS_FOLDER = f"{USER_CONFIG_FOLDER}/m2k_presets"

TRACK_NAMES_METRO = [
    "pitch",
    "octave",
    "velocity",
    "gate",
    "mutes_skips",
    "lock_scale",
    "aux_3",
    "aux_4",
]

DEFAULT_GLOBAL_TEMPO = 120


def track_label(name: str) -> str:
    """A track as the Push shows it: "Pushpin 0".."Pushpin 7" (the names its MIDI ports, saved sequences and sounds
    are keyed by) as "Trk 1".."Trk 8", as the LFO's and the feedback's track menus count them. Anything else (an
    Overwitch source) as it is."""
    prefix = "Pushpin "
    if name.startswith(prefix) and name[len(prefix):].isdigit():
        return f"Trk {int(name[len(prefix):]) + 1}"
    return name


class ActionRefused(Exception):
    """An action that can't be done, and why, in words for the player."""


class PyshaMode(object):
    """ """

    name: str = ""
    xor_group: str | None = None

    def __init__(self, app: Any, settings: dict[str, Any] | None = None) -> None:
        self.app = app
        self.initialize(settings=settings)

    @property
    def push(self) -> Any:
        return self.app.push

    def initialize(self, settings: dict[str, Any] | None = None) -> None:
        pass

    def get_settings_to_save(self) -> dict[str, Any]:
        return {}

    # Shortcuts to the instrument selection, for every mode
    def get_current_instrument_short_name_helper(self) -> str:
        return self.app.instrument_selection_mode.get_current_instrument_short_name()

    def get_all_distinct_instrument_short_names_helper(self) -> list[str]:
        return self.app.instrument_selection_mode.get_all_distinct_instrument_short_names()

    def get_current_instrument_color_helper(self) -> str:
        return self.app.instrument_selection_mode.get_current_instrument_color()

    def activate(self) -> None:
        pass

    def deactivate(self) -> None:
        pass

    def check_for_delayed_actions(self) -> None:
        pass

    def on_midi_in(self, msg: Any, source: Any = None) -> None:
        pass

    def update_pads(self) -> None:
        pass

    def update_buttons(self) -> None:
        pass

    def update_display(self, ctx: Any, w: int, h: int) -> None:
        pass

    # Push2 action callbacks (these methods should return True if some action was carried out, otherwise return None)
    def on_encoder_rotated(self, encoder_name: str, increment: int) -> None:
        pass

    def on_encoder_touched(self, encoder_name: str) -> None:
        pass

    def on_encoder_released(self, encoder_name: str) -> None:
        pass

    def on_button_pressed(self, button_name: str) -> None:
        pass

    def on_button_released(self, button_name: str) -> None:
        pass

    def on_pad_pressed(self, pad_n: int, pad_ij: tuple[int, int], velocity: int) -> None:
        pass

    def on_pad_released(self, pad_n: int, pad_ij: tuple[int, int], velocity: int) -> None:
        pass

    def on_pad_aftertouch(self, pad_n: int, pad_ij: tuple[int, int], velocity: int) -> None:
        pass

    def on_touchstrip(self, value: int) -> None:
        pass

    def on_sustain_pedal(self, sustain_on: bool) -> None:
        pass
