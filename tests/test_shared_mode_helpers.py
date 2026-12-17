"""Things every mode shares, defined once (issues 211 and 212)."""
from unittest.mock import MagicMock

import push2_python.constants as P
import pytest

import definitions
from controllers import push2_constants


def test_the_rows_and_encoders_are_push2_pythons_left_to_right():
    assert push2_constants.TRACK_ENCODERS == tuple(getattr(P, f"ENCODER_TRACK{n}_ENCODER") for n in range(1, 9))
    assert push2_constants.UPPER_ROW_BUTTONS == tuple(getattr(P, f"BUTTON_UPPER_ROW_{n}") for n in range(1, 9))
    assert push2_constants.LOWER_ROW_BUTTONS == tuple(getattr(P, f"BUTTON_LOWER_ROW_{n}") for n in range(1, 9))


@pytest.mark.parametrize("n", range(8))
def test_track_encoder_index(n):
    assert push2_constants.track_encoder_index(getattr(P, f"ENCODER_TRACK{n + 1}_ENCODER")) == n


def test_other_encoders_have_no_track_index():
    assert push2_constants.track_encoder_index(P.ENCODER_TEMPO_ENCODER) is None
    assert push2_constants.track_encoder_index("nonsense") is None


def test_every_mode_reaches_the_instrument_selection():
    app = MagicMock()
    ism = app.instrument_selection_mode
    ism.get_current_instrument_short_name.return_value = "T3"
    ism.get_all_distinct_instrument_short_names.return_value = ["T1", "T2", "T3"]
    ism.get_current_instrument_color.return_value = "green"
    mode = definitions.PyshaMode(app)
    assert mode.get_current_instrument_short_name_helper() == "T3"
    assert mode.get_all_distinct_instrument_short_names_helper() == ["T1", "T2", "T3"]
    assert mode.get_current_instrument_color_helper() == "green"


@pytest.mark.parametrize("module, cls", [
    ("modes.clip_selection_mode", "ClipSelectionMode"),
    ("modes.metro_sequencer_mode", "MetroSequencerMode"),
    ("modes.midi_cc_mode", "MIDICCMode"),
    ("modes.mute_mode", "MuteMode"),
    ("modes.osc_mode", "OSCMode"),
    ("modes.preset_selection_mode", "PresetSelectionMode"),
])
def test_no_mode_has_its_own_copy(module, cls):
    import importlib
    mode = getattr(importlib.import_module(module), cls)
    for helper in ("get_current_instrument_short_name_helper",
                   "get_all_distinct_instrument_short_names_helper",
                   "get_current_instrument_color_helper"):
        assert helper not in vars(mode), helper
