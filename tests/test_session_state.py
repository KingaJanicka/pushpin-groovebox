"""Where Pushpin was left (#253): clips, presets, volumes and mutes after a restart."""
import json
import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from definitions import TRACK_NAMES_METRO
from modes.instrument import Instrument
from session_state import SessionState

TRACKS = ["T1", "T2", "T3"]
GATE = TRACK_NAMES_METRO[3]


class Track:
    """The volume part of the real Instrument, with a stand-in Surge."""
    set_global_volume = Instrument.set_global_volume
    sync_global_volume = Instrument.sync_global_volume
    instrument_global_volume = Instrument.instrument_global_volume
    plays_surge = True

    def __init__(self):
        self._global_volume = self._patch_volume = 1.0
        self.global_volume_turned = False
        self.surge = MagicMock()
        self.voices = {"surge-xt-cli": SimpleNamespace(osc={"client": self.surge})}


def started():
    """The app as it is just before restore()."""
    def slots():
        return SimpleNamespace(last_pad_in_column_pressed={name: (0, n) for n, name in enumerate(TRACKS)})
    return SimpleNamespace(
        instruments={name: Track() for name in TRACKS}, volumes=[0.8] * 16, master_volume=1.0,
        clip_selection_mode=slots(), preset_selection_mode=slots(),
        mute_mode=SimpleNamespace(tracks_active={name: dict.fromkeys(TRACK_NAMES_METRO, True) for name in TRACKS}))


@pytest.fixture
def path(tmp_path):
    return str(tmp_path / "state" / "session.json")


def test_everything_is_back_after_a_restart(path):
    app = started()
    app.clip_selection_mode.last_pad_in_column_pressed["T2"] = (5, 1)
    app.preset_selection_mode.last_pad_in_column_pressed["T3"] = (7, 2)
    app.volumes[2] = app.volumes[3] = 0.25
    app.master_volume = 0.5
    app.instruments["T1"].set_global_volume(0.4)
    app.mute_mode.tracks_active["T2"][GATE] = False
    SessionState(app, path).save()

    new = started()
    SessionState(new, path).restore()
    assert new.clip_selection_mode.last_pad_in_column_pressed == {"T1": (0, 0), "T2": (5, 1), "T3": (0, 2)}
    assert new.preset_selection_mode.last_pad_in_column_pressed == {"T1": (0, 0), "T2": (0, 1), "T3": (7, 2)}
    assert new.volumes[:6] == [0.8, 0.8, 0.25, 0.25, 0.8, 0.8] and new.master_volume == 0.5
    assert new.instruments["T1"].instrument_global_volume == 0.4
    new.instruments["T1"].surge.send_message.assert_called_with("/param/global/volume", 0.4)
    assert [n for n in TRACK_NAMES_METRO if not new.mute_mode.tracks_active["T2"][n]] == [GATE]
    assert all(new.mute_mode.tracks_active["T1"].values())


def test_a_volume_never_turned_leaves_the_patchs_own(path):
    SessionState(started(), path).save()
    new = started()
    SessionState(new, path).restore()
    new.instruments["T1"].sync_global_volume()
    new.instruments["T1"].surge.send_message.assert_called_once_with("/q/param/global/volume", None)     # only asks


def test_the_first_start_is_on_the_defaults(path, caplog):
    app = started()
    SessionState(app, path).restore()
    assert vars(app.clip_selection_mode) == vars(started().clip_selection_mode)
    assert app.volumes == [0.8] * 16 and app.master_volume == 1.0 and not caplog.records


@pytest.mark.parametrize("text", ["{half a fi", "[]", "null", json.dumps({
    "clips": {"T1": 8, "T2": "3", "T3": True}, "presets": [1], "track_volumes": {"T1": 2, "T2": None},
    "synth_volumes": {"T1": -1}, "master_volume": "loud", "mutes": {"T1": 3, "gone": [GATE]}}),
    '{"master_volume": NaN}'])
def test_a_damaged_file_changes_nothing(path, text, tmp_path):
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "session.json").write_text(text)
    app = started()
    SessionState(app, path).restore()
    assert app.volumes == [0.8] * 16 and app.master_volume == 1.0
    assert vars(app.clip_selection_mode) == vars(started().clip_selection_mode)
    assert not app.instruments["T1"].global_volume_turned
    assert app.mute_mode.tracks_active == started().mute_mode.tracks_active


def test_it_is_written_only_when_something_changed(path, mocker):
    write = mocker.patch("session_state.write_json_atomic")
    app = started()
    session = SessionState(app, path)
    session.autosave(now=10)
    app.master_volume = 0.7
    session.autosave(now=11)                                   # too soon
    assert write.call_count == 1
    session.autosave(now=12.5)
    session.autosave(now=15)                                   # nothing new
    assert write.call_count == 2


def test_a_full_disk_is_one_warning(path, mocker, caplog):
    caplog.set_level(logging.WARNING)
    mocker.patch("session_state.write_json_atomic", side_effect=OSError("disk full"))
    session = SessionState(started(), path)
    for now in (10, 20, 30):
        session.autosave(now=now)
    assert len(caplog.records) == 1
