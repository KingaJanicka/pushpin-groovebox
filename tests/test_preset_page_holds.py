"""Leaving the preset page with a pad or SELECT down, and what reaches the
sequencer kept under it. The real preset, clip, sequencer and main-controls
modes, driven through app.py's Push event handlers.

The release goes to the page that opened, so the preset page used to keep the
hold: knobs on the clip page wrote p-locks, and SELECT stayed held for good.
"""
from unittest.mock import MagicMock

import push2_python.constants as B
import pytest

import app as app_module
from app import PyshaApp
from modes.clip_selection_mode import ClipSelectionMode
from modes.main_controls_mode import MainControlsMode
from modes.metro_sequencer_mode import MetroSequencerMode
from modes.osc_mode import OSCMode
from tests.conftest import close_queued_coroutines
from tests.test_m2k_state import browser  # noqa: F401  (fixture)
from tests.test_plocks import FakeSeq, control, metro  # noqa: F401  (fixture)
from tests.test_preset_copy_paste import surge  # noqa: F401  (fixture)

BROWSE, SESSION, MUTE, SELECT = B.BUTTON_BROWSE, B.BUTTON_SESSION, B.BUTTON_MUTE, B.BUTTON_SELECT
ENCODER = B.ENCODER_TRACK2_ENCODER


class Seq(FakeSeq):
    def save_state(self, clip=None):
        pass

    load_state = save_state


@pytest.fixture
def pysha(app, surge, metro, mocker, monkeypatch):  # noqa: F811
    mocker.patch.object(ClipSelectionMode, "initialize")
    mocker.patch.object(ClipSelectionMode, "update_pads")
    mocker.patch.object(ClipSelectionMode, "list_clips")
    mocker.patch.object(MetroSequencerMode, "update_buttons")
    mocker.patch.object(MetroSequencerMode, "active_track_button_on")
    a = PyshaApp.__new__(PyshaApp)
    a.live_record = MagicMock()
    a.previously_active_mode_for_xor_group = {}
    a.push, a.instruments, a.queue, a.steps_held = MagicMock(), app.instruments, [], []
    a.shift_held = False
    a.add_display_notification = a.note_volume_encoder_touch = MagicMock()
    for name in ("osc", "menu", "mute", "settings", "mixer", "engine_selection", "melodic", "rhythmic"):
        stand_in = MagicMock(name=name, xor_group="pads" if name in ("mute", "melodic") else None)
        for event in ("on_pad_pressed", "on_pad_released", "on_button_pressed", "on_button_released",
                      "on_encoder_rotated", "on_encoder_touched", "on_encoder_released"):
            getattr(stand_in, event).return_value = None
        setattr(a, f"{name}_mode", stand_in)
    a.instrument_selection_mode = app.instrument_selection_mode
    a.instrument_selection_mode.on_button_pressed.return_value = None
    a.instrument_selection_mode.on_button_released.return_value = True      # (as the real one)

    a.osc_mode.app = a
    a.osc_mode.get_current_instrument.side_effect = app.osc_mode.get_current_instrument.side_effect
    a.osc_mode.get_current_instrument_devices.return_value = []
    a.osc_mode.on_encoder_rotated.side_effect = lambda *args: OSCMode.on_encoder_rotated(a.osc_mode, *args)
    device = a.osc_mode.get_current_instrument_device.return_value
    device.page = 0
    device.get_visible_controls.return_value = [control() for _ in range(8)]

    surge.browser_tree = lambda: {"a": "x", "b": "y"}
    surge.state = [0] * 8
    surge.reset_slots = {}
    surge.current_address = "Factory/Browsed"
    surge.selected_address = lambda: "Factory/Browsed"
    metro.get_current_instrument_short_name_helper = lambda: "T1"
    metro.instrument_sequencers = {track: Seq() for track in a.instruments}
    metro.encoders_held = [0] * 8
    metro.save_sequences = metro.locks_changed = lambda: None
    surge.app = metro.app = a
    a.preset_selection_mode, a.metro_sequencer_mode = surge, metro
    a.clip_selection_mode = ClipSelectionMode(a)
    a.clip_selection_mode.last_pad_in_column_pressed = {"T1": (0, 0), "T2": (0, 1)}
    a.clip_selection_mode.get_all_distinct_instrument_short_names_helper = lambda: ["T1", "T2"]
    a.main_controls_mode = MainControlsMode(a)
    a.active_modes = [a.main_controls_mode, a.instrument_selection_mode, a.osc_mode, metro]
    monkeypatch.setattr(app_module, "app", a, raising=False)
    yield a
    close_queued_coroutines(a.queue)


def press(*buttons):
    for button in buttons:
        app_module.on_button_pressed(None, button)


def pad_down(row, column=0):
    app_module.on_pad_pressed(None, 36 + (7 - row) * 8 + column, (row, column), 100)


def pad_up(row, column=0):
    app_module.on_pad_released(None, 36 + (7 - row) * 8 + column, (row, column), 0)


def locks(pysha):
    return pysha.metro_sequencer_mode.instrument_sequencers["T1"].locks


@pytest.mark.parametrize("under", [None, SESSION, MUTE])
@pytest.mark.parametrize("leave", [SESSION, MUTE, BROWSE])
@pytest.mark.parametrize("hold", ["select", "long press", "just pressed"])
def test_leaving_with_a_pad_down_holds_nothing(pysha, under, leave, hold):
    presets = pysha.preset_selection_mode
    if under:
        press(under)
    press(BROWSE)
    if hold == "select":
        press(SELECT)
    pad_down(1)
    if hold == "long press":
        presets.check_for_delayed_actions(now=presets._pad_down_at + 1)
    assert presets.browser_active is (hold != "just pressed")
    press(leave)
    assert presets not in pysha.active_modes
    assert pysha.steps_held == []
    assert not presets.browser_active and not presets.select_button_held
    assert presets._pad_down_at is None


def test_knobs_on_the_clip_page_turn_the_synth_after_leaving_with_a_pad_down(pysha):
    press(SESSION, BROWSE)
    pad_down(3)
    press(SESSION)
    pad_up(3)
    app_module.on_encoder_rotated(None, ENCODER, 5)
    pysha.osc_mode.get_current_instrument_device().on_encoder_rotated.assert_called_once_with(ENCODER, 5)
    assert locks(pysha) == {}


def test_a_tap_after_leaving_with_select_down_loads_no_preset(pysha):
    press(BROWSE, SELECT, SESSION)
    app_module.on_button_released(None, SELECT)              # (goes to the clip page)
    press(BROWSE)
    before = list(pysha.preset_selection_mode.presets["T1"])
    pad_down(2)
    pad_up(2)
    assert pysha.preset_selection_mode.presets["T1"] == before


def test_leaving_with_a_pad_down_still_refreshes_its_tracks_pages(pysha):
    press(BROWSE)
    pad_down(3)
    press(SESSION)
    pysha.instruments["T1"].init_devices_sync.assert_called_once()


def test_browsing_with_a_pad_held_leaves_the_pattern_alone(pysha):
    locks(pysha)[(0, 1)] = 0.7
    press(BROWSE, SELECT)
    pad_down(3)
    app_module.on_encoder_touched(None, ENCODER)
    app_module.on_encoder_released(None, ENCODER)            # a short touch clears a step's lock
    app_module.on_encoder_rotated(None, ENCODER, 5)
    assert locks(pysha) == {(0, 1): 0.7}
    assert pysha.preset_selection_mode._browsed


def test_scale_closes_the_presets_and_opens_the_sequencers_menu(pysha):
    press(BROWSE, B.BUTTON_SCALE)
    assert not pysha.is_mode_active(pysha.preset_selection_mode)
    assert pysha.metro_sequencer_mode.show_scale_menu is True


def test_the_other_encoders_go_on_to_the_modes_under_the_presets(pysha):
    for event in ("on_encoder_touched", "on_encoder_released"):
        assert getattr(pysha.preset_selection_mode, event)(B.ENCODER_TEMPO_ENCODER) is None
    assert pysha.preset_selection_mode.on_encoder_rotated(B.ENCODER_TEMPO_ENCODER, 1) is None
