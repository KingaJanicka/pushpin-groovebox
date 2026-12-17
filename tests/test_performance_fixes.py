"""Performance fixes from the code review (issues 199-205).

Each test checks that a piece of work that used to be repeated, or done on
the wrong path, is now done once, or not at all.
"""
from unittest.mock import MagicMock, patch

import pytest

from app import PyshaApp
from sequencer.sequencer_metro import SequencerMetro


# --- issue 202: the metro sequencer draws once a frame ---------------------------------

def test_the_metro_sequencer_draws_once_a_frame():
    app = PyshaApp.__new__(PyshaApp)
    app.use_push2_display = True
    app._display_process = MagicMock()
    app._display_process.get_frame.return_value = None
    app.notification_text = None
    app.metro_sequencer_mode = MagicMock(name="metro")
    other = MagicMock(name="osc")
    app.active_modes = [other, app.metro_sequencer_mode]

    app.update_push2_display()

    app.metro_sequencer_mode.update_display.assert_called_once()
    other.update_display.assert_called_once()


def test_the_metro_sequencer_draws_on_top_when_it_isnt_the_pads_mode():
    app = PyshaApp.__new__(PyshaApp)
    app.use_push2_display = True
    app._display_process = MagicMock()
    app._display_process.get_frame.return_value = None
    app.notification_text = None
    order = []
    app.metro_sequencer_mode = MagicMock(name="metro")
    app.metro_sequencer_mode.update_display.side_effect = lambda *a: order.append("metro")
    other = MagicMock(name="presets")
    other.update_display.side_effect = lambda *a: order.append("presets")
    app.active_modes = [other]

    app.update_push2_display()

    assert order == ["presets", "metro"]


# --- issue 203: a sequencer doesn't scan the MIDI ports -----------------------------------

def test_making_a_sequencer_doesnt_scan_the_midi_inputs(app):
    instrument = MagicMock()
    instrument.name = "T1"
    instrument.midi_in_name = "T1 in"
    timeline = MagicMock()
    with patch("isobar.io.midi.get_midi_input_names") as scan:
        seq = SequencerMetro(instrument, None, 0, None, timeline, app)
    scan.assert_not_called()
    assert seq.midi_in_name == "T1 in"
    assert seq.midi_out_device is instrument.midi_out_device
    timeline.every_step_tick.assert_called_once_with(seq.seq_playhead_update)


# --- issue 201: setting a step doesn't walk all 64 ---------------------------------------

def test_setting_steps_leaves_the_note_list_alone(app):
    seq = SequencerMetro.__new__(SequencerMetro)
    seq.app = app
    seq.gate = [False] * 64
    seq.pitch = [0] * 64
    seq.note = ["as loaded"] * 64
    for index in range(64):
        seq.set_state(["gate"], index, True)
    seq.set_state(["pitch"], 3, 1)                  # (1 == True: it became note 64)
    assert seq.gate == [True] * 64
    assert seq.pitch[3] == 1
    assert seq.note == ["as loaded"] * 64
    assert not hasattr(SequencerMetro, "update_notes")


# --- issue 200: rebuilding the pads from the sequence draws them once -------------------

@pytest.fixture
def metro_tracks(app, mocker):
    from definitions import TRACK_NAMES_METRO
    from modes.metro_sequencer_mode import MetroSequencerMode

    mocker.patch.object(MetroSequencerMode, "initialize")
    mode = MetroSequencerMode(app, settings=None, send_osc_func=app.send_osc)
    names = ["T1", "T2", "T3"]
    mode.get_all_distinct_instrument_short_names_helper = lambda: names
    mode.instrument_sequencers = {}
    mode.metro_seq_pad_state = {}
    for name in names:
        seq = SequencerMetro.__new__(SequencerMetro)
        seq.pitch, seq.octave, seq.velocity = [0] * 64, [4] * 64, [7] * 64
        seq.gate, seq.mutes_skips, seq.lock_scale = [True] * 64, [False] * 64, [7] * 64
        seq.get_track_by_name = MagicMock(side_effect=seq.get_track_by_name)
        mode.instrument_sequencers[name] = seq
        mode.metro_seq_pad_state[name] = {
            track: MetroSequencerMode._default_pad_state() for track in TRACK_NAMES_METRO
        }
    mode.update_pads = MagicMock()
    app.pads_need_update = False
    return mode


def test_rebuilding_every_track_leaves_one_draw_to_the_main_loop(metro_tracks):
    metro_tracks.update_pads_to_seq_state()
    metro_tracks.update_pads.assert_not_called()
    assert metro_tracks.app.pads_need_update is True
    for seq in metro_tracks.instrument_sequencers.values():
        assert seq.get_track_by_name.called


def test_a_track_loading_its_clip_rebuilds_only_its_own_pads(metro_tracks):
    metro_tracks.update_pads_to_seq_state("T2")
    seqs = metro_tracks.instrument_sequencers
    assert seqs["T2"].get_track_by_name.called
    assert not seqs["T1"].get_track_by_name.called
    assert not seqs["T3"].get_track_by_name.called
    assert metro_tracks.app.pads_need_update is True


# --- issue 205: the browser's address follows the knobs, not the drawing -----------------

@pytest.fixture
def browser(app, mocker):
    import definitions
    from modes.preset_selection_mode import PresetSelectionMode

    mocker.patch.object(PresetSelectionMode, "initialize")
    mode = PresetSelectionMode(app, settings=None)
    app.instrument_selection_mode.get_current_instrument_short_name.return_value = "T1"
    app.instruments = {"T1": MagicMock(name="T1")}             # a Surge track
    mode.patches = {
        "Factory": {"Bass": {"Sub": "Bass/Sub.fxp", "Wobble": "Bass/Wobble.fxp"},
                    "Keys": {"EP": "Keys/EP.fxp"}},
        "Third Party": {},
        "User": {"Mine": "Mine.fxp"},
    }
    mode.state = [0] * 8
    mode.browser_active = True
    mode.factory = definitions.FACTORY_PATCHES_FOLDER
    mode.user = definitions.USER_PATCHES_FOLDER
    return mode


def encoder(n):
    import push2_python.constants
    return getattr(push2_python.constants, f"ENCODER_TRACK{n + 1}_ENCODER")


def test_turning_a_knob_selects_the_preset_at_once(browser):
    browser.on_encoder_rotated(encoder(2), 10)            # Bass: Sub -> Wobble
    assert browser.current_address == f"{browser.factory}/Bass/Wobble"


def test_drawing_doesnt_change_the_selection(browser):
    browser.on_encoder_rotated(encoder(2), 10)
    browser.current_address = "set elsewhere"
    browser.app.steps_held = [0]
    from user_interface.recording_context import RecordingContext
    browser.update_display(RecordingContext(), 960, 160)
    assert browser.current_address == "set elsewhere"


def test_a_folder_selects_no_preset(browser):
    browser.state = [0, 0, 0, 0, 0, 0, 0, 0]
    browser.on_encoder_rotated(encoder(1), 10)            # Factory: Bass -> Keys (a folder)
    browser.state[2] = 0
    assert browser.selected_address() == f"{browser.factory}/Keys/EP"
    browser.state = [2, 5, 0, 0, 0, 0, 0, 0]               # past the end of User
    assert browser.selected_address() is None


def test_a_user_preset(browser):
    browser.on_encoder_rotated(encoder(0), 20)            # Factory -> User
    assert browser.current_address == f"{browser.user}/Mine"


def test_a_mono2k_track_selects_a_sound_id(browser):
    browser.m2k_instrument = lambda name: MagicMock()
    browser.m2k_sounds = MagicMock()
    browser.m2k_sounds.tree.return_value = {"Factory": {"KICK": {"BOOM808": "Factory/KICK/BOOM808"}}}
    assert browser.selected_address() == "Factory/KICK/BOOM808"


# --- issue 199: device pages are built only when the layout changes ----------------------

def range_def(n):
    return {"$type": "control-range", "label": f"C{n}", "address": f"/c/{n}", "min": 0, "max": 1}


def switch_def(sizes):
    """A switch whose groups have ``sizes`` controls each."""
    return {"$type": "control-switch", "groups": [
        {"$type": "group", "label": f"G{g}", "controls": [range_def(100 * g + i) for i in range(n)]}
        for g, n in enumerate(sizes)
    ]}


@pytest.fixture
def device():
    from osc_controls import OSCControl, OSCControlSwitch
    from types import SimpleNamespace

    switch = OSCControlSwitch(switch_def([3, 1]), dispatcher=MagicMock())
    controls = [OSCControl(range_def(i)) for i in range(6)] + [switch] + [OSCControl(range_def(9))]
    return SimpleNamespace(controls=controls, switch=switch)


def labels(pages):
    from osc_controls import ControlSpacer
    return [["-" if isinstance(c, ControlSpacer) else c.label for c in page] for page in pages]


def test_reading_pages_again_reuses_the_layout(device):
    from modes.osc_device import cached_pages
    first = cached_pages(device)
    assert cached_pages(device) is first
    assert labels(first) == [["C0", "C1", "C2", "C3", "C4", "C5", "-", "-"],
                             ["G0", "C0", "C1", "C2", "C9"]]


def test_a_switch_on_another_group_lays_the_page_out_again(device):
    from modes.osc_device import cached_pages
    cached_pages(device)
    device.switch.value = 1.0                          # (a group of 1: padded to 3, see below)
    assert labels(cached_pages(device))[1] == ["G1", "C100", "-", "-", "C9"]
    device.switch.value = 0.0                          # (and back: the first layout again)
    assert labels(cached_pages(device))[1] == ["G0", "C0", "C1", "C2", "C9"]


def test_new_controls_in_the_same_list_lay_it_out_again(device):
    from osc_controls import OSCControl
    from modes.osc_device import cached_pages
    first = cached_pages(device)
    device.controls[:] = [OSCControl(range_def(50 + i)) for i in range(len(device.controls))]
    again = cached_pages(device)
    assert again is not first
    assert labels(again)[0][0] == "C50"


def test_the_layout_matches_building_it_fresh(device):
    from modes.osc_device import build_pages, cached_pages
    assert labels(cached_pages(device)) == labels(build_pages(device.controls))


def test_osc_device_pages_are_cached():
    from pythonosc.dispatcher import Dispatcher
    from modes.osc_device import OSCDevice

    osc = {"client": MagicMock(), "server": None, "dispatcher": Dispatcher()}
    config = {"name": "Long", "controls": [range_def(i) for i in range(20)]}
    dev = OSCDevice(config, osc, app=MagicMock(), osc_in_port=1, osc_out_port=2)
    assert dev.pages is dev.pages
    assert dev.get_visible_controls() is dev.pages[0]
