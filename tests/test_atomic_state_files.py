"""Saving and loading state files safely (issue 185).

Pushpin is usually switched off at the wall. State files are written to a
temporary file and renamed over the old one, so a cut leaves the old file. A
presets.json that can't be read is kept and never replaced by the defaults,
and an unreadable settings.json doesn't stop the app from starting.
"""
import json
import os

import pytest

from app import load_settings
from modes.preset_selection_mode import PresetSelectionMode
from utilities.atomic_json import write_json_atomic, write_text_atomic


# --- the helper -----------------------------------------------------------------

def test_writes_the_file_and_leaves_no_temporary_file(tmp_path):
    path = tmp_path / "sub" / "state.json"
    write_json_atomic(str(path), {"a": [1, 2]}, indent=1)
    assert json.loads(path.read_text()) == {"a": [1, 2]}
    assert os.listdir(path.parent) == ["state.json"]


def test_data_that_cant_be_encoded_leaves_the_old_file(tmp_path):
    path = tmp_path / "state.json"
    path.write_text('{"old": true}')
    with pytest.raises(TypeError):
        write_json_atomic(str(path), {"bad": object()})
    assert path.read_text() == '{"old": true}'
    assert os.listdir(tmp_path) == ["state.json"]


def test_a_failed_rename_leaves_the_old_file_and_cleans_up(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    path.write_text("old")

    def fail(*args):
        raise OSError("disk gone")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError):
        write_text_atomic(str(path), "new")
    assert path.read_text() == "old"
    assert os.listdir(tmp_path) == ["state.json"]


# --- presets.json ---------------------------------------------------------------

DEFAULT = "Factory/Templates/Init Saw"


@pytest.fixture
def presets(app, mocker, tmp_path, monkeypatch):
    mocker.patch.object(PresetSelectionMode, "initialize")
    mode = PresetSelectionMode(app, settings=None)
    mode.presets_filename = str(tmp_path / "presets.json")
    mode.presets = {"T1": [DEFAULT] * 8, "T2": [DEFAULT] * 8}
    return mode


def test_a_cut_short_presets_file_is_kept_and_not_overwritten(presets, tmp_path):
    path = tmp_path / "presets.json"
    path.write_text('{"T1": ["User/My pa')
    presets.load_presets()
    assert path.read_text() == '{"T1": ["User/My pa'
    assert (tmp_path / "presets.json.bad").read_text() == '{"T1": ["User/My pa'
    assert presets.presets == {"T1": [DEFAULT] * 8, "T2": [DEFAULT] * 8}


def test_a_track_missing_from_the_file_keeps_its_defaults(presets, tmp_path):
    saved = ["User/A"] * 8
    (tmp_path / "presets.json").write_text(json.dumps({"T1": saved}))
    presets.load_presets()
    assert presets.presets["T1"] == saved
    assert presets.presets["T2"] == [DEFAULT] * 8


def test_a_short_slot_list_is_filled_to_eight(presets, tmp_path):
    (tmp_path / "presets.json").write_text(json.dumps({"T1": ["User/A", "User/B"]}))
    presets.load_presets()
    assert presets.presets["T1"] == ["User/A", "User/B"] + [None] * 6


def test_no_presets_file_keeps_the_defaults_and_writes_nothing(presets, tmp_path):
    presets.load_presets()
    assert presets.presets["T1"] == [DEFAULT] * 8
    assert not (tmp_path / "presets.json").exists()


def test_presets_round_trip(presets, tmp_path):
    presets.presets["T2"][3] = "User/Bass"
    presets.save_presets()
    presets.presets = {"T1": [DEFAULT] * 8, "T2": [DEFAULT] * 8}
    presets.load_presets()
    assert presets.presets["T2"][3] == "User/Bass"


def test_a_failed_save_is_logged_not_raised(presets, tmp_path, monkeypatch):
    presets.presets_filename = str(tmp_path / "missing-dir-is-a-file" / "presets.json")
    (tmp_path / "missing-dir-is-a-file").write_text("not a folder")
    presets.save_presets()          # no exception


# --- settings.json --------------------------------------------------------------

def test_an_unreadable_settings_file_gives_the_defaults(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"target_frame_rate": 3')
    assert load_settings(str(path)) == {}


def test_settings_load(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"target_frame_rate": 30}')
    assert load_settings(str(path)) == {"target_frame_rate": 30}


def test_no_settings_file_gives_the_defaults(tmp_path):
    assert load_settings(str(tmp_path / "settings.json")) == {}
