"""app.py hands every Push event to each active mode: ``mode.on_<event>(...)``.

A mode that doesn't define the handler must fall back on PyshaMode's, or the
loop raises AttributeError at the first such mode and the modes under it never
see the event (as releasing an encoder did, before PyshaMode had
on_encoder_released).
"""

import re
from pathlib import Path

from definitions import PyshaMode

APP = Path(__file__).resolve().parent.parent / "app.py"


def dispatched_handlers():
    return sorted(set(re.findall(r"\bmode\.(on_[a-z_]+)\(", APP.read_text())))


def test_app_dispatches_some_handlers():
    assert "on_encoder_released" in dispatched_handlers()


def test_every_dispatched_handler_has_a_default():
    missing = [name for name in dispatched_handlers() if not callable(getattr(PyshaMode, name, None))]
    assert missing == []


def test_default_handlers_take_no_action():
    mode = PyshaMode.__new__(PyshaMode)  # (no app: the defaults don't need one)
    assert mode.on_encoder_released("Track1 Encoder") is None
