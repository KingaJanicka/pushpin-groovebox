"""SequencerMetro's tracks, looked up through one table (issue 215).

The track names are what clip files are saved under. The last two are one
ahead of the attributes that hold them ("aux_3" is self.aux_2), so the
table maps names to attributes explicitly.
"""
import json
from unittest.mock import MagicMock

import pytest

from definitions import TRACK_NAMES_METRO
from sequencer.sequencer_metro import TRACK_ATTRIBUTES, SequencerMetro

ATTRIBUTES = ["pitch", "octave", "velocity", "gate", "mutes_skips", "lock_scale", "aux_2", "aux_3"]


@pytest.fixture
def seq(app):
    s = SequencerMetro.__new__(SequencerMetro)
    s.app = app
    s.name = "T1"
    s.locks = [[[None] * 18 for _ in range(17)] for _ in range(64)]
    s.note = [None] * 64
    for n, attribute in enumerate(ATTRIBUTES):
        setattr(s, attribute, [n] * 64)
    s.gate = [True] * 64
    s.track_lengths = {}
    return s


def test_the_table_maps_each_name_to_its_attribute():
    assert list(TRACK_ATTRIBUTES) == TRACK_NAMES_METRO
    assert list(TRACK_ATTRIBUTES.values()) == ATTRIBUTES
    assert TRACK_ATTRIBUTES["aux_3"] == "aux_2" and TRACK_ATTRIBUTES["aux_4"] == "aux_3"


def test_get_track_by_name(seq):
    for name, attribute in zip(TRACK_NAMES_METRO, ATTRIBUTES):
        assert seq.get_track_by_name(name) is getattr(seq, attribute)
    assert seq.get_track_by_name("nonsense") is None


def test_set_state_reaches_every_track(seq):
    for name, attribute in zip(TRACK_NAMES_METRO, ATTRIBUTES):
        seq.set_state(name, 5, "x")
        assert getattr(seq, attribute)[5] == "x"
    with pytest.raises(ValueError):
        seq.set_state("nonsense", 5, "y")
    with pytest.raises(ValueError):                     # (the old one-item list form)
        seq.set_state(["pitch"], 5, "y")


def test_the_saved_state_keeps_its_keys_and_order(seq):
    state = seq.get_state()
    assert list(state) == ["locks", "note"] + TRACK_NAMES_METRO
    assert state["aux_3"] == seq.aux_2 and state["aux_4"] == seq.aux_3


def test_a_saved_clip_loads_back(seq, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    seq.aux_2[0], seq.aux_3[0] = "two", "three"
    seq.save_state(clip=4)
    fresh = SequencerMetro.__new__(SequencerMetro)
    fresh.app, fresh.name = seq.app, "T1"
    fresh.load_state(clip=4)
    for attribute in ATTRIBUTES:
        assert getattr(fresh, attribute)[:64] == getattr(seq, attribute), attribute
    assert json.loads(open("seq_metro_T1_4.json").read())["aux_4"][0] == "three"


def test_a_lock_plays_once_on_the_device_the_slot_shows(seq):
    control = MagicMock(spec=["value", "address", "name"], value=0.0, address="/a", name="Range")
    device = MagicMock(init=[{"address": "/slot", "value": 1}, {"address": "/slot", "value": 1}])
    device.pages = [[control]]
    other = MagicMock(init=[{"address": "/slot", "value": 2}])
    other.pages = [[MagicMock()]]
    instrument = MagicMock(slots=[{"address": "/slot", "value": 1}], devices=[[other, device]])
    instrument.name = "T1"
    seq.app.instruments = {"T1": instrument}
    seq.locks[0][0][0] = 0.5
    seq.step_index = 0
    seq.controls_to_reset = []
    seq.params = MagicMock(gate_track_active=False, lock_scale_track_active=True)
    seq.lock_scale = [7] * 64
    seq.track_lengths = {}
    sent = []
    seq.app.send_osc = lambda address, value, name: sent.append((address, value))
    seq.evaluate_and_play_notes()
    assert sent == [("/a", 0.5)]
