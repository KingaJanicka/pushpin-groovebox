"""Which sound card output each track plays through (issue 113): logged at
startup, so it can be checked in the journal."""
import logging
from unittest.mock import MagicMock

from engine import SurgeXTEngine


def graph():
    return [
        {"type": "PipeWire:Interface:Node", "id": 50,
         "info": {"props": {"media.class": "Audio/Sink", "node.name": "alsa_output.usb-Focusrite",
                            "node.description": "Scarlett 2i2 USB"}}},
        {"type": "PipeWire:Interface:Node", "id": 60,
         "info": {"props": {"media.class": "Audio/Sink", "node.name": "alsa_output.platform-hat"}}},
        {"type": "PipeWire:Interface:Port", "id": 51, "info": {"props": {"node.id": 50}}},
        {"type": "PipeWire:Interface:Port", "id": 61, "info": {"props": {"node.id": 60}}},
        {"type": "PipeWire:Interface:Port", "id": 71, "info": None},
    ]


def engine():
    eng = SurgeXTEngine.__new__(SurgeXTEngine)
    eng.app = MagicMock(pipewire=graph())
    return eng


def test_an_output_is_named_as_pipewire_describes_it():
    assert engine().output_label(51) == "Scarlett 2i2 USB"


def test_without_a_description_its_node_name():
    assert engine().output_label(61) == "alsa_output.platform-hat"


def test_an_unknown_port_still_gets_a_label():
    assert engine().output_label(71) == "output port 71"
    assert engine().output_label(999) == "output port 999"
