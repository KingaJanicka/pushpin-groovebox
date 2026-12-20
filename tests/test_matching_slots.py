"""SHIFT + a clip loads the track's preset of the same number, and the other way round."""
import asyncio
from unittest.mock import AsyncMock

import pytest

from modes import preset_selection_mode
from modes.clip_selection_mode import ClipSelectionMode
from tests.conftest import close_queued_coroutines
from tests.test_preset_copy_paste import surge  # noqa: F401  (fixture)


@pytest.fixture
def both(app, surge, mocker):  # noqa: F811
    """The two pages on the same two Surge tracks."""
    for name in ("initialize", "update_pads", "list_clips"):
        mocker.patch.object(ClipSelectionMode, name)
    mocker.patch.object(type(surge), "set_knob_postions")
    app.queue = []
    app.instrument_selection_mode.get_all_distinct_instrument_short_names.return_value = ["T1", "T2"]
    clips = ClipSelectionMode(app, settings=None)
    clips.last_pad_in_column_pressed = {"T1": (0, 0), "T2": (0, 1)}
    surge.last_pad_in_column_pressed = {"T1": (0, 0), "T2": (0, 1)}
    app.clip_selection_mode, app.preset_selection_mode = clips, surge
    for track in ("T1", "T2"):                                 # each slot's patch
        app.instruments[track].sent.clear()
        with open(f"{surge.surge_state_folder}/{track}_3.fxp", "w") as f:
            f.write(f"{track} sound 3")
    yield clips, surge
    close_queued_coroutines(app)


def on(pair, track):
    return tuple(mode.last_pad_in_column_pressed[track][0] for mode in pair)


def test_a_plain_tap_switches_only_the_one(both, app):
    clips, presets = both
    clips.on_pad_pressed(None, (3, 1), 100)
    assert on(both, "T2") == (3, 0) and app.instruments["T2"].sent == []


def test_shift_and_a_clip_loads_its_preset_on_that_track(both, app, mocker):
    clips, presets = both
    mocker.patch.object(preset_selection_mode.asyncio, "sleep", AsyncMock())
    app.shift_held = True
    clips.on_pad_pressed(None, (3, 1), 100)
    assert on(both, "T2") == (3, 3) and on(both, "T1") == (0, 0)
    assert app.instruments["T2"].sound == "T2 sound 3" and app.instruments["T1"].sent == []
    assert app.shift_combo_used is True                        # letting go of SHIFT does nothing more
    app.metro_sequencer_mode.instrument_sequencers["T2"].load_state.assert_called_with(clip=3)

    while app.queue:
        asyncio.run(app.queue.pop(0))
    app.instruments["T2"].update_current_devices.assert_called_once()
    app.instruments["T2"].sync_global_volume.assert_called_once()


def test_shift_and_a_preset_loads_its_clip(both, app):
    clips, presets = both
    app.instrument_selection_mode.selected_instrument = 0
    app.instrument_selection_mode.get_current_instrument_short_name.return_value = "T1"
    app.shift_held = True
    presets.on_pad_pressed(None, (3, 0), 100)
    assert on(both, "T1") == (3, 3) and app.instruments["T1"].sound == "T1 sound 3"
    app.metro_sequencer_mode.instrument_sequencers["T1"].load_state.assert_called_once_with(clip=3)


def test_the_match_already_playing_isnt_loaded_again(both, app):
    """A Surge slot keeps its edits only when Presets closes: loading it again would drop them."""
    clips, presets = both
    app.shift_held = True
    clips.on_pad_pressed(None, (0, 1), 100)
    assert app.instruments["T2"].sent == []


def test_the_volume_is_synced_once_a_tapped_preset_has_loaded(both, app, mocker):
    clips, presets = both
    mocker.patch.object(preset_selection_mode.asyncio, "sleep", AsyncMock())
    app.instrument_selection_mode.selected_instrument = 0
    app.instrument_selection_mode.get_current_instrument_short_name.return_value = "T1"
    presets.on_pad_pressed(None, (3, 0), 100)
    app.instruments["T1"].sync_global_volume.assert_not_called()          # not yet: Surge is loading it
    asyncio.run(app.queue.pop(0))
    app.instruments["T1"].sync_global_volume.assert_called_once()


def test_startup_loads_the_slot_the_track_was_on(both, app, mocker):
    clips, presets = both
    mocker.patch.object(preset_selection_mode.asyncio, "sleep", AsyncMock())
    mocker.patch.object(preset_selection_mode.definitions, "SURGE_STATE_FOLDER", str(presets.surge_state_folder))
    presets.last_pad_in_column_pressed["T2"] = (3, 1)
    asyncio.run(presets.load_init_state("T2"))
    assert app.instruments["T2"].sound == "T2 sound 3"
    app.instruments["T2"].sync_global_volume.assert_called_once()
