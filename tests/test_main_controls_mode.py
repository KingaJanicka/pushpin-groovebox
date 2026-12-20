"""Tests for MainControlsMode - the top-row transport/navigation buttons."""

import push2_python.constants

from modes.main_controls_mode import MainControlsMode


def make_mode(app):
    return MainControlsMode(app, settings=None)


def test_note_button_always_goes_to_the_sequencer(app):
    """It used to switch to the keyboard from there, easily by accident (#246)."""
    app.is_mode_active.side_effect = lambda m: m is app.metro_sequencer_mode
    mode = make_mode(app)
    assert mode.on_button_pressed(push2_python.constants.BUTTON_NOTE) is True
    app.set_metro_sequencer_mode.assert_called_once()
    app.set_melodic_mode.assert_not_called()
    assert app.pads_need_update is True
    assert app.buttons_need_update is True


def test_setup_button_toggles_settings(app):
    mode = make_mode(app)
    assert mode.on_button_pressed(push2_python.constants.BUTTON_SETUP) is True
    app.toggle_and_rotate_settings_mode.assert_called_once()


def test_mute_button_enters_mute_mode_when_inactive(app):
    app.is_mode_active.return_value = False
    mode = make_mode(app)
    assert mode.on_button_pressed(push2_python.constants.BUTTON_MUTE) is True
    app.set_mute_mode.assert_called_once()


def test_toggle_display_button_flips_flag(app):
    app.use_push2_display = True
    mode = make_mode(app)
    assert mode.on_button_pressed(push2_python.constants.BUTTON_USER) is True
    assert app.use_push2_display is False


def test_update_buttons_smoke(app, push):
    app.is_mode_active.return_value = False
    app.use_push2_display = True
    app.menu_mode.should_be_enabled.return_value = True
    mode = make_mode(app)
    mode.update_buttons()
    assert push.buttons.set_button_color.called


def _active(*modes):
    return lambda mode: any(mode is m for m in modes)


def test_device_button_closes_mixer(app):
    app.is_mode_active.side_effect = _active(app.mixer_mode)
    mode = make_mode(app)
    assert mode.on_button_pressed(push2_python.constants.BUTTON_DEVICE) is True
    app.toggle_mixer_mode.assert_called_once()
    app.toggle_preset_selection_mode.assert_not_called()


def test_device_button_closes_preset_browser(app):
    app.is_mode_active.side_effect = _active(app.preset_selection_mode)
    mode = make_mode(app)
    assert mode.on_button_pressed(push2_python.constants.BUTTON_DEVICE) is True
    app.toggle_preset_selection_mode.assert_called_once()
    app.toggle_mixer_mode.assert_not_called()


def test_device_button_closes_mixer_over_preset_browser(app):
    app.is_mode_active.side_effect = _active(app.mixer_mode, app.preset_selection_mode)
    mode = make_mode(app)
    assert mode.on_button_pressed(push2_python.constants.BUTTON_DEVICE) is True
    app.toggle_mixer_mode.assert_called_once()
    app.toggle_preset_selection_mode.assert_called_once()


def test_device_button_on_device_pages_changes_nothing(app):
    app.is_mode_active.side_effect = _active()
    mode = make_mode(app)
    assert mode.on_button_pressed(push2_python.constants.BUTTON_DEVICE) is True
    app.toggle_mixer_mode.assert_not_called()
    app.toggle_preset_selection_mode.assert_not_called()


def test_the_tab_on_the_display_is_bright_and_the_other_two_dim(app, push):
    import definitions
    from modes.main_controls_mode import BROWSE_BUTTON, DEVICE_BUTTON, MIX_BUTTON

    mode = make_mode(app)
    for active, bright in (
        ([], DEVICE_BUTTON),
        ([app.mixer_mode], MIX_BUTTON),
        ([app.preset_selection_mode], BROWSE_BUTTON),
        ([app.mixer_mode, app.preset_selection_mode], MIX_BUTTON),        # the mixer is on top
    ):
        push.buttons.set_button_color.reset_mock()
        app.is_mode_active.side_effect = _active(*active)
        mode.update_buttons()
        shown = {c.args[0]: c.args[1] for c in push.buttons.set_button_color.call_args_list}
        for button in (DEVICE_BUTTON, MIX_BUTTON, BROWSE_BUTTON):
            assert shown[button] == (definitions.WHITE if button == bright else definitions.OFF_BTN_COLOR)
