"""PyshaApp's core plumbing (issue 221: app.py was half untested): Push events
reaching the modes, MIDI input setup, the settings file, the work done
between frames, the overlay toggles and setting up a newly connected Push."""
import json
import logging
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import app as app_module
import definitions
from app import PyshaApp


def bare_app():
    a = PyshaApp.__new__(PyshaApp)
    a.previously_active_mode_for_xor_group = {}
    a.active_modes = []
    return a


def mode(name, handles=False):
    m = MagicMock(name=name)
    for event in ("on_pad_pressed", "on_pad_released", "on_pad_aftertouch", "on_button_pressed",
                  "on_button_released", "on_encoder_rotated", "on_encoder_touched",
                  "on_encoder_released", "on_touchstrip", "on_sustain_pedal"):
        getattr(m, event).return_value = handles
    return m


# --- Push events reach the modes, top-most first -----------------------------------------

EVENTS = [
    ("on_pad_pressed", (36, (7, 0), 100), ("on_pad_pressed", (36, (7, 0), 100))),
    ("on_pad_released", (36, (7, 0), 0), ("on_pad_released", (36, (7, 0), 0))),
    ("on_pad_aftertouch", (36, (7, 0), 50), ("on_pad_aftertouch", (36, (7, 0), 50))),
    ("on_button_pressed", ("Play",), ("on_button_pressed", ("Play",))),
    ("on_button_released", ("Play",), ("on_button_released", ("Play",))),
    ("on_encoder_rotated", ("Track1 Encoder", 1), ("on_encoder_rotated", ("Track1 Encoder", 1))),
    ("on_encoder_touched", ("Track1 Encoder",), ("on_encoder_touched", ("Track1 Encoder",))),
    ("on_encoder_released", ("Track1 Encoder",), ("on_encoder_released", ("Track1 Encoder",))),
    ("on_touchstrip", (64,), ("on_touchstrip", (64,))),
    ("on_sustain_pedal", (True,), ("on_sustain_pedal", (True,))),
]


@pytest.mark.parametrize("handler, args, expected", EVENTS)
def test_an_event_goes_down_the_modes_until_one_handles_it(monkeypatch, handler, args, expected):
    bottom, middle, top = mode("bottom"), mode("middle", handles=True), mode("top")
    a = bare_app()
    a.active_modes = [bottom, middle, top]
    a.note_shift = MagicMock()
    monkeypatch.setattr(app_module, "app", a, raising=False)
    getattr(app_module, handler)(None, *args)
    method, method_args = expected
    getattr(top, method).assert_called_once_with(*method_args)
    getattr(middle, method).assert_called_once_with(*method_args)
    getattr(bottom, method).assert_not_called()


def test_shift_is_noted_before_and_after_the_modes(monkeypatch):
    a = bare_app()
    a.note_shift = MagicMock()
    order = []
    top = mode("top")
    top.on_button_pressed.side_effect = lambda name: order.append("mode pressed")
    top.on_button_released.side_effect = lambda name: order.append("mode released")
    a.note_shift.side_effect = lambda name, down: order.append(f"shift {down}")
    a.active_modes = [top]
    monkeypatch.setattr(app_module, "app", a, raising=False)
    app_module.on_button_pressed(None, "Shift")
    app_module.on_button_released(None, "Shift")
    assert order == ["shift True", "mode pressed", "mode released", "shift False"]


def test_an_event_before_the_app_exists_is_logged(monkeypatch, caplog):
    monkeypatch.delattr(app_module, "app", raising=False)
    app_module.on_pad_pressed(None, 36, (7, 0), 100)
    assert "Error" in caplog.text


# --- MIDI input -------------------------------------------------------------------------

PORTS = ["Ableton Push 2 Live Port", "Keystep 20:0", "RtMidi Input", "Midi Through Port-0", "Drum Pad 24:0"]


@pytest.fixture
def midi(monkeypatch):
    opened = {}

    def open_input(name):
        if name.startswith("Broken"):
            raise IOError(name)
        port = MagicMock(name=name)
        port.name = name
        opened[name] = port
        return port

    fake = MagicMock()
    fake.get_input_names.return_value = list(PORTS)
    fake.open_input.side_effect = open_input
    monkeypatch.setattr(app_module, "mido", fake)
    a = bare_app()
    a.midi_in = a.notes_midi_in = None
    return a, opened, fake


@pytest.mark.parametrize("init, port_attr, handler", [
    ("init_midi_in", "midi_in", "midi_in_handler"),
    ("init_notes_midi_in", "notes_midi_in", "notes_midi_in_handler"),
])
def test_a_midi_input_opens_by_part_of_its_name(midi, init, port_attr, handler):
    a, opened, _ = midi
    getattr(a, init)("Keystep")
    assert a.available_midi_in_device_names == ["Keystep 20:0", "Drum Pad 24:0"]   # (not Push, RtMidi, Through)
    port = getattr(a, port_attr)
    assert port is opened["Keystep 20:0"]
    assert port.callback == getattr(a, handler)


@pytest.mark.parametrize("init, port_attr", [("init_midi_in", "midi_in"), ("init_notes_midi_in", "notes_midi_in")])
def test_no_midi_input_closes_the_open_one(midi, init, port_attr):
    a, _, _ = midi
    getattr(a, init)("Keystep")
    port = getattr(a, port_attr)
    getattr(a, init)(None)
    port.close.assert_called_once()
    assert port.callback is None and getattr(a, port_attr) is None


def test_an_unknown_or_broken_midi_input_leaves_none_open(midi, caplog):
    caplog.set_level(logging.WARNING)       # (push2_python sets the root logger to ERROR)
    a, _, fake = midi
    a.init_midi_in("Nothing like it")
    assert a.midi_in is None
    fake.get_input_names.return_value = ["Broken Synth 1:0"]
    a.init_midi_in("Broken")
    assert a.midi_in is None
    assert "Could not connect" in caplog.text


@pytest.mark.parametrize("setter, attribute", [("set_midi_in_channel", "midi_in_channel"),
                                               ("set_midi_out_channel", "midi_out_channel")])
def test_midi_channels_clamp_or_wrap(setter, attribute):
    a = bare_app()
    for value, wrap, expected in [(5, False, 5), (16, False, 15), (-2, False, -1), (16, True, -1), (-2, True, 15)]:
        getattr(a, setter)(value, wrap=wrap)
        assert getattr(a, attribute) == expected, (value, wrap)


def test_picking_an_input_by_index(midi):
    a, opened, _ = midi
    a.available_midi_in_device_names = ["Keystep 20:0", "Drum Pad 24:0"]
    a.set_midi_in_device_by_index(1)
    assert a.midi_in is opened["Drum Pad 24:0"]
    a.set_midi_in_device_by_index(5)                        # out of range: none
    assert a.midi_in is None


# --- the settings file ------------------------------------------------------------------

def test_settings_are_saved_with_every_modes_own(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    a = bare_app()
    a.midi_in_channel, a.midi_out_channel = 2, -1
    a.midi_in = MagicMock()
    a.midi_in.name = "Keystep 20:0"                         # the ":N" port number goes
    a.midi_out = a.notes_midi_in = None
    a.use_push2_display, a.target_frame_rate = True, 30
    melodic = definitions.PyshaMode.__new__(definitions.PyshaMode)
    melodic.get_settings_to_save = lambda: {"root_midi_note": 62}
    a.melodic_mode = melodic
    a.save_current_settings_to_file()
    saved = json.loads((tmp_path / "settings.json").read_text())
    assert saved["default_midi_in_device_name"] == "Keystep "   # (the last 4 characters go)
    assert saved["midi_in_default_channel"] == 2 and saved["root_midi_note"] == 62
    assert saved["default_midi_out_device_name"] is None


# --- between frames ------------------------------------------------------------------------

@pytest.fixture
def looping():
    a = bare_app()
    a.push_connection = MagicMock()
    a.button_lights = MagicMock()
    a.metro_sequencer_mode = MagicMock()
    a.preset_selection_mode = MagicMock()
    a.global_timeline = MagicMock()
    a.pads_need_update = a.buttons_need_update = True
    a.timeline_needs_reset = True
    a.active_modes = [mode("osc"), mode("metro")]
    return a


def test_the_delayed_work_runs_once_per_frame(looping):
    looping.check_for_delayed_actions()
    looping.push_connection.poll.assert_called_once()
    for m in looping.active_modes:
        m.check_for_delayed_actions.assert_called_once()
        m.update_pads.assert_called_once()
        m.update_buttons.assert_called_once()
    looping.global_timeline.reset.assert_called_once()
    assert (looping.pads_need_update, looping.buttons_need_update, looping.timeline_needs_reset) == (False, False, False)
    looping.metro_sequencer_mode.refresh_sequencer_params.assert_called_once()
    looping.preset_selection_mode.autosave_m2k.assert_called_once()
    looping.metro_sequencer_mode.autosave_scale_state.assert_called_once()

    looping.check_for_delayed_actions()                      # nothing new: no redraw
    for m in looping.active_modes:
        m.update_pads.assert_called_once()


def test_a_failed_autosave_is_logged_and_the_frame_goes_on(looping, caplog):
    caplog.set_level(logging.WARNING)
    looping.preset_selection_mode.autosave_m2k.side_effect = OSError("disk full")
    looping.check_for_delayed_actions()
    looping.metro_sequencer_mode.autosave_scale_state.assert_called_once()
    assert "mono2k autosave failed" in caplog.text


def test_a_menu_that_takes_every_button_lights_only_its_own(looping):
    menu = mode("rename")
    menu.lit.return_value = {"Play"}
    menu.KEEP_LIGHTS = ()
    looping.active_modes.append(menu)
    looping.update_menu_lights()
    looping.button_lights.show_only.assert_called_once_with({"Play"}, keep=())
    looping.active_modes[-1] = SimpleNamespace()             # a page without lit()
    looping.update_menu_lights()
    looping.button_lights.show_all.assert_called_once()


def test_queued_tasks_start_in_order():
    import asyncio
    a = bare_app()
    a.tasks, a.queue, ran = set(), [], []

    async def job(n):
        ran.append(n)

    async def go():
        a.queue.extend([job(1), job(2), None, job(3)])
        await a.queue_tasks()
        await asyncio.sleep(0)
    asyncio.run(go())
    assert ran == [1, 2, 3] and a.queue == []


# --- overlays -------------------------------------------------------------------------------

def test_settings_open_then_page_on_then_close():
    a = bare_app()
    a.settings_mode, a.metro_sequencer_mode = MagicMock(), MagicMock()
    a.settings_mode.move_to_next_page.side_effect = [False, True]
    a.toggle_and_rotate_settings_mode()
    assert a.settings_mode in a.active_modes
    a.toggle_and_rotate_settings_mode()                       # page 2
    assert a.settings_mode in a.active_modes
    a.toggle_and_rotate_settings_mode()                       # past the last page: closed
    assert a.settings_mode not in a.active_modes
    a.settings_mode.deactivate.assert_called_once()


@pytest.fixture
def overlays():
    a = bare_app()
    for name in ("engine_selection_mode", "mixer_mode", "menu_mode", "preset_selection_mode",
                 "clip_selection_mode", "metro_sequencer_mode", "osc_mode", "mute_mode"):
        setattr(a, name, MagicMock(name=name, xor_group="pads" if name in
                                   ("preset_selection_mode", "clip_selection_mode",
                                    "metro_sequencer_mode", "mute_mode") else None))
    a.active_modes = [a.osc_mode, a.metro_sequencer_mode]
    return a


def test_the_mixer_closes_the_other_overlays_first(overlays):
    a = overlays
    a.toggle_engine_selection_mode()
    assert a.engine_selection_mode in a.active_modes
    a.toggle_mixer_mode()
    assert a.mixer_mode in a.active_modes and a.engine_selection_mode not in a.active_modes
    a.toggle_mixer_mode()
    assert a.mixer_mode not in a.active_modes
    a.mixer_mode.deactivate.assert_called_once()


def test_the_mute_page_closes_the_preset_page_first(overlays):
    a = overlays
    a.toggle_preset_selection_mode()
    a.set_mute_mode()
    assert a.preset_selection_mode not in a.active_modes
    assert a.active_modes[-1] is a.mute_mode


# --- a Push being connected ---------------------------------------------------------------

def test_a_new_push_gets_the_palette_and_every_mode_redrawn():
    a = bare_app()
    a.push = MagicMock()
    a.button_lights = MagicMock()
    a.active_modes = [mode("osc"), mode("metro")]
    a.on_midi_push_connection_established()
    assert a.push.set_color_palette_entry.call_count == len(definitions.COLORS_NAMES)
    a.push.reapply_color_palette.assert_called_once()
    a.push.buttons.set_all_buttons_color.assert_called_once_with(color=definitions.BLACK)
    for m in a.active_modes:
        m.activate.assert_called_once()
        m.update_pads.assert_called_once()
    a.button_lights.forget_shown.assert_called_once()


# --- logging ------------------------------------------------------------------------------

@pytest.fixture
def root_logger():
    root = logging.getLogger()
    saved = (root.level, list(root.handlers))
    yield root
    root.handlers[:] = saved[1]
    root.setLevel(saved[0])


def test_logging_shows_info_even_though_push2_python_set_it_up(root_logger):
    import push2_python  # noqa: F401  (it calls basicConfig(level=ERROR) on import)
    app_module.configure_logging()
    assert root_logger.level == logging.INFO
    assert [h.stream for h in root_logger.handlers if isinstance(h, logging.StreamHandler)] == [sys.stderr]
    assert logging.getLogger("modes.osc_mode").isEnabledFor(logging.INFO)
