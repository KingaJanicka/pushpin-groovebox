"""Gate pad states have names (issue 218), with the values clips always had."""
import json

from sequencer.sequencer_metro import Gate, SequencerMetro
from sequencer.sequencer_params import SequencerParams


def test_the_names_keep_the_saved_values():
    # Clip files hold these as they are: changing them would change every file
    assert (Gate.NONE, Gate.ON, Gate.OFF, Gate.TIE) == (False, True, "Off", "Tie")
    assert json.dumps([Gate.NONE, Gate.ON, Gate.OFF, Gate.TIE]) == '[false, true, "Off", "Tie"]'


def test_values_read_from_a_clip_file_match_the_names():
    loaded = json.loads('[false, true, "Off", "Tie"]')
    assert loaded[0] is Gate.NONE and loaded[1] is Gate.ON
    assert loaded[2] == Gate.OFF and loaded[3] == Gate.TIE


def test_which_steps_the_playhead_can_land_on(app):
    seq = SequencerMetro.__new__(SequencerMetro)
    seq.app = app
    seq.params = SequencerParams()
    seq.mutes_skips = [False] * 64
    seq.track_lengths = {}
    seq.gate = [Gate.NONE, Gate.ON, Gate.OFF, Gate.TIE] + [Gate.NONE] * 60
    assert [seq.step_is_playable(i) for i in range(4)] == [False, True, True, True]
