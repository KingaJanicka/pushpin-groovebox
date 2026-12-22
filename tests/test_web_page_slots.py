"""The preset page's actions by track and slot, which the web page (#180) uses."""
import asyncio
import json
import os
from unittest.mock import MagicMock

import pytest

import definitions
from tests.test_m2k_state import browser  # noqa: F401  (fixture)
from tests.test_preset_copy_paste import on_disk, run_queue, surge  # noqa: F401  (fixture)


def run(coroutine):
    return asyncio.run(coroutine)


# -------------------------------------------- the preset page, by slot (Surge)

def test_copy_a_surge_slot_saves_the_live_sound_first(surge):
    t1, t2 = surge.app.instruments.values()
    t1.sound = "edited"                               # T1 plays slot 0
    message = run(surge.copy_slot_to(("T1", 0), ("T2", 4)))
    assert message == "Copied T1 slot 1 to T2 slot 5"
    assert on_disk(surge, "T2", 4) == "edited" and surge.presets["T2"][4] == "T1/0"
    assert surge.app.add_display_notification.call_args.args[0] == message
    assert not surge._swapping
    run_queue(surge)


def test_copy_a_surge_slot_thats_not_playing_uses_its_file(surge):
    surge.app.instruments["T1"].saves = False         # (Surge isn't asked)
    run(surge.copy_slot_to(("T1", 3), ("T2", 0)))
    assert on_disk(surge, "T2", 0) == "T1 sound 3"
    assert surge.app.instruments["T2"].sound == "T1 sound 3"     # T2 is on slot 0: it plays it
    run_queue(surge)


def test_copy_refuses_when_surge_doesnt_save(surge):
    surge.app.instruments["T1"].saves = False
    with pytest.raises(definitions.ActionRefused, match="didn't save"):
        run(surge.copy_slot_to(("T1", 0), ("T2", 4)))
    assert on_disk(surge, "T2", 4) == "T2 sound 4" and not surge._swapping


@pytest.mark.parametrize("method", ["copy_slot_to", "swap_slots"])
def test_same_slot_busy_and_mixed_kinds_are_refused(surge, method, mocker):
    with pytest.raises(definitions.ActionRefused, match="same slot"):
        run(getattr(surge, method)(("T1", 1), ("T1", 1)))
    surge._swapping = True
    with pytest.raises(definitions.ActionRefused, match="Still working"):
        run(getattr(surge, method)(("T1", 1), ("T2", 1)))
    surge._swapping = False
    mocker.patch.object(surge, "slot_kind", side_effect=lambda t: "mono2k" if t == "T2" else "surge")
    with pytest.raises(definitions.ActionRefused, match="mix"):
        run(getattr(surge, method)(("T1", 1), ("T2", 1)))


def test_swap_surge_slots_by_place(surge):
    assert run(surge.swap_slots(("T1", 2), ("T2", 6))) == "Swapped T1 slot 3 with T2 slot 7"
    assert on_disk(surge, "T1", 2) == "T2 sound 6" and on_disk(surge, "T2", 6) == "T1 sound 2"
    assert (surge.presets["T1"][2], surge.presets["T2"][6]) == ("T2/6", "T1/2")


def test_swap_surge_slots_refused_when_surge_doesnt_save(surge):
    surge.app.instruments["T1"].saves = False
    with pytest.raises(definitions.ActionRefused, match="Couldn't swap"):
        run(surge.swap_slots(("T1", 0), ("T2", 6)))
    assert on_disk(surge, "T2", 6) == "T2 sound 6"


def test_reset_a_surge_slot_by_place(surge, tmp_path):
    (tmp_path / "Init Saw.fxp").write_text("init saw")
    surge.DEFAULT_PRESET = str(tmp_path / "Init Saw")
    assert surge.reset_slot_at("T2", 3) == "Reset T2 slot 4"
    assert on_disk(surge, "T2", 3) == "init saw" and surge.presets["T2"][3] == surge.DEFAULT_PRESET
    run_queue(surge)


def test_reset_without_the_default_patch_is_refused(surge, tmp_path):
    surge.DEFAULT_PRESET = str(tmp_path / "missing")
    with pytest.raises(definitions.ActionRefused, match="Couldn't reset"):
        surge.reset_slot_at("T2", 3)
    assert on_disk(surge, "T2", 3) == "T2 sound 3"


def test_select_a_slot_by_place(surge):
    assert surge.select_slot("T2", 4) == "T2 plays slot 5"
    assert surge.last_pad_in_column_pressed["T2"] == (4, 1)
    assert surge.app.instruments["T2"].sound == "T2 sound 4"
    run_queue(surge)


def test_rename_a_slot_by_place_needs_a_user_preset(surge, tmp_path, monkeypatch):
    with pytest.raises(definitions.ActionRefused, match="Only user presets"):
        surge.rename_slot_preset("T1", 2, "Lead")
    user = tmp_path / "User"
    user.mkdir()
    (user / "Old.fxp").write_text("x")
    monkeypatch.setattr(definitions, "USER_PATCHES_FOLDER", str(user))
    monkeypatch.setattr("modes.preset_selection_mode.glob", lambda *a, **k: [])
    surge.presets["T1"][2] = str(user / "Old")
    assert surge.rename_target("T1", 2) == ("surge", str(user / "Old"))
    assert surge.rename_target("T1") is None                 # (T1 is on slot 0)
    assert surge.rename_slot_preset("T1", 2, " New ") == "Renamed to New"
    assert (user / "New.fxp").exists() and surge.presets["T1"][2] == str(user / "New")
    (user / "Taken.fxp").write_text("y")
    with pytest.raises(definitions.ActionRefused, match="taken"):
        surge.rename_slot_preset("T1", 2, "Taken")


def test_the_slot_grid_is_repainted_only_when_it_shows(surge):
    surge.update_pads = MagicMock()
    surge.app.is_mode_active = lambda mode: False
    surge.app.pads_need_update = False
    surge.refresh_pads()
    assert not surge.update_pads.called and surge.app.pads_need_update is True
    surge.app.is_mode_active = lambda mode: True
    surge.refresh_pads()
    surge.update_pads.assert_called_once()


# ------------------------------------------------ the preset page, by slot (mono2k)

def m2k_param(mode, slot):
    return json.load(open(mode.m2k_slot_path("Pushpin 2", slot)))["params"][17]


def test_m2k_copy_swap_and_reset_by_place(browser):  # noqa: F811
    mode, instrument, _, _ = browser
    mode.app.steps_held = []
    client = instrument.osc["client"]
    names = mode.m2k_presets["Pushpin 2"]
    names[0] = "User/a"
    client.send_message("/cc/73", 33.0)                       # an edit, on slot 0 (playing)
    run(mode.copy_slot_to(("Pushpin 2", 0), ("Pushpin 2", 1)))
    assert m2k_param(mode, 1) == 33.0 and names[1] == "User/a"

    run(mode.copy_slot_to(("Pushpin 2", 5), ("Pushpin 2", 1)))        # an empty slot: empties it
    assert not os.path.isfile(mode.m2k_slot_path("Pushpin 2", 1)) and names[1] is None

    run(mode.copy_slot_to(("Pushpin 2", 0), ("Pushpin 2", 2)))
    client.send_message("/cc/73", 44.0)
    mode.save_m2k_slot(instrument, 0)
    assert run(mode.swap_slots(("Pushpin 2", 0), ("Pushpin 2", 2))).startswith("Swapped")
    assert (m2k_param(mode, 0), m2k_param(mode, 2)) == (33.0, 44.0)

    assert mode.reset_slot_at("Pushpin 2", 2) == "Reset Pushpin 2 slot 3"
    assert not os.path.isfile(mode.m2k_slot_path("Pushpin 2", 2)) and names[2] is None
