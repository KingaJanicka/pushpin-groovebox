"""The preset browser's Copy, Paste and Swap With Copy (upper buttons 4-6)."""
import asyncio
import json
import os
from unittest.mock import MagicMock

import push2_python.constants as B
import pytest

import modes.preset_selection_mode as psm
from modes.preset_selection_mode import PresetSelectionMode
from tests.test_m2k_state import browser  # noqa: F401  (fixture)

COPY, PASTE, SWAP = B.BUTTON_UPPER_ROW_4, B.BUTTON_UPPER_ROW_5, B.BUTTON_UPPER_ROW_6


class FakeSurge:
    """A track's Surge: /patch/save writes what it plays, /patch/load reads it."""

    def __init__(self):
        self.sound, self.saves, self.sent = "", True, []
        self.current_devices = []
        self.plays_surge = True
        self.sync_global_volume = MagicMock()
        self.query_slots = MagicMock()
        self.update_current_devices = MagicMock()
        self.query_all_controls = MagicMock()
        self.init_devices_sync = MagicMock()

    def send_message(self, address, path):
        self.sent.append((address, path))
        if address == "/patch/save" and self.saves:
            with open(path + ".fxp", "w") as f:
                f.write(self.sound)
        elif address == "/patch/load":
            with open(path + ".fxp") as f:
                self.sound = f.read()


@pytest.fixture
def surge(app, mocker, tmp_path, monkeypatch):
    mocker.patch.object(PresetSelectionMode, "initialize")
    monkeypatch.setattr(psm, "SURGE_BROWSED_LOAD_SECONDS", 0)
    monkeypatch.setattr(psm, "SURGE_SAVE_POLL_SECONDS", 0.002)
    monkeypatch.setattr(psm, "SURGE_SAVE_TIMEOUT_SECONDS", 0.1)
    real_sleep = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda s: real_sleep(min(s, 0.002)))
    mode = PresetSelectionMode(app, settings=None)
    folder = tmp_path / "surge_state"
    folder.mkdir()
    mode.surge_state_folder = str(folder)
    mode.presets_filename = str(tmp_path / "presets.json")
    app.instruments = {"T1": FakeSurge(), "T2": FakeSurge()}
    app.queue, app.steps_held = [], []
    mode.presets = {t: [f"{t}/{n}" for n in range(8)] for t in app.instruments}
    for track in app.instruments:
        for slot in range(8):
            (folder / f"{track}_{slot}.fxp").write_text(f"{track} sound {slot}")
        app.instruments[track].sound = f"{track} sound 0"
    mode.last_pad_in_column_pressed = {"T1": (0, 0), "T2": (0, 1)}
    ism, names = app.instrument_selection_mode, list(app.instruments)
    ism.selected_instrument = 0
    ism.select_instrument.side_effect = lambda n: setattr(ism, "selected_instrument", n)
    ism.get_current_instrument_short_name.side_effect = lambda: names[ism.selected_instrument]
    app.osc_mode.get_current_instrument.side_effect = lambda: app.instruments[names[ism.selected_instrument]]
    app.osc_mode.get_current_instrument_devices.return_value = []
    mode.update_pads = lambda: None
    mode.set_knob_postions = lambda: None                     # (no patch folders here)
    return mode


def hold(mode, slot, track=0):
    mode.on_pad_pressed(None, (slot, track), 100)
    if mode._pad_down_at is not None:                         # (SELECT + pad opens it at once)
        mode.check_for_delayed_actions(now=mode._pad_down_at + 1)


def release(mode, slot, track=0):
    mode.on_pad_released(None, (slot, track), 0)


def run_queue(mode):
    async def drain():
        while mode.app.queue:
            await mode.app.queue.pop(0)
    asyncio.run(drain())


def on_disk(mode, track, slot):
    with open(f"{mode.surge_state_folder}/{track}_{slot}.fxp") as f:
        return f.read()


def said(mode):
    return mode.app.add_display_notification.call_args.args[0]


@pytest.mark.parametrize("button", [COPY, PASTE, SWAP])
def test_the_buttons_need_a_held_pad(surge, button):
    assert not surge.on_button_pressed(button)
    assert surge.clipboard is None


def test_surge_copy_then_paste_on_another_track(surge):
    t1, t2 = surge.app.instruments.values()
    hold(surge, 2)
    t1.sound = "edited"                                       # (a knob turned)
    assert surge.on_button_pressed(COPY) is True
    release(surge, 2)
    t1.sound = "edited since"                                 # not what was copied
    hold(surge, 5, track=1)
    assert surge.on_button_pressed(PASTE) is True
    assert t2.sound == on_disk(surge, "T2", 5) == "edited"
    assert surge.presets["T2"][5] == "T1/2"
    assert json.load(open(surge.presets_filename))["T2"][5] == "T1/2"
    run_queue(surge)


def test_letting_go_after_a_paste_doesnt_send_the_old_patchs_devices(surge):
    track = surge.app.instruments["T1"]
    hold(surge, 2)
    surge.on_button_pressed(COPY)
    release(surge, 2)
    hold(surge, 3)
    track.init_devices_sync.reset_mock()
    surge.on_button_pressed(PASTE)
    release(surge, 3)
    track.init_devices_sync.assert_not_called()
    track.update_current_devices.reset_mock()
    run_queue(surge)
    track.update_current_devices.assert_called_once()         # the paste's own refresh
    hold(surge, 4)
    release(surge, 4)
    track.init_devices_sync.assert_called_once()              # a plain tap still does


@pytest.mark.parametrize("button", [COPY, PASTE])
def test_select_and_pad_doesnt_reload_the_browsers_sound_after(surge, button):
    hold(surge, 2)
    surge.on_button_pressed(COPY)
    release(surge, 2)
    surge.select_button_held = True
    surge.on_pad_pressed(None, (3, 0), 100)
    surge.current_address = "Browser/Choice"
    surge.on_button_pressed(button)
    assert not surge.browser_choice_wanted()
    run_queue(surge)


def test_surge_swap_exchanges_the_slots_and_swaps_back(surge):
    track = surge.app.instruments["T1"]
    hold(surge, 2)
    surge.on_button_pressed(COPY)
    release(surge, 2)
    hold(surge, 5)
    track.sound = "edited 5"                                  # unsaved: must not be lost
    with open(surge.audio_in_path("T1", 2), "w") as f:
        json.dump({"columns": [{"source": "T2", "port": None}], "gains": [1.0]}, f)
    surge.on_button_pressed(SWAP)
    run_queue(surge)
    assert (on_disk(surge, "T1", 5), on_disk(surge, "T1", 2)) == ("T1 sound 2", "edited 5")
    assert track.sound == "T1 sound 2"
    assert (surge.presets["T1"][5], surge.presets["T1"][2]) == ("T1/2", "T1/5")
    assert os.path.isfile(surge.audio_in_path("T1", 5))
    assert not os.path.isfile(surge.audio_in_path("T1", 2))

    surge.on_button_pressed(SWAP)
    run_queue(surge)
    assert (on_disk(surge, "T1", 5), on_disk(surge, "T1", 2)) == ("edited 5", "T1 sound 2")
    assert track.sound == "edited 5"
    assert surge.presets["T1"] == [f"T1/{n}" for n in range(8)]


def test_surge_swap_across_tracks_plays_both(surge):
    t1, t2 = surge.app.instruments.values()
    hold(surge, 2)
    surge.on_button_pressed(COPY)
    release(surge, 2)
    t1.sound = "edited since the copy"
    hold(surge, 4, track=1)
    surge.on_button_pressed(SWAP)
    run_queue(surge)
    assert (t1.sound, t2.sound) == ("T2 sound 4", "edited since the copy")
    assert (surge.presets["T1"][2], surge.presets["T2"][4]) == ("T2/4", "T1/2")


def test_surge_swap_changes_nothing_if_surge_doesnt_save(surge):
    hold(surge, 2)
    surge.on_button_pressed(COPY)
    release(surge, 2)
    hold(surge, 5)
    surge.app.instruments["T1"].saves = False
    surge.on_button_pressed(SWAP)
    run_queue(surge)
    assert (on_disk(surge, "T1", 2), on_disk(surge, "T1", 5)) == ("T1 sound 2", "T1 sound 5")
    assert surge.presets["T1"][5] == "T1/5"
    assert "Couldn't swap" in said(surge)
    assert surge._swapping is False


def slot_jobs(mode):
    """What's queued, without the volume check each preset tap queues."""
    return [job for job in mode.app.queue if job.__name__ != "_sync_volume_after_load"]


def test_a_second_swap_waits_for_the_first(surge):
    hold(surge, 2)
    surge.on_button_pressed(COPY)
    hold(surge, 5)
    surge.on_button_pressed(SWAP)
    surge.on_button_pressed(SWAP)
    assert len(slot_jobs(surge)) == 1
    run_queue(surge)
    assert on_disk(surge, "T1", 5) == "T1 sound 2"


def test_what_cant_be_done_says_why(surge):
    hold(surge, 2)
    for button in (PASTE, SWAP):
        surge.on_button_pressed(button)
        assert said(surge) == "Nothing copied yet"
    surge.on_button_pressed(COPY)
    surge.on_button_pressed(SWAP)
    assert said(surge) == "This is the copied slot"
    surge.clipboard["kind"] = "mono2k"
    surge.on_button_pressed(PASTE)
    assert said(surge) == "Can't mix Surge and mono2k slots"
    assert slot_jobs(surge) == []


@pytest.mark.parametrize("with_select", [False, True])
def test_rename_ends_the_hold(surge, with_select):
    """The name editor gets the pad's and SELECT's release: the browser stayed
    open, the pad counted as held, and the next tap opened the browser."""
    track = surge.app.instruments["T1"]
    surge.rename_target = lambda name: ("surge", "User/Bass")
    surge.select_button_held = with_select
    hold(surge, 2)
    assert surge.browser_active
    surge.on_button_pressed(B.BUTTON_UPPER_ROW_3)
    surge.app.rename_mode.start.assert_called_once()
    assert surge.app.steps_held == []
    assert not surge.browser_active and not surge.select_button_held
    track.init_devices_sync.assert_called_once()              # as letting go does
    surge.on_pad_pressed(None, (3, 0), 100)                   # the next tap is only a tap
    assert not surge.browser_active
    release(surge, 3)
    assert surge.presets["T1"][3] == "T1/3"


def test_a_rename_that_cant_start_keeps_the_hold(surge):
    surge.rename_target = lambda name: None
    hold(surge, 2)
    surge.on_button_pressed(B.BUTTON_UPPER_ROW_3)
    surge.app.rename_mode.start.assert_not_called()
    assert surge.browser_active and surge.app.steps_held == [0]


def test_the_labels_show_while_a_pad_is_held(surge, mocker):
    show_text = mocker.patch.object(psm, "show_text")
    surge.patches = {}
    hold(surge, 2)
    surge.update_display(MagicMock(), 960, 160)
    labels = {c.args[1]: c.args[3] for c in show_text.call_args_list}
    assert (labels[3], labels[4], labels[5]) == ("Copy", "Paste", "Swap With Copy")


def test_select_and_pad_opens_on_that_tracks_own_sound(surge):
    """The knobs still pointed at the last track's sound when the slot was the one
    its track was already on, and letting go loaded that sound into it."""
    def point():
        track = surge.get_current_instrument_short_name_helper()
        surge.current_address = surge.presets[track][surge.current_slot(track)]
    surge.set_knob_postions = point
    surge.select_button_held = True
    hold(surge, 3)
    release(surge, 3)
    hold(surge, 0, track=1)                                   # T2 is on its slot 0 already
    release(surge, 0, track=1)
    assert surge.presets["T2"][0] == "T2/0"


# --- DELETE: the slot back to its default -----------------------------------------

@pytest.fixture
def init_saw(surge, tmp_path):
    (tmp_path / "Init Saw.fxp").write_text("init saw")
    surge.DEFAULT_PRESET = str(tmp_path / "Init Saw")
    return surge.DEFAULT_PRESET


def test_delete_resets_the_current_surge_slot(surge, init_saw):
    track = surge.app.instruments["T1"]
    hold(surge, 2)
    release(surge, 2)
    with open(surge.audio_in_path("T1", 2), "w") as f:
        f.write("{}")
    assert surge.on_button_pressed(B.BUTTON_DELETE) is True
    run_queue(surge)
    assert track.sound == on_disk(surge, "T1", 2) == "init saw"
    assert surge.presets["T1"][2] == init_saw
    assert json.load(open(surge.presets_filename))["T1"][2] == init_saw
    assert not os.path.isfile(surge.audio_in_path("T1", 2))
    assert on_disk(surge, "T1", 3) == "T1 sound 3" and surge.presets["T1"][3] == "T1/3"
    run_queue(surge)
    track.init_devices_sync.reset_mock()
    hold(surge, 3)                                            # no pad was held: the next tap refreshes
    release(surge, 3)
    track.init_devices_sync.assert_called_once()


def test_delete_while_holding_the_pad_stays_after_letting_go(surge, init_saw):
    surge.select_button_held = True
    hold(surge, 2)
    surge.current_address = "Browser/Choice"
    surge.on_button_pressed(B.BUTTON_DELETE)
    release(surge, 2)
    run_queue(surge)
    assert surge.presets["T1"][2] == init_saw
    assert on_disk(surge, "T1", 2) == "init saw"


def test_delete_without_the_default_patch_changes_nothing(surge, tmp_path):
    surge.DEFAULT_PRESET = str(tmp_path / "missing")
    surge.on_button_pressed(B.BUTTON_DELETE)
    run_queue(surge)
    assert said(surge) == "Couldn't reset this slot"
    assert on_disk(surge, "T1", 0) == "T1 sound 0" and surge.presets["T1"][0] == "T1/0"


def delete(mode):
    mode.on_button_pressed(B.BUTTON_DELETE)
    run_queue(mode)


def test_delete_again_brings_the_surge_sound_back(surge, init_saw):
    track = surge.app.instruments["T1"]
    track.sound = "edited, not saved"
    with open(surge.audio_in_path("T1", 0), "w") as f:
        json.dump({"columns": [{"source": "T2", "port": None}], "gains": [1.0]}, f)
    routed = psm.audio_in_state.load(surge.audio_in_path("T1", 0))
    for _ in range(2):                                        # and it keeps alternating
        delete(surge)
        assert track.sound == "init saw" and "DELETE again to undo" in said(surge)
        delete(surge)
        assert track.sound == on_disk(surge, "T1", 0) == "edited, not saved"
        assert surge.presets["T1"][0] == "T1/0"
        assert psm.audio_in_state.load(surge.audio_in_path("T1", 0)) == routed


def test_each_slot_has_its_own_undo(surge, init_saw):
    delete(surge)
    hold(surge, 3)
    release(surge, 3)
    delete(surge)
    hold(surge, 0)
    release(surge, 0)
    delete(surge)
    assert (on_disk(surge, "T1", 0), on_disk(surge, "T1", 3)) == ("T1 sound 0", "init saw")


def test_delete_after_something_new_is_in_the_slot_resets_it_again(surge, init_saw):
    hold(surge, 2)
    surge.on_button_pressed(COPY)
    release(surge, 2)
    hold(surge, 0)
    delete(surge)
    surge.on_button_pressed(PASTE)
    delete(surge)
    assert on_disk(surge, "T1", 0) == "init saw"
    delete(surge)
    assert on_disk(surge, "T1", 0) == "T1 sound 2"            # what was pasted, not the first one


def test_leaving_the_presets_ends_the_undo(surge, init_saw):
    """The reset sound can be edited on the device pages: DELETE resets it, it
    doesn't swap the edits for the old sound."""
    delete(surge)
    surge.deactivate()
    surge.activate()
    surge.app.instruments["T1"].sound = "a new sound"
    delete(surge)
    assert surge.app.instruments["T1"].sound == "init saw"
    delete(surge)
    assert surge.app.instruments["T1"].sound == "a new sound"


def test_surge_not_saving_means_no_reset(surge, init_saw):
    surge.app.instruments["T1"].saves = False
    delete(surge)
    assert "Couldn't reset" in said(surge)
    assert on_disk(surge, "T1", 0) == "T1 sound 0" and surge.presets["T1"][0] == "T1/0"
    assert surge._swapping is False


def test_delete_again_brings_the_mono2k_sound_back(browser):  # noqa: F811
    mode, instrument, _, _ = browser
    mode.app.steps_held = []
    client = instrument.osc["client"]
    mode.m2k_presets["Pushpin 2"][0] = "User/a"
    client.send_message("/cc/73", 33.0)                       # (not saved yet)
    mode.on_button_pressed(B.BUTTON_DELETE)
    assert psm.m2k_state.capture(client, mode.m2k_sounds).params[17] != 33.0
    mode.on_button_pressed(B.BUTTON_DELETE)
    assert psm.m2k_state.capture(client, mode.m2k_sounds).params[17] == 33.0
    assert mode.m2k_presets["Pushpin 2"][0] == "User/a" and m2k_param(mode, 0) == 33.0


def test_delete_is_lit_in_the_presets_only(surge):
    def light():
        return [c.args[1] for c in surge.push.buttons.set_button_color.call_args_list
                if c.args[0] == B.BUTTON_DELETE][-1]
    surge.update_buttons()
    assert light() == "white"
    surge.deactivate()
    assert light() == "black"


def test_delete_resets_a_mono2k_slot_to_its_machines_init(browser):  # noqa: F811
    mode, instrument, _, _ = browser
    mode.app.steps_held = []
    client = instrument.osc["client"]
    mode.m2k_presets["Pushpin 2"][0] = "User/a"
    client.send_message("/cc/73", 33.0)
    mode.save_m2k_slot(instrument)
    mode.on_button_pressed(B.BUTTON_DELETE)
    init = mode.m2k_sounds.machine_sound(0).params
    assert psm.m2k_state.capture(client, mode.m2k_sounds).params == init
    assert mode.m2k_presets["Pushpin 2"][0] is None
    mode.autosave_m2k(force=True)                             # doesn't bring the old sound back
    assert not os.path.isfile(mode.m2k_slot_path("Pushpin 2", 0))


# --- mono2k ---------------------------------------------------------------------

def m2k_param(mode, slot):
    return json.load(open(mode.m2k_slot_path("Pushpin 2", slot)))["params"][17]


def test_m2k_copy_paste_and_swap(browser):  # noqa: F811
    mode, instrument, _, _ = browser
    mode.app.steps_held = []
    client = instrument.osc["client"]
    names = mode.m2k_presets["Pushpin 2"]
    names[0], names[2] = "User/a", "User/c"
    hold(mode, 0)
    client.send_message("/cc/73", 33.0)
    mode.on_button_pressed(COPY)
    release(mode, 0)

    hold(mode, 1)
    mode.on_button_pressed(PASTE)
    release(mode, 1)
    assert m2k_param(mode, 1) == 33.0 and names[1] == "User/a"
    assert psm.m2k_state.capture(client, mode.m2k_sounds).params[17] == 33.0

    hold(mode, 2)
    client.send_message("/cc/73", 44.0)
    mode.on_button_pressed(SWAP)
    release(mode, 2)
    assert (m2k_param(mode, 0), m2k_param(mode, 2)) == (44.0, 33.0)
    assert (names[0], names[2]) == ("User/c", "User/a")
    assert psm.m2k_state.capture(client, mode.m2k_sounds).params[17] == 33.0
