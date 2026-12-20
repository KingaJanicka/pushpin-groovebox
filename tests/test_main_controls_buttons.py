"""The Push's global buttons (issue 221: main_controls_mode was 59% tested)."""
import pytest

import definitions
from modes import main_controls_mode as mc
from modes.main_controls_mode import MainControlsMode


@pytest.fixture
def controls(app):
    active = set()
    app.is_mode_active.side_effect = lambda m: m in active
    app.use_push2_display = True
    app.menu_mode.should_be_enabled.return_value = True
    app.preset_selection_mode.should_be_enabled.return_value = True
    mode = MainControlsMode(app, settings=None)
    mode.active = active
    return mode


def colors(push):
    shown = {}
    for c in push.buttons.set_button_color.call_args_list:
        shown[c.args[0]] = (c.args[1], c.kwargs.get("animation"))
    return shown


@pytest.mark.parametrize("button, opens, closes_to", [
    (mc.SESSION_BUTTON, "set_clip_selection_mode", "clip_selection_mode"),
    (mc.MUTE_BUTTON, "set_mute_mode", "mute_mode"),
])
def test_a_pads_page_button_opens_its_page_then_goes_back_to_the_sequencer(controls, app, button, opens, closes_to):
    assert controls.on_button_pressed(button) is True
    getattr(app, opens).assert_called_once()
    controls.active.add(getattr(app, closes_to))
    controls.on_button_pressed(button)
    app.set_metro_sequencer_mode.assert_called_once()
    assert app.pads_need_update and app.buttons_need_update


@pytest.mark.parametrize("button, toggle", [
    (mc.ADD_TRACK_BUTTON, "toggle_engine_selection_mode"),
    (mc.MIX_BUTTON, "toggle_mixer_mode"),
    (mc.BROWSE_BUTTON, "toggle_preset_selection_mode"),
    (mc.ADD_DEVICE_BUTTON, "toggle_menu_mode"),
])
def test_overlay_buttons_toggle_their_page(controls, app, button, toggle):
    assert controls.on_button_pressed(button) is True
    getattr(app, toggle).assert_called_once()


@pytest.mark.parametrize("button, gate, toggle", [
    (mc.BROWSE_BUTTON, "preset_selection_mode", "toggle_preset_selection_mode"),
    (mc.ADD_DEVICE_BUTTON, "menu_mode", "toggle_menu_mode"),
])
def test_a_disabled_page_isnt_opened_but_the_press_is_kept(controls, app, button, gate, toggle):
    getattr(app, gate).should_be_enabled.return_value = False
    assert controls.on_button_pressed(button) is True
    getattr(app, toggle).assert_not_called()


def test_turning_the_display_off_blanks_it(controls, app, push):
    controls.on_button_pressed(mc.TOGGLE_DISPLAY_BUTTON)
    assert app.use_push2_display is False
    push.display.send_to_display.assert_called_once()
    controls.on_button_pressed(mc.TOGGLE_DISPLAY_BUTTON)
    assert app.use_push2_display is True
    push.display.send_to_display.assert_called_once()        # (nothing sent turning it on)


def test_other_buttons_are_left_to_other_modes(controls):
    assert controls.on_button_pressed("Play") is None


@pytest.mark.parametrize("page, button", [
    ("clip_selection_mode", mc.SESSION_BUTTON),
    ("mute_mode", mc.MUTE_BUTTON),
])
def test_an_open_pads_page_lights_its_button(controls, app, push, page, button):
    controls.update_buttons()
    assert colors(push)[button][0] != definitions.WHITE
    push.reset_mock()
    controls.active.add(getattr(app, page))
    controls.update_buttons()
    assert colors(push)[button][0] == definitions.WHITE


@pytest.mark.parametrize("page, button", [
    ("settings_mode", mc.SETUP_BUTTON),
    ("menu_mode", mc.ADD_DEVICE_BUTTON),
    ("engine_selection_mode", mc.ADD_TRACK_BUTTON),
])
def test_an_open_overlay_blinks_its_button(controls, app, push, page, button):
    controls.active.add(getattr(app, page))
    controls.update_buttons()
    assert colors(push)[button] == (definitions.WHITE, definitions.DEFAULT_ANIMATION)


def test_a_disabled_menu_leaves_add_device_dark(controls, app, push):
    app.menu_mode.should_be_enabled.return_value = False
    controls.update_buttons()
    assert colors(push)[mc.ADD_DEVICE_BUTTON][0] == definitions.BLACK


def test_the_display_button_shows_whether_the_display_is_on(controls, app, push):
    app.use_push2_display = False
    controls.update_buttons()
    assert colors(push)[mc.TOGGLE_DISPLAY_BUTTON][0] == definitions.OFF_BTN_COLOR


def test_note_lights_for_the_sequencer_and_layout_for_the_keyboard(controls, app, push):
    for showing, lit, dim in ((app.metro_sequencer_mode, mc.NOTE_BUTTON, mc.LAYOUT_BUTTON),
                              (app.melodic_mode, mc.LAYOUT_BUTTON, mc.NOTE_BUTTON)):
        app.is_mode_active.side_effect = lambda mode: mode is showing
        controls.update_buttons()
        assert (colors(push)[lit][0], colors(push)[dim][0]) == (definitions.WHITE, definitions.GRAY_DARK)


def test_deactivating_turns_the_buttons_off(controls, push):
    controls.deactivate()
    shown = colors(push)
    assert all(shown[b][0] == definitions.BLACK for b in
               (mc.NOTE_BUTTON, mc.LAYOUT_BUTTON, mc.SETUP_BUTTON, mc.ADD_TRACK_BUTTON, mc.ADD_DEVICE_BUTTON,
                mc.DEVICE_BUTTON, mc.CLIP_BUTTON, mc.MIX_BUTTON))
