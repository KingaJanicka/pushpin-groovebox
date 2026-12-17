"""A p-lock played while its knob is being turned (issue 187).

SequencerMetro.play_lock runs on the clock thread. It used to read the knob's
value, send the lock, then always write that value back, which undid an
encoder turn made during the send. It now puts the knob back only when the
knob wasn't turned meanwhile.
"""
from unittest.mock import MagicMock

import pytest

from osc_controls import EncoderAcceleration, OSCControl, OSCControlMenu
from sequencer.sequencer_metro import SequencerMetro


def range_control():
    control = OSCControl({"$type": "control-range", "label": "Cutoff",
                          "address": "/param/a/filter/1/cutoff", "min": 0.0, "max": 1.0})
    control.acceleration = EncoderAcceleration(clock=lambda: 0.0)
    control.value = 0.5
    return control


@pytest.fixture
def seq(app):
    s = SequencerMetro.__new__(SequencerMetro)
    s.app = app
    return s


def instrument():
    track = MagicMock()
    track.name = "T1"
    return track


def test_a_turn_during_the_send_is_kept(seq):
    control = range_control()

    def send(address, value, name):
        control.update_value(10)          # the encoder turns while the lock goes out
    seq.app.send_osc = send

    seq.play_lock(control, 0.9, instrument())
    assert control.value > 0.5
    assert control.value != pytest.approx(0.9)


def test_an_echo_that_moves_the_knob_is_undone(seq):
    control = range_control()

    def send(address, value, name):
        control.value = round(value, 1)   # an echo the echo filter doesn't recognise
    seq.app.send_osc = send

    seq.play_lock(control, 0.87, instrument())
    assert control.value == 0.5


def test_the_lock_is_sent(seq):
    control = range_control()
    sent = []
    seq.app.send_osc = lambda address, value, name: sent.append((address, value, name))
    seq.play_lock(control, 0.9, instrument())
    assert sent == [("/param/a/filter/1/cutoff", 0.9, "T1")]
    assert control.value == 0.5


def test_menus_count_turns_too():
    menu = OSCControlMenu({"$type": "control-menu", "items": [
        {"$type": "menu-item", "label": "A", "onselect": {"$type": "message", "address": "/m", "value": 0}},
        {"$type": "menu-item", "label": "B", "onselect": {"$type": "message", "address": "/m", "value": 1}},
    ]}, None, MagicMock())
    before = menu.turns
    menu.update_value(1)
    assert menu.turns == before + 1


def test_a_control_without_a_turn_count_is_still_put_back(seq):
    control = MagicMock(spec=["value", "address"])
    control.value = 0.25
    control.address = "/x"

    def send(address, value, name):
        control.value = value
    seq.app.send_osc = send

    seq.play_lock(control, 0.75, instrument())
    assert control.value == 0.25
