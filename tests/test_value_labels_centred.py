"""Every knob's value label is dead centre (issue 230).

A range knob's number used to ride along with its triangle (left at the
bottom of the range, right at the top), and switches' and menus' item
labels were left-aligned. They are all centred now, wherever the knob is.
"""
from unittest.mock import MagicMock

import pytest

import osc_controls
from osc_controls import OSCControl, OSCControlMenu, OSCControlSwitch
from user_interface.recording_context import RecordingContext


@pytest.fixture
def shown(monkeypatch):
    calls = []
    real = osc_controls.show_text

    def record(ctx, x_part, y, text, **kw):
        calls.append((str(text), kw))
        return real(ctx, x_part, y, text, **kw)

    monkeypatch.setattr(osc_controls, "show_text", record)
    return calls


def range_knob(bipolar):
    return OSCControl({"$type": "control-range", "label": "Cutoff", "address": "/c",
                       "min": 0.0, "max": 1.0, "bipolar": bipolar})


def menu():
    return OSCControlMenu({"$type": "control-menu", "menu_label": "Type", "items": [
        {"$type": "menu-item", "label": name, "onselect": {"$type": "message", "address": "/t", "value": i}}
        for i, name in enumerate(["Sine", "Saw", "Square"])
    ]}, None, MagicMock())


def switch():
    return OSCControlSwitch({"$type": "control-switch", "groups": [
        {"$type": "group", "label": name, "controls": []} for name in ("LP", "HP", "BP")
    ]}, dispatcher=MagicMock())


@pytest.mark.parametrize("make", [lambda: range_knob(False), lambda: range_knob(True)])
@pytest.mark.parametrize("value", [0.0, 0.5, 1.0])
@pytest.mark.parametrize("draw", ["draw", "draw_submenu"])
def test_a_knobs_value_stays_centred_wherever_it_is(shown, make, value, draw):
    knob = make()
    knob.value = value
    getattr(knob, draw)(RecordingContext(), 2)
    for text, kw in shown:
        assert kw.get("center_horizontally") is True, text
        assert "margin_left" not in kw, text


@pytest.mark.parametrize("make", [menu, switch])
@pytest.mark.parametrize("draw", ["draw", "draw_submenu"])
def test_switch_and_menu_labels_are_centred(shown, make, draw):
    control = make()
    control.value = 1.0
    if hasattr(control, "knob_value"):
        control.knob_value = 1.0
    getattr(control, draw)(RecordingContext(), 3)
    assert shown
    for text, kw in shown:
        assert kw.get("center_horizontally") is True, text
