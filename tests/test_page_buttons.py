"""Every order of the page buttons leaves a sane stack of modes.

The real button handling (MainControlsMode, and the ADD TRACK menu's and the
mixer's own) on the real PyshaApp toggles; the pages themselves are stand-ins.
"""
import itertools
from unittest.mock import MagicMock

import push2_python.constants as B
import pytest

from app import PyshaApp
from modes.engine_selection_mode import EngineSelectionMode
from modes.main_controls_mode import MainControlsMode
from modes.mixer_mode import MixerMode

BROWSE, ADD_TRACK, ADD_DEVICE = B.BUTTON_BROWSE, B.BUTTON_ADD_TRACK, B.BUTTON_ADD_DEVICE
SESSION, NOTE, LAYOUT, MUTE, DEVICE, MIX = B.BUTTON_SESSION, B.BUTTON_NOTE, B.BUTTON_LAYOUT, B.BUTTON_MUTE, B.BUTTON_DEVICE, B.BUTTON_MIX
SCALE = B.BUTTON_SCALE
PAGE_BUTTONS = [BROWSE, ADD_TRACK, ADD_DEVICE, SESSION, NOTE, LAYOUT, SCALE, MUTE, DEVICE, MIX]


class Page:
    """A page: what's called on it, and no button of its own."""

    def __init__(self, name, xor_group=None):
        self.name, self.xor_group, self.showing = name, xor_group, False

    def __repr__(self):
        return self.name

    def should_be_enabled(self):
        return True

    def activate(self):
        self.showing = True

    def deactivate(self):
        self.showing = False
        self.show_scale_menu = False            # (the sequencer's, whose page it is)

    show_scale_menu = False

    def set_scale_menu(self, shown):
        self.show_scale_menu = shown

    def save_all_presets_to_state(self):
        """(the preset page's: the menu saves the sounds as it opens)"""

    def on_button_pressed(self, button):
        return None


@pytest.fixture
def make_app(mocker):
    mocker.patch.object(MixerMode, "device", None)
    mocker.patch.object(MixerMode, "activate")
    mocker.patch.object(MixerMode, "deactivate")
    mocker.patch.object(EngineSelectionMode, "activate")
    mocker.patch.object(EngineSelectionMode, "deactivate")

    def make():
        app = PyshaApp.__new__(PyshaApp)
        app.live_record = MagicMock()
        app.previously_active_mode_for_xor_group = {}
        app.push = MagicMock()
        app.instruments = {}
        app.instrument_selection_mode = MagicMock()
        for name in ("metro_sequencer", "melodic", "clip_selection", "preset_selection", "mute"):
            setattr(app, f"{name}_mode", Page(name, "pads"))
        app.osc_mode, app.menu_mode, app.settings_mode = Page("osc"), Page("menu"), Page("settings")
        app.main_controls_mode = MainControlsMode.__new__(MainControlsMode)
        app.engine_selection_mode = EngineSelectionMode.__new__(EngineSelectionMode)
        app.mixer_mode = MixerMode.__new__(MixerMode)
        for mode in (app.main_controls_mode, app.engine_selection_mode, app.mixer_mode):
            mode.app = app
        app.active_modes = [app.main_controls_mode, app.osc_mode, app.metro_sequencer_mode]
        app.osc_mode.activate()
        app.metro_sequencer_mode.activate()
        return app

    return make


def press(app, *buttons):
    for button in buttons:
        for mode in app.active_modes[::-1]:
            if mode.on_button_pressed(button):
                break


def problem(app):
    """What's wrong with the stack, or None."""
    modes = app.active_modes
    if len(modes) != len(set(map(id, modes))):
        return "a mode twice"
    presets = app.preset_selection_mode in modes
    if (app.osc_mode in modes) == presets:
        return "the device pages and the presets, or neither"
    pads = [m for m in modes if getattr(m, "xor_group", None) == "pads" and m is not app.preset_selection_mode]
    if len(pads) != 1:
        return f"pads modes: {pads}"
    if app.engine_selection_mode in modes and modes[-1] is not app.engine_selection_mode:
        return "the ADD TRACK menu under a page"
    top = app.preset_selection_mode if presets else pads[0]
    if not top.showing:
        return f"{top} gets the pads but isn't showing"
    if [m for m in (app.metro_sequencer_mode, app.melodic_mode, app.clip_selection_mode, app.mute_mode,
                    app.preset_selection_mode) if m.showing] != [top]:
        return f"more than {top} is showing"
    return None


def test_every_order_of_the_page_buttons_leaves_a_sane_stack(make_app):
    broken = {}
    for length in (1, 2, 3, 4):
        for buttons in itertools.product(PAGE_BUTTONS, repeat=length):
            if any(buttons[:n] in broken for n in range(1, length)):
                continue                                     # (a shorter one already shows it)
            app = make_app()
            press(app, *buttons)
            why = problem(app)
            if why:
                broken[buttons] = why
    assert not broken, "\n".join(f"{b}: {why}" for b, why in broken.items())


def test_browse_over_the_add_track_menu_goes_back_to_the_presets(make_app):
    app = make_app()
    press(app, BROWSE, ADD_TRACK, BROWSE)
    assert app.engine_selection_mode not in app.active_modes
    assert app.preset_selection_mode in app.active_modes
    press(app, BROWSE)
    assert app.active_modes == [app.main_controls_mode, app.metro_sequencer_mode, app.osc_mode]


@pytest.mark.parametrize("before", [(), (NOTE,), (LAYOUT,), (SESSION,), (MUTE,), (BROWSE,), (LAYOUT, BROWSE), (MIX,)])
def test_note_shows_the_sequencer_and_layout_the_keyboard_from_anywhere(make_app, before):
    """Pressed again, they stay: neither button switches to the other's page."""
    for button, page, other in ((NOTE, "metro_sequencer_mode", "melodic_mode"),
                                (LAYOUT, "melodic_mode", "metro_sequencer_mode")):
        app = make_app()
        press(app, *before)
        for _ in range(3):
            press(app, button)
            assert getattr(app, page).showing and not getattr(app, other).showing


@pytest.mark.parametrize("before", [(), (NOTE,), (LAYOUT,), (SESSION,), (MUTE,), (BROWSE,), (LAYOUT, BROWSE), (MIX,),
                                    (ADD_TRACK,), (ADD_DEVICE,), (BROWSE, MIX), (SCALE, MIX), (SCALE, ADD_TRACK),
                                    (SCALE, ADD_DEVICE)])
def test_scale_opens_the_sequencers_timing_page_from_anywhere(make_app, before):
    app = make_app()
    press(app, *before, SCALE)
    assert app.metro_sequencer_mode.showing and app.metro_sequencer_mode.show_scale_menu
    assert set(app.active_modes) == {app.main_controls_mode, app.osc_mode, app.metro_sequencer_mode}
    press(app, SCALE)                                        # on the page itself: closed
    assert app.metro_sequencer_mode.showing and not app.metro_sequencer_mode.show_scale_menu


@pytest.mark.parametrize("button, page", [(MIX, "mixer_mode"), (ADD_TRACK, "engine_selection_mode"),
                                          (ADD_DEVICE, "menu_mode"), (B.BUTTON_SETUP, "settings_mode")])
def test_a_page_opened_over_the_scale_menu_closes_it(make_app, button, page):
    """It's drawn on top of every page, and hid the mixer whose faders the knobs turned."""
    app = make_app()
    press(app, SCALE, button)
    assert getattr(app, page) in app.active_modes
    assert app.metro_sequencer_mode.showing and not app.metro_sequencer_mode.show_scale_menu


def test_scale_closes_the_settings(make_app):
    app = make_app()
    app.active_modes.append(app.settings_mode)
    press(app, SCALE)
    assert app.settings_mode not in app.active_modes and app.metro_sequencer_mode.show_scale_menu


@pytest.mark.parametrize("button, page", [(SESSION, "clip_selection_mode"), (MUTE, "mute_mode")])
def test_a_page_under_the_presets_opens_rather_than_closes(make_app, button, page):
    app = make_app()
    press(app, button, BROWSE, button)
    assert getattr(app, page).showing and app.preset_selection_mode not in app.active_modes
    press(app, button)                                       # and then closes, as before
    assert app.metro_sequencer_mode.showing


@pytest.mark.parametrize("under", [SESSION, MUTE, LAYOUT])
def test_only_the_page_on_top_draws_the_pads(make_app, under):
    """Pushpin redraws the pads on every sequencer step: the page under the
    presets drew too, and the pads flickered between the two."""
    app = make_app()
    drawn = []
    for mode in (app.metro_sequencer_mode, app.melodic_mode, app.clip_selection_mode, app.mute_mode,
                 app.preset_selection_mode, app.osc_mode, app.menu_mode):
        mode.update_pads = lambda mode=mode: drawn.append(mode)
    press(app, under)
    page = next(m for m in app.active_modes if getattr(m, "xor_group", None) == "pads")
    app.update_push2_pads()
    assert page in drawn
    press(app, BROWSE)
    drawn.clear()
    app.update_push2_pads()
    assert [m for m in drawn if m.xor_group == "pads"] == [app.preset_selection_mode]
    press(app, BROWSE)
    drawn.clear()
    app.update_push2_pads()
    assert [m for m in drawn if m.xor_group == "pads"] == [page]
