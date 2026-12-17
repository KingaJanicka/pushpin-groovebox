from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

from modes.osc_device import OSCDevice
from osc_controls import ACCEL_SLOW, scale_value
from pythonosc.udp_client import SimpleUDPClient
from pythonosc.dispatcher import Dispatcher
import push2_python

nested_switch_groups_menu_fixture = {
    "device_name": "Filter B",
    "init": [],
    "controls": [
        {
            "$type": "control-range",
            "label": "Shape R",
            "address": "/param/a/feg/release_shape",
            "min": 0,
            "max": 2,
        },
        {"$type": "control-spacer"},
        {
            "$type": "control-switch",
            "groups": [
                {
                    "$type": "group",
                    "label": "Sh. Cat",
                    "controls": [
                        {
                            "$type": "control-menu",
                            "items": [
                                {
                                    "$type": "menu-item",
                                    "label": "Off",
                                    "onselect": {
                                        "$type": "message",
                                        "$comment": "Off",
                                        "address": "/param/a/waveshaper/type",
                                        "value": 0,
                                    },
                                }
                            ],
                        },
                        {
                            "$type": "control-menu",
                            "items": [
                                {
                                    "$type": "menu-item",
                                    "label": "Soft",
                                    "onselect": {
                                        "$type": "message",
                                        "$comment": "Soft",
                                        "address": "/param/a/waveshaper/type",
                                        "value": 1,
                                    },
                                },
                                {
                                    "$type": "menu-item",
                                    "label": "Med",
                                    "onselect": {
                                        "$type": "message",
                                        "$comment": "Med",
                                        "address": "/param/a/waveshaper/type",
                                        "value": 40,
                                    },
                                },
                                {
                                    "$type": "menu-item",
                                    "label": "Hard",
                                    "onselect": {
                                        "$type": "message",
                                        "$comment": "Hard",
                                        "address": "/param/a/waveshaper/type",
                                        "value": 2,
                                    },
                                },
                                {
                                    "$type": "menu-item",
                                    "label": "Asymm.",
                                    "onselect": {
                                        "$type": "message",
                                        "$comment": "Asymm.",
                                        "address": "/param/a/waveshaper/type",
                                        "value": 3,
                                    },
                                },
                                {
                                    "$type": "menu-item",
                                    "label": "OJD",
                                    "onselect": {
                                        "$type": "message",
                                        "$comment": "OJD",
                                        "address": "/param/a/waveshaper/type",
                                        "value": 41,
                                    },
                                },
                            ],
                        },
                    ],
                },
                {
                    "$type": "group",
                    "controls": [
                        {
                            "$type": "control-menu",
                            "items": [
                                {
                                    "$type": "menu-item",
                                    "label": "Sine",
                                    "onselect": {
                                        "$type": "message",
                                        "$comment": "Sine",
                                        "address": "/param/a/waveshaper/type",
                                        "value": 4,
                                    },
                                },
                                {
                                    "$type": "menu-item",
                                    "label": "Digital",
                                    "onselect": {
                                        "$type": "message",
                                        "$comment": "Digital",
                                        "address": "/param/a/waveshaper/type",
                                        "value": 5,
                                    },
                                },
                            ],
                        },
                    ],
                },
            ],
        },
    ],
}


def test_OSCDevice(mocker):
    # prepare
    mocker.patch("pythonosc.udp_client.SimpleUDPClient.send_message")
    mocker.patch("pythonosc.dispatcher.Dispatcher.map")

    client: Any = SimpleUDPClient("127.0.0.1", 9999)
    dispatcher = Dispatcher()
    osc = {"client": client, "server": None, "dispatcher": dispatcher}

    # OSCDevice is now a PyshaMode-style object: it needs an `app` plus the
    # in/out OSC ports as keyword args. Encoder handling is also gated on the
    # sequencer modes' `disable_controls` flags, so those must be False.
    app = MagicMock(name="app")
    app.metro_sequencer_mode.disable_controls = False

    # test
    device = OSCDevice(
        nested_switch_groups_menu_fixture,
        osc,
        app=app,
        osc_in_port=9000,
        osc_out_port=9001,
    )
    switch = device.controls[2]

    # assert
    assert switch.label == "Sh. Cat"
    assert (
        len(device.controls) == 3
    ), "Should spawn 3 controls (1 range, 1 spacer, 1 switch)"

    # First encoder drives the range control. A single click from rest is a
    # fine step (knob acceleration): ACCEL_SLOW of the normal click.
    device.on_encoder_rotated(push2_python.constants.ENCODER_TRACK1_ENCODER, 1)
    client.send_message.assert_any_call(
        "/param/a/feg/release_shape", round(ACCEL_SLOW * scale_value(1, 0, 2), 4)
    )

    # Spacer (encoder 2) shouldn't throw when rotated.
    device.on_encoder_rotated(push2_python.constants.ENCODER_TRACK2_ENCODER, -1)

    # The switch is encoder 3. A large increment is needed to advance the
    # integer group index (each click only nudges it fractionally).
    device.on_encoder_rotated(push2_python.constants.ENCODER_TRACK3_ENCODER, 64)
    active_group = switch.get_active_group()
    assert int(switch.value) == 1, "Switch should advance to the second group"
    assert active_group == switch.groups[1], "Can get active group"

    # After switching groups, encoder 4 maps to that group's menu. A large
    # increment saturates it to the last item ("Digital").
    device.on_encoder_rotated(push2_python.constants.ENCODER_TRACK4_ENCODER, 127)
    menu = active_group.controls[0]
    assert menu.label == "Digital", "Menu should take the label of the chosen element"
    client.send_message.assert_any_call("/param/a/waveshaper/type", 5.0)


bonkers_paging_fixture = {
    "device_name": "paging test",
    "init": [],
    "controls": [
        {
            "$type": "control-range",
            "label": "A",
            "address": "/a",
            "min": 0.0,
            "max": 1.0,
        },
        {
            "$type": "control-range",
            "label": "B",
            "address": "/b",
            "min": 0.0,
            "max": 1.0,
        },
        {
            "$type": "control-range",
            "label": "C",
            "address": "/c",
            "min": 0.0,
            "max": 1.0,
        },
        {
            "$type": "control-range",
            "label": "D",
            "address": "/d",
            "min": 0.0,
            "max": 1.0,
        },
        {
            "$type": "control-range",
            "label": "E",
            "address": "/e",
            "min": 0.0,
            "max": 1.0,
        },
        {
            "$type": "control-range",
            "label": "F",
            "address": "/f",
            "min": 0.0,
            "max": 1.0,
        },
        {
            "$type": "control-range",
            "label": "G",
            "address": "/g",
            "min": 0.0,
            "max": 1.0,
        },
        {
            "$type": "control-range",
            "label": "H",
            "address": "/h",
            "min": 0.0,
            "max": 1.0,
        },
        {
            "$type": "control-range",
            "label": "I",
            "address": "/i",
            "min": 0.0,
            "max": 1.0,
        },
        {
            "$type": "control-range",
            "label": "J",
            "address": "/j",
            "min": 0.0,
            "max": 1.0,
        },
        {
            "$type": "control-range",
            "label": "K",
            "address": "/k",
            "min": 0.0,
            "max": 1.0,
        },
        {
            "$type": "control-range",
            "label": "L",
            "address": "/l",
            "min": 0.0,
            "max": 1.0,
        },
        {
            "$type": "control-range",
            "label": "M",
            "address": "/m",
            "min": 0.0,
            "max": 1.0,
        },
        {
            "$type": "control-range",
            "label": "N",
            "address": "/n",
            "min": 0.0,
            "max": 1.0,
        },
        {
            "$type": "control-range",
            "label": "O",
            "address": "/o",
            "min": 0.0,
            "max": 1.0,
        },
        {
            "$type": "control-range",
            "label": "P",
            "address": "/p",
            "min": 0.0,
            "max": 1.0,
        },
        {
            "$type": "control-range",
            "label": "Q",
            "address": "/q",
            "min": 0.0,
            "max": 1.0,
        },
        {
            "$type": "control-range",
            "label": "R",
            "address": "/r",
            "min": 0.0,
            "max": 1.0,
        },
        {
            "$type": "control-range",
            "label": "S",
            "address": "/s",
            "min": 0.0,
            "max": 1.0,
        },
        {
            "$type": "control-range",
            "label": "T",
            "address": "/t",
            "min": 0.0,
            "max": 1.0,
        },
        {
            "$type": "control-range",
            "label": "U",
            "address": "/u",
            "min": 0.0,
            "max": 1.0,
        },
        {
            "$type": "control-switch",
            "groups": [
                {
                    "$type": "group",
                    "label": "page 1",
                    "controls": [
                        {
                            "$type": "control-range",
                            "label": "AA",
                            "address": "/aa",
                            "min": 0.0,
                            "max": 1.0,
                        },
                        {
                            "$type": "control-range",
                            "label": "BB",
                            "address": "/bb",
                            "min": 0.0,
                            "max": 1.0,
                        },
                        {
                            "$type": "control-range",
                            "label": "CC",
                            "address": "/cc",
                            "min": 0.0,
                            "max": 1.0,
                        },
                    ],
                },
                {
                    "$type": "group",
                    "label": "page 2",
                    "controls": [
                        {
                            "$type": "control-range",
                            "label": "DD",
                            "address": "/dd",
                            "min": 0.0,
                            "max": 1.0,
                        },
                        {
                            "$type": "control-range",
                            "label": "EE",
                            "address": "/ee",
                            "min": 0.0,
                            "max": 1.0,
                        },
                        {
                            "$type": "control-range",
                            "label": "FF",
                            "address": "/ff",
                            "min": 0.0,
                            "max": 1.0,
                        },
                    ],
                },
                {
                    "$type": "group",
                    "label": "page 3",
                    "controls": [
                        {
                            "$type": "control-range",
                            "label": "GG",
                            "address": "/gg",
                            "min": 0.0,
                            "max": 1.0,
                        },
                        {
                            "$type": "control-range",
                            "label": "HH",
                            "address": "/hh",
                            "min": 0.0,
                            "max": 1.0,
                        },
                        {
                            "$type": "control-range",
                            "label": "II",
                            "address": "/ii",
                            "min": 0.0,
                            "max": 1.0,
                        },
                    ],
                },
            ],
        },
        {
            "$type": "control-range",
            "label": "V",
            "address": "/v",
            "min": 0.0,
            "max": 1.0,
        },
        {
            "$type": "control-range",
            "label": "W",
            "address": "/w",
            "min": 0.0,
            "max": 1.0,
        },
        {"$type": "control-spacer"},
        {
            "$type": "control-range",
            "label": "X",
            "address": "/x",
            "min": 0.0,
            "max": 1.0,
        },
        {"$type": "control-spacer"},
        {
            "$type": "control-range",
            "label": "Y",
            "address": "/y",
            "min": 0.0,
            "max": 1.0,
        },
        {"$type": "control-spacer"},
        {
            "$type": "control-range",
            "label": "Z",
            "address": "/z",
            "min": 0.0,
            "max": 1.0,
        },
    ],
}


def test_that_bit_of_logic_in_oscdevice(mocker):
    # prepare
    mocker.patch("pythonosc.udp_client.SimpleUDPClient.send_message")
    mocker.patch("pythonosc.dispatcher.Dispatcher.map")

    client: Any = SimpleUDPClient("127.0.0.1", 9999)
    dispatcher = Dispatcher()
    osc = {"client": client, "server": None, "dispatcher": dispatcher}

    app = MagicMock(name="app")

    # test
    device = OSCDevice(
        bonkers_paging_fixture,
        osc,
        app=app,
        osc_in_port=9000,
        osc_out_port=9001,
    )

    visible = [control.label for control in device.get_visible_controls()]

    assert visible == ["A", "B", "C", "D", "E", "F", "G", "H"], "first page is visible"

    device.set_page(0)

    assert visible == [
        "A",
        "B",
        "C",
        "D",
        "E",
        "F",
        "G",
        "H",
    ], "first page is STILL visible"

    device.set_page(1)
    visible = [control.label for control in device.get_visible_controls()]

    assert visible == ["I", "J", "K", "L", "M", "N", "O", "P"], "second page is visible"

    device.set_page(2)
    visible = [control.label for control in device.get_visible_controls()]

    assert visible == [
        "Q",
        "R",
        "S",
        "T",
        "U",
        "",
        "",
        "",
    ], "third page is visible but too small to accommodate group"

    device.set_page(3)
    visible = [control.label for control in device.get_visible_controls()]

    assert visible == [
        "page 1",
        "AA",
        "BB",
        "CC",
        "V",
        "W",
        "",
        "X",
    ], "Should display groups and spacers"

    device.set_page(4)
    visible = [control.label for control in device.get_visible_controls()]

    assert visible == [
        "",
        "Y",
        "",
        "Z",
    ], "Should display groups and spacers"


def test_encoders_past_a_short_page_do_nothing():
    """A page with fewer than 8 controls: the remaining encoders must not raise."""
    sent = []
    osc = {"client": MagicMock(send_message=lambda *a: sent.append(a)), "server": None, "dispatcher": Dispatcher()}
    app = MagicMock(name="app")
    app.metro_sequencer_mode.disable_controls = False
    config = {
        "name": "Short",
        "controls": [
            {"$type": "control-range", "label": f"C{i}", "address": f"/cc/{i}", "min": 0, "max": 127}
            for i in range(6)
        ],
    }
    device = OSCDevice(config, osc, app=app, osc_in_port=9000, osc_out_port=9001)
    assert len(device.get_visible_controls()) == 6

    device.on_encoder_rotated(push2_python.constants.ENCODER_TRACK7_ENCODER, 1)
    device.on_encoder_rotated(push2_python.constants.ENCODER_TRACK8_ENCODER, 1)
    assert sent == []

    device.on_encoder_rotated(push2_python.constants.ENCODER_TRACK6_ENCODER, 1)
    assert sent == [("/cc/5", 1.0)]


def test_macro_control_listens_on_each_of_its_addresses():
    """A top-level control-macro used to crash OSCDevice (it read param.address
    off a dict) and mapped the previous control's handler."""
    from osc_controls import OSCControlMacro

    config = {
        "name": "Macro", "slot": 8, "init": [],
        "controls": [{
            "$type": "control-macro", "label": "Both",
            "params": [
                {"$type": "control-range", "address": "/param/a/osc/1/param1", "min": 0, "max": 1},
                {"$type": "control-range", "address": "/param/a/osc/1/param2", "min": 0, "max": 1},
            ],
        }],
    }
    dispatcher = Dispatcher()
    client = MagicMock()
    device = OSCDevice(config, {"client": client, "dispatcher": dispatcher}, app=MagicMock(),
                       osc_in_port=1, osc_out_port=2)
    macro = device.controls[0]
    assert isinstance(macro, OSCControlMacro)
    for address in ("/param/a/osc/1/param1", "/param/a/osc/1/param2"):
        handlers = list(dispatcher.handlers_for_address(address))
        assert [h.callback for h in handlers] == [macro.set_state]
    macro.update_value(127)
    client.send_message.assert_any_call("/param/a/osc/1/param1", 1.0)
    client.send_message.assert_any_call("/param/a/osc/1/param2", 1.0)


def test_query_all_controls_reaches_every_page():
    """Issue 196: get_all_controls stopped after the second page, so a device's
    controls on page 3 on were never refreshed after a preset load."""
    sent = []
    osc = {"client": MagicMock(send_message=lambda *a: sent.append(a)), "server": None, "dispatcher": Dispatcher()}
    config = {
        "name": "Long",
        "controls": [
            {"$type": "control-range", "label": f"C{i}", "address": f"/cc/{i}", "min": 0, "max": 127}
            for i in range(20)
        ],
    }
    device = OSCDevice(config, osc, app=MagicMock(name="app"), osc_in_port=9000, osc_out_port=9001)
    assert len(device.pages) == 3
    assert len(device.get_all_controls()) == 20
    device.query_all_controls()
    assert sorted(address for address, _ in sent) == sorted(f"/q/cc/{i}" for i in range(20))


def test_audio_in_device_lists_every_page_too():
    from types import SimpleNamespace
    from modes.audio_in_device import AudioInDevice
    fake = SimpleNamespace(pages=[["a", "b"], ["c"], ["d", "e"]])
    assert AudioInDevice.get_all_controls(fake) == ["a", "b", "c", "d", "e"]
    assert OSCDevice.get_all_controls(SimpleNamespace(pages=[["a"]])) == ["a"]
