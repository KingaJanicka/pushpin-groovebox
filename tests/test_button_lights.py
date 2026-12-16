"""Only the buttons a menu can use are lit while it's open (button_lights.py)."""
from unittest.mock import MagicMock

import push2_python
import pytest

import definitions
from app import PyshaApp
from button_lights import ButtonLights

B = push2_python.constants
WHITE, BLACK, RED = definitions.WHITE, definitions.BLACK, definitions.RED


class Buttons:
    """A Push: ``shown`` is what's lit on it."""
    available_names = ["Browse", "Mix", "Play", "Select", "Setup"]

    def __init__(self):
        self.shown, self.sent = {}, 0

    def set_button_color(self, name, color="white", animation=None, animation_end_color="black"):
        self.shown[name] = (color, animation)
        self.sent += 1


@pytest.fixture
def buttons():
    b = Buttons()
    b.lights = ButtonLights(b)
    b.set_button_color("Browse", WHITE, animation="blink")
    b.set_button_color("Play", "green")
    return b


def test_modes_light_the_push_as_before_without_a_menu(buttons):
    assert buttons.shown == {"Browse": (WHITE, "blink"), "Play": ("green", None)}


def test_a_menu_has_the_lights_to_itself(buttons):
    buttons.lights.show_only({"Setup": RED}, keep=["Play"])
    assert buttons.shown == {"Browse": (BLACK, None), "Mix": (BLACK, None), "Play": ("green", None),
                             "Select": (BLACK, None), "Setup": (RED, None)}
    buttons.set_button_color("Mix", WHITE)                 # a mode underneath
    assert buttons.shown["Mix"] == (BLACK, None)


def test_the_modes_lights_come_back_as_they_are_by_then(buttons):
    buttons.lights.show_only({"Setup": RED})
    buttons.set_button_color("Mix", WHITE)
    buttons.lights.show_all()
    assert buttons.shown == {"Browse": (WHITE, "blink"), "Mix": (WHITE, None), "Play": ("green", None),
                             "Select": (BLACK, None), "Setup": (BLACK, None)}


def test_only_changes_are_sent(buttons):
    buttons.lights.show_only({"Setup": RED})
    before = buttons.sent
    buttons.lights.show_only({"Setup": RED})
    assert buttons.sent == before
    buttons.lights.show_only({"Setup": RED, "Select": WHITE})
    assert buttons.sent == before + 1
    buttons.lights.show_all()
    before = buttons.sent
    buttons.lights.show_all()
    assert buttons.sent == before


def test_kept_buttons_follow_their_mode(buttons):
    buttons.lights.show_only({}, keep=["Play"])
    buttons.set_button_color("Play", RED)
    buttons.lights.show_only({}, keep=["Play"])
    assert buttons.shown["Play"] == (RED, None)


def test_everything_is_sent_again_after_a_replug(buttons):
    buttons.lights.show_only({"Setup": RED})
    buttons.shown.clear()
    buttons.lights.forget_shown()
    buttons.lights.show_only({"Setup": RED})
    assert buttons.shown["Setup"] == (RED, None) and len(buttons.shown) == 5


def test_the_app_lights_the_menu_on_top(buttons):
    class Mode:
        pass

    menu = MagicMock(KEEP_LIGHTS=("Play",))
    menu.lit.return_value = {"Select": WHITE}
    app = PyshaApp.__new__(PyshaApp)
    app.button_lights = buttons.lights
    app.active_modes = [Mode(), menu]
    app.update_menu_lights()
    assert buttons.shown["Select"] == (WHITE, None) and buttons.shown["Browse"] == (BLACK, None)
    app.active_modes = [Mode()]
    app.update_menu_lights()
    assert buttons.shown["Browse"] == (WHITE, "blink")
