"""The mod matrix page (issue 221: it was the least-tested device).

Columns: 0 source category, 1 source, 2 destination device, 3 destination
control, 4 depth, 5 set the mapping, 6 delete it (on touch), 7 scroll the
mappings Surge has.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import push2_python.constants as P

from modes.mod_matrix_device import ModMatrixDevice
from user_interface.recording_context import RecordingContext

ENC = [getattr(P, f"ENCODER_TRACK{n}_ENCODER") for n in range(1, 9)]


def control(address, label, modmatrix=True):
    return SimpleNamespace(address=address, label=label, modmatrix=modmatrix)


def device(slot, label, controls, modmatrix=True):
    return SimpleNamespace(slot=slot, label=label, modmatrix=modmatrix, controls=controls,
                           get_all_controls=lambda: list(controls))


@pytest.fixture
def track(app):
    osc1 = device(0, "Osc 1", [control("/osc1/pitch", "Pitch"), control("/osc1/shape", "Shape"),
                               control("/osc1/route", "Route", modmatrix=False)])
    filt = device(1, "Filter", [control("/f1/cutoff", "Cutoff"), control("/f1/res", "Res")])
    audio_in = device(2, "Audio In", [control("/in/gain", "Gain")], modmatrix=False)
    devices = [osc1, filt, audio_in]
    app.osc_mode.get_current_instrument_devices.return_value = devices
    app.osc_mode.get_current_instrument_color_helper.return_value = "green"
    app.metro_sequencer_mode.disable_controls = False
    app.queue = []
    return SimpleNamespace(devices=devices, osc1=osc1, filt=filt, audio_in=audio_in)


@pytest.fixture
def matrix(app, track):
    osc = {"client": MagicMock(), "server": None, "dispatcher": MagicMock()}
    return ModMatrixDevice(osc, app=app, osc_in_port=1, osc_out_port=2)


def source(matrix, label):
    """(category, index) of a modulation source, by its label."""
    for cat, category in enumerate(matrix.all_mod_src):
        for idx, src in enumerate(category["values"]):
            if src["label"] == label:
                return cat, idx
    raise KeyError(label)


def sent(matrix):
    return [c.args for c in matrix.osc["client"].send_message.call_args_list]


# --- what Surge reports ----------------------------------------------------------------

def test_every_source_is_listened_to(matrix):
    mapped = {c.args[0] for c in matrix.dispatcher.map.call_args_list}
    sources = [s["address"] for cat in matrix.all_mod_src for s in cat["values"]]
    assert mapped == set(sources)


def test_mappings_are_added_updated_and_removed(matrix):
    lfo = "/mod/a/slfo_1/0"
    matrix.set_state(lfo, "/f1/cutoff", 0.5)
    matrix.set_state("/mod/a/slfo_2/0", "/osc1/pitch", -0.25)
    matrix.set_state(lfo, "/f1/cutoff", 0.5)                      # the same again: no copy
    assert matrix.mod_matrix_mappings == [[lfo, "/f1/cutoff", 0.5], ["/mod/a/slfo_2/0", "/osc1/pitch", -0.25]]
    matrix.set_state(lfo, "/f1/cutoff", 0.75)                     # a new depth
    assert matrix.mod_matrix_mappings[0] == [lfo, "/f1/cutoff", 0.75]
    matrix.set_state(lfo, "/f1/cutoff", 0.0)                      # depth 0: gone (it used to stay, at 0)
    assert matrix.mod_matrix_mappings == [["/mod/a/slfo_2/0", "/osc1/pitch", -0.25]]


def test_labels(matrix):
    assert matrix.get_mod_src_label("/mod/a/slfo_3/1") == "LFO3 WF"
    assert matrix.get_mod_src_label("/nowhere") == " "
    assert matrix.get_mod_dest_label("/f1/res") == "Res"
    assert matrix.get_mod_dest_label("/nowhere") == " "


# --- what it offers as destinations --------------------------------------------------------

def test_listing_destinations_leaves_the_tracks_devices_alone(matrix, track):
    live = track.devices
    assert matrix.get_all_mod_matrix_devices() == [track.osc1, track.filt]
    assert live == [track.osc1, track.filt, track.audio_in]       # (it used to remove Audio In)


def test_only_modulatable_controls_are_offered(matrix):
    assert [c.label for c in matrix.get_all_mod_matrix_controls_for_device_in_slot(0)] == ["Pitch", "Shape"]
    assert matrix.get_all_mod_matrix_controls_for_device_in_slot(9) is None


# --- the knobs ---------------------------------------------------------------------------

def test_the_category_knob_resets_the_source_only_on_a_new_category(matrix):
    matrix.controls[0], matrix.controls[1] = 1.0, 3.0              # Internal, its 4th source
    matrix.on_encoder_rotated(ENC[0], 1)                          # 1.1: still Internal
    assert matrix.controls[1] == 3.0                              # (it used to reset to 0)
    for _ in range(9):
        matrix.on_encoder_rotated(ENC[0], 1)                      # on to LFOs
    assert int(matrix.controls[0]) == 2 and matrix.controls[1] == 0


def test_the_category_knob_stays_within_the_categories(matrix):
    matrix.controls[0] = 2.95
    matrix.on_encoder_rotated(ENC[0], 1)
    assert matrix.controls[0] == 2.95


def test_the_device_knob_resets_the_control_on_a_new_device(matrix):
    matrix.controls[2], matrix.controls[3] = 0.0, 1.0
    matrix.on_encoder_rotated(ENC[2], 5)
    assert matrix.controls[3] == 1.0                              # still device 0
    matrix.on_encoder_rotated(ENC[2], 5)
    assert int(matrix.controls[2]) == 1 and matrix.controls[3] == 0


def test_depth_stays_between_0_and_1(matrix):
    matrix.controls[4] = 0.98
    matrix.on_encoder_rotated(ENC[4], 1)
    assert matrix.controls[4] == pytest.approx(0.99)
    matrix.on_encoder_rotated(ENC[4], 5)
    assert matrix.controls[4] == pytest.approx(0.99)


def test_setting_a_mapping_sends_it_to_surge(matrix):
    cat, idx = source(matrix, "LFO2")
    matrix.controls[:5] = [cat, idx, 1, 0, 0.75]                  # LFO2, Filter's Cutoff, +0.5
    matrix.on_encoder_rotated(ENC[5], 1)
    assert sent(matrix)[-1] == ("/mod/a/slfo_2/0", ["/f1/cutoff", 0.5])


def test_knobs_do_nothing_while_a_step_is_held(matrix, app):
    app.metro_sequencer_mode.disable_controls = True
    matrix.on_encoder_rotated(ENC[4], 5)
    assert matrix.controls[4] == 0.0


def test_scrolling_snaps_the_knobs_to_the_mapping(matrix):
    matrix.set_state("/mod/a/slfo_1/0", "/osc1/pitch", 0.5)
    matrix.set_state("/mod/a/slfo_2/0", "/f1/res", -1.0)
    matrix.on_encoder_rotated(ENC[7], 10)                         # to the second mapping
    assert (matrix.controls[0], matrix.controls[1]) == source(matrix, "LFO2")
    assert matrix.controls[2] == 1 and matrix.controls[3] == 1    # Filter, Res
    assert matrix.controls[4] == 0.0                              # depth -1


def test_touching_delete_sends_a_zero_depth(matrix):
    matrix.set_state("/mod/a/slfo_1/0", "/osc1/shape", 0.5)
    matrix.on_encoder_touched(ENC[6])
    assert sent(matrix)[-1] == ("/mod/a/slfo_1/0", ["/osc1/shape", 0.0])


def test_opening_the_page_asks_surge_for_every_mapping(matrix, app):
    matrix.mod_matrix_mappings = [["old", "x", 1.0]]
    matrix.select()
    assert matrix.mod_matrix_mappings == []
    assert ("/q/all_mods", 0.0) in sent(matrix)
    assert len(app.queue) == 1                                    # the knobs snap once Surge answers


def test_the_page_draws(matrix):
    matrix.set_state("/mod/a/slfo_1/0", "/osc1/pitch", 0.5)
    ctx = RecordingContext()
    matrix.draw(ctx)
    assert ctx.commands
