"""The pads-mode stack in PyshaApp (issue 184).

previously_active_mode_for_xor_group is a dict of xor group -> the mode that
was active before. Opening the ADD DEVICE menu used to replace the dict with a
mode, so a later long-press of BROWSE (unset_preset_selection_mode) raised
AttributeError and left the pads with no mode.
"""
from unittest.mock import MagicMock

import pytest

from app import PyshaApp


def pads_mode(name):
    return MagicMock(name=name, xor_group="pads")


@pytest.fixture
def pysha():
    app = PyshaApp.__new__(PyshaApp)
    app.previously_active_mode_for_xor_group = {}
    app.metro_sequencer_mode = pads_mode("metro")
    app.preset_selection_mode = pads_mode("presets")
    app.menu_mode = MagicMock(name="menu", xor_group=None)
    app.osc_mode = MagicMock(name="osc", xor_group=None)
    app.active_modes = [app.osc_mode, app.metro_sequencer_mode]
    return app


def test_opening_and_closing_the_menu_keeps_the_history_a_dict(pysha):
    pysha.toggle_menu_mode()
    pysha.toggle_menu_mode()
    assert isinstance(pysha.previously_active_mode_for_xor_group, dict)


def test_browse_long_press_after_the_menu_goes_back_to_the_sequencer(pysha):
    pysha.toggle_menu_mode()
    pysha.toggle_menu_mode()
    pysha.set_preset_selection_mode()
    assert pysha.previously_active_mode_for_xor_group == {"pads": pysha.metro_sequencer_mode}
    pysha.preset_selection_mode.deactivate.reset_mock()   # (opening the menu deactivates it too)

    pysha.unset_preset_selection_mode()

    assert pysha.preset_selection_mode not in pysha.active_modes
    assert pysha.metro_sequencer_mode in pysha.active_modes
    pysha.preset_selection_mode.deactivate.assert_called_once()


def test_setting_a_pads_mode_replaces_the_one_in_its_group(pysha):
    pysha.set_preset_selection_mode()
    assert pysha.metro_sequencer_mode not in pysha.active_modes
    assert pysha.active_modes[-1] is pysha.preset_selection_mode
    assert pysha.osc_mode in pysha.active_modes
    pysha.metro_sequencer_mode.deactivate.assert_called_once()


def test_a_mode_without_an_xor_group_is_left_alone(pysha):
    plain = object.__new__(object)          # no xor_group attribute at all
    pysha.active_modes.append(plain)
    pysha.set_preset_selection_mode()
    assert plain in pysha.active_modes


def test_each_app_has_its_own_history():
    assert "previously_active_mode_for_xor_group" not in vars(PyshaApp)
