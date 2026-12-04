"""Tests for OSCMode - device/slot navigation.

initialize() reads instrument definition JSON off disk and builds Instrument
objects, so it is patched out. A light fake instrument exercises the device and
slot navigation logic. Several methods reach back through ``self.app.osc_mode``,
so the fixture points that at the mode under test.
"""

from __future__ import annotations

from typing import Any
import pytest

from modes.osc_mode import OSCMode


class FakeDevice:
    def __init__(self, label, slot):
        self.label = label
        self.slot = slot
        self.page = None

    def set_page(self, page):
        self.page = page


@pytest.fixture
def fake_instrument():
    osc = FakeDevice("Osc", slot=0)
    filt = FakeDevice("Filter", slot=0)
    amp = FakeDevice("Amp", slot=1)
    inst: Any = type("Inst", (), {})()
    inst.current_devices = [osc, filt, amp]
    inst.devices = [[osc, filt], [amp]]
    inst.devices_modulation = [amp]
    return inst


@pytest.fixture
def osc_mode(app, mocker, fake_instrument):
    mocker.patch.object(OSCMode, "initialize")
    OSCMode.current_device_index_and_page = [0, 0]
    OSCMode.instrument_page = 0
    OSCMode.state = {}
    mode = OSCMode(app, settings=None)
    app.instruments = {"INST1": fake_instrument}
    # Several methods call back through self.app.osc_mode.
    app.osc_mode = mode
    return mode


def test_helpers_delegate(osc_mode):
    assert osc_mode.get_current_instrument_short_name_helper() == "INST1"
    assert osc_mode.get_all_distinct_instrument_short_names_helper() == [
        "INST1",
        "INST2",
    ]


def test_get_current_instrument(osc_mode, fake_instrument):
    assert osc_mode.get_current_instrument() is fake_instrument


def test_page_devices_switch_on_instrument_page(osc_mode, fake_instrument):
    osc_mode.instrument_page = 0
    assert osc_mode.get_current_instrument_page_devices() == fake_instrument.current_devices
    osc_mode.instrument_page = 1
    assert (
        osc_mode.get_current_instrument_page_devices()
        == fake_instrument.devices_modulation
    )


def test_current_device_and_page(osc_mode, fake_instrument):
    osc_mode.current_device_index_and_page = [0, 0]
    device, page = osc_mode.get_current_instrument_device_and_page()
    assert device is fake_instrument.current_devices[0]
    assert page == 0


def test_get_current_slot_devices_sorted_by_label(osc_mode):
    # Current device is in slot 0; that slot holds Osc + Filter, returned sorted.
    devices = osc_mode.get_current_slot_devices()
    assert [d.label for d in devices] == ["Filter", "Osc"]


def test_update_current_device_page_sets_index_and_page(osc_mode, fake_instrument, app):
    osc_mode.current_device_index_and_page = [0, 0]
    osc_mode.update_current_device_page(new_device=1, new_page=2)
    assert osc_mode.current_device_index_and_page == [1, 2]
    # The newly-selected device gets its page set.
    assert fake_instrument.current_devices[1].page == 2
    assert app.buttons_need_update is True


def test_new_instrument_selected_keeps_a_device_the_track_has(osc_mode, app, fake_instrument):
    # A Surge track's second page had a 5th device selected; the new track's has 1
    app.instruments["INST1"] = fake_instrument          # devices_modulation: [amp]
    osc_mode.instrument_page = 1
    osc_mode.current_device_index_and_page = [4, 2]
    osc_mode.new_instrument_selected()
    assert osc_mode.current_device_index_and_page == [0, 0]
    assert osc_mode.instrument_page == 1
    # and the buttons that ask for the current device no longer raise IndexError
    device, _ = osc_mode.get_current_instrument_device_and_page()
    assert device is fake_instrument.devices_modulation[0]


def test_new_instrument_selected_keeps_a_valid_selection(osc_mode):
    osc_mode.instrument_page = 0
    osc_mode.current_device_index_and_page = [2, 1]       # the 3rd of 3 devices, its page 2
    osc_mode.new_instrument_selected()
    assert osc_mode.current_device_index_and_page == [2, 1]


def test_new_instrument_selected_leaves_a_missing_second_page(osc_mode, fake_instrument):
    fake_instrument.devices_modulation = []
    osc_mode.instrument_page = 1
    osc_mode.current_device_index_and_page = [0, 0]
    osc_mode.new_instrument_selected()
    assert osc_mode.instrument_page == 0


# --- upper-row lock lights (#100) ---------------------------------------------

UPPER = OSCMode.upper_row_button_names


def lock_store(slot_with_lock, step=0):
    """SequencerMetro.locks shape: [step*8][slot][param]; one lock at ``slot_with_lock``."""
    locks = [[[None] * 18 for _ in range(17)] for _ in range(64)]
    locks[step * 8][slot_with_lock][3] = 0.5
    return locks


def upper_colors(push):
    return {c.args[0]: c.args[1] for c in push.buttons.set_button_color.call_args_list
            if c.args[0] in UPPER}


@pytest.fixture
def lit(osc_mode, app, push, fake_instrument):
    from unittest.mock import MagicMock
    metro = app.metro_sequencer_mode
    metro.metro_seq_pad_state = {"INST1": {"pitch": []}}
    metro.selected_track = "pitch"
    seq = MagicMock()
    metro.instrument_sequencers = {"INST1": seq}
    osc_mode.get_current_instrument_device = lambda: fake_instrument.current_devices[0]
    fake_instrument.current_devices[0].get_next_prev_pages = lambda: (False, False)
    fake_instrument.devices_modulation[0].get_next_prev_pages = lambda: (False, False)
    osc_mode.get_current_instrument_color_helper = lambda: "track_color"
    app.steps_held = [0]
    return seq


def test_a_held_step_lights_the_device_its_lock_is_on_by_slot(osc_mode, app, push, fake_instrument, lit):
    # Second device row: the only device there is "Amp", slot 1
    osc_mode.instrument_page = 1
    lit.locks = lock_store(slot_with_lock=1)
    osc_mode.update_buttons()
    colors = upper_colors(push)
    assert colors[UPPER[0]] == "white"
    assert all(colors[name] == "black" for name in UPPER[1:])


def test_a_device_without_a_lock_on_the_held_step_keeps_the_track_color(osc_mode, app, push, lit):
    osc_mode.instrument_page = 0
    lit.locks = lock_store(slot_with_lock=1)        # only Amp (third button) has one
    osc_mode.update_buttons()
    colors = upper_colors(push)
    assert [colors[name] for name in UPPER[:3]] == ["track_color", "track_color", "white"]
    assert all(colors[name] == "black" for name in UPPER[3:])


def test_no_step_held_lights_each_device_in_the_track_color(osc_mode, app, push, lit):
    app.steps_held = []
    lit.locks = lock_store(slot_with_lock=0)
    osc_mode.update_buttons()
    colors = upper_colors(push)
    assert [colors[name] for name in UPPER[:3]] == ["track_color"] * 3


# --- the tempo encoder -----------------------------------------------------------

def test_the_tempo_encoder_is_not_passed_on_to_the_device(osc_mode, app):
    import push2_python.constants
    from unittest.mock import MagicMock
    device = MagicMock()
    osc_mode.get_current_instrument_device = lambda: device
    app.steps_held = []
    app.metro_sequencer_mode.show_scale_menu = False
    app.tempo = 120
    osc_mode.on_encoder_rotated(push2_python.constants.ENCODER_TEMPO_ENCODER, 1)
    assert app.tempo == 121
    device.on_encoder_rotated.assert_not_called()
