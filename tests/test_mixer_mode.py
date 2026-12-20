"""MIX: the mixer page, every track's synth level (page 1) and post-synth fader
(page 2), encoders 1-8 turning tracks 1-8 (#109); then the master bus's
compressor (Master Comp) and saturation (Master Drive)."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import push2_python.constants as B
import pytest

import definitions
from app import PyshaApp
from modes.main_controls_mode import MainControlsMode
from master_bus import COMP_PARAMS, DRIVE_PARAMS, MasterBus
from m2k_reverb import M2KReverb
from modes.mixer_mode import (
    COMP_PAGE, DRIVE_PAGE, EQ_PAGE, FADER_PAGE, REVERB_PAGE, SYNTH_PAGE, MixerMode, fader_db_text)
from user_interface.recording_context import RecordingContext

ENCODERS = [getattr(B, f"ENCODER_TRACK{i}_ENCODER") for i in range(1, 9)]


class FakeInstrument:
    def __init__(self, volume=1.0):
        self.instrument_global_volume = volume
        self.set_global_volume = MagicMock(side_effect=self._set)

    def _set(self, position):
        self.instrument_global_volume = position


@pytest.fixture
def mixer(app, tmp_path):
    names = [f"Pushpin {i}" for i in range(8)]
    app.instrument_selection_mode.instruments_info = [
        {"instrument_short_name": n, "color": definitions.COLORS_NAMES[i]} for i, n in enumerate(names)
    ]
    app.instrument_selection_mode.selected_instrument = 2
    app.instruments = {n: FakeInstrument(1.0 - i / 10) for i, n in enumerate(names)}
    app.volumes = [0.5 + i / 100 for i in range(16)]
    app.master_bus = MasterBus(saved={}, state_path=str(tmp_path / "master-bus.json"))
    app.m2k_reverb = M2KReverb(lambda: MagicMock(), state_path=str(tmp_path / "m2k-reverb.json"))
    app.queue = []
    MixerMode.page = SYNTH_PAGE
    app.metro_sequencer_mode.disable_controls = False
    return MixerMode(app, settings=None)


# ------------------------------------------------------------------ levels


def test_opens_on_the_synth_page(mixer):
    assert mixer.page == SYNTH_PAGE


def test_synth_page_shows_each_tracks_synth_volume(mixer, app):
    assert [mixer.level(i) for i in range(8)] == pytest.approx([1.0 - i / 10 for i in range(8)])


def test_fader_page_shows_each_tracks_fader(mixer):
    mixer.set_page(FADER_PAGE)
    assert [mixer.level(i) for i in range(8)] == pytest.approx([0.5 + 2 * i / 100 for i in range(8)])


def test_encoder_n_turns_track_n_synth_volume(mixer, app):
    assert mixer.on_encoder_rotated(ENCODERS[3], -5) is True
    inst = app.instruments["Pushpin 3"]
    inst.set_global_volume.assert_called_once_with(pytest.approx(0.65))
    # the others are left alone
    assert all(not app.instruments[f"Pushpin {i}"].set_global_volume.called for i in range(8) if i != 3)


def test_synth_volume_clamps_at_the_top(mixer, app):
    mixer.on_encoder_rotated(ENCODERS[0], 10)
    assert app.instruments["Pushpin 0"].instrument_global_volume == 1.0


def test_encoder_n_turns_track_n_fader_on_the_fader_page(mixer, app):
    mixer.set_page(FADER_PAGE)
    assert mixer.on_encoder_rotated(ENCODERS[6], 2) is True
    app.adjust_track_volume_at.assert_called_once_with(6, 2)
    app.instruments["Pushpin 6"].set_global_volume.assert_not_called()


def test_a_slot_without_a_track_does_nothing(mixer, app):
    app.instrument_selection_mode.instruments_info = app.instrument_selection_mode.instruments_info[:4]
    assert mixer.on_encoder_rotated(ENCODERS[5], 1) is True        # still the mixer's
    assert mixer.level(5) is None
    assert not any(i.set_global_volume.called for i in app.instruments.values())


def test_tempo_swing_and_master_go_on_to_the_page_underneath(mixer):
    for name in (B.ENCODER_TEMPO_ENCODER, B.ENCODER_SWING_ENCODER, B.ENCODER_MASTER_ENCODER):
        assert mixer.on_encoder_rotated(name, 1) is None


def test_track_encoder_touches_stay_in_the_mixer(mixer):
    assert mixer.on_encoder_touched(ENCODERS[6]) is True            # (mod matrix's delete knob)
    assert mixer.on_encoder_released(ENCODERS[6]) is True
    assert mixer.on_encoder_touched(B.ENCODER_SWING_ENCODER) is None


# ------------------------------------------------------------------ buttons


def lit(push, button):
    """The color ``button`` was last given."""
    return [c.args[1] for c in push.buttons.set_button_color.call_args_list if c.args[0] == button][-1]


def test_the_page_buttons_go_to_the_sequencer_under_it(mixer, push):
    """They choose the page of the clip the pads still show."""
    mixer.on_button_pressed(B.BUTTON_UPPER_ROW_6)
    push.buttons.set_button_color.reset_mock()
    for button in (B.BUTTON_PAGE_LEFT, B.BUTTON_PAGE_RIGHT):
        assert mixer.on_button_pressed(button) is None
        assert (mixer.page, mixer.device.page) == (REVERB_PAGE, 0)
    mixer.update_buttons()
    assert not {B.BUTTON_PAGE_LEFT, B.BUTTON_PAGE_RIGHT} & {
        c.args[0] for c in push.buttons.set_button_color.call_args_list}


def test_the_slots_button_again_turns_its_page(mixer):
    """As a synth's device button does."""
    for page in (0, 1, 0):
        mixer.on_button_pressed(B.BUTTON_UPPER_ROW_6)
        assert (mixer.page, mixer.device.page) == (REVERB_PAGE, page)
    mixer.on_button_pressed(B.BUTTON_UPPER_ROW_6)
    mixer.on_button_pressed(B.BUTTON_UPPER_ROW_3)
    mixer.on_button_pressed(B.BUTTON_UPPER_ROW_6)                 # back from another slot: its first page
    assert mixer.device.page == 0


def test_mix_closes_the_mixer(mixer, app):
    app.is_mode_active.return_value = True
    assert mixer.on_button_pressed(B.BUTTON_MIX) is True
    app.toggle_mixer_mode.assert_called_once()


def test_upper_row_buttons_1_and_2_pick_the_slot_as_on_a_device_page(mixer, app):
    assert mixer.on_button_pressed(B.BUTTON_UPPER_ROW_2) is True
    assert mixer.page == FADER_PAGE
    assert mixer.on_button_pressed(B.BUTTON_UPPER_ROW_1) is True
    assert mixer.page == SYNTH_PAGE
    app.toggle_mixer_mode.assert_not_called()


def test_the_other_upper_row_buttons_do_nothing_underneath(mixer, app):
    assert mixer.on_button_pressed(B.BUTTON_UPPER_ROW_7) is True
    assert mixer.page == SYNTH_PAGE


def test_left_and_right_are_dark_and_stay(mixer, push):
    """On a synth they go between its two rows of devices; the mixer has one row."""
    mixer.set_page(FADER_PAGE)
    for button in (B.BUTTON_LEFT, B.BUTTON_RIGHT):
        assert lit(push, button) == definitions.BLACK
        assert mixer.on_button_pressed(button) is True             # (nor does the page underneath move)
        assert mixer.page == FADER_PAGE


def test_slot_buttons_are_white_not_the_tracks_colour(mixer, app, push):
    app.instrument_selection_mode.get_current_instrument_color.return_value = definitions.YELLOW
    mixer.update_buttons()
    push.buttons.set_button_color.assert_any_call(B.BUTTON_UPPER_ROW_1, definitions.WHITE)
    push.buttons.set_button_color.assert_any_call(B.BUTTON_UPPER_ROW_2, definitions.OFF_BTN_COLOR)
    push.buttons.set_button_color.assert_any_call(B.BUTTON_UPPER_ROW_3, definitions.OFF_BTN_COLOR)
    push.buttons.set_button_color.assert_any_call(B.BUTTON_UPPER_ROW_4, definitions.OFF_BTN_COLOR)
    push.buttons.set_button_color.assert_any_call(B.BUTTON_UPPER_ROW_5, definitions.OFF_BTN_COLOR)
    push.buttons.set_button_color.assert_any_call(B.BUTTON_UPPER_ROW_7, definitions.BLACK)
    mixer.set_page(FADER_PAGE)
    push.buttons.set_button_color.assert_any_call(B.BUTTON_UPPER_ROW_2, definitions.WHITE)


def test_selected_slot_is_a_white_box_with_black_text(mixer, app):
    app.instrument_selection_mode.get_current_instrument_color.return_value = definitions.YELLOW
    ctx = RecordingContext()
    mixer.update_display(ctx, 960, 160)
    white = tuple(definitions.get_color_rgb_float(definitions.WHITE))
    black = tuple(definitions.get_color_rgb_float(definitions.BLACK))
    colours = [tuple(c[1:]) for c in ctx.commands if c[0] == "set_source_rgb"]
    # (the black-out first) then Synth: white box, black text; Post-fader: black box, white text
    assert colours[1:5] == [white, black, black, white]


@pytest.mark.parametrize("button", [B.BUTTON_BROWSE, B.BUTTON_SESSION, B.BUTTON_MUTE, B.BUTTON_NOTE, B.BUTTON_LAYOUT])
def test_another_mode_button_closes_the_mixer_then_does_its_job(mixer, app, button):
    app.is_mode_active.side_effect = lambda mode: mode is mixer
    assert mixer.on_button_pressed(button) is None                 # passed on
    app.toggle_mixer_mode.assert_called_once()


def test_track_select_and_play_pass_through(mixer, app):
    assert mixer.on_button_pressed(B.BUTTON_LOWER_ROW_4) is None
    assert mixer.on_button_pressed(B.BUTTON_PLAY) is None
    app.toggle_mixer_mode.assert_not_called()


def test_mix_button_opens_the_mixer_from_main_controls(app):
    mode = MainControlsMode(app, settings=None)
    assert mode.on_button_pressed(B.BUTTON_MIX) is True
    app.toggle_mixer_mode.assert_called_once()


def test_browse_goes_back_to_presets_open_under_the_mixer(mixer, app):
    """Passed on, it would have closed them too and landed on the device page."""
    app.is_mode_active.side_effect = lambda mode: mode in (mixer, app.preset_selection_mode)
    assert mixer.on_button_pressed(B.BUTTON_BROWSE) is True
    app.toggle_mixer_mode.assert_called_once()


# ------------------------------------------------------------------ MNM Reverb


def test_reverb_knobs(mixer, app):
    mixer.set_page(REVERB_PAGE)
    mixer.on_encoder_rotated(ENCODERS[0], 5)
    assert app.m2k_reverb.values["decay"] == 43
    mixer.set_page(REVERB_PAGE, 1)
    mixer.on_encoder_rotated(ENCODERS[3], 1)
    assert app.m2k_reverb.values["freeze"] == 127
    mixer.on_encoder_rotated(ENCODERS[6], 1)                       # no knob there
    assert app.queue == []                                         # (the master bus's sends)


def test_freeze_is_a_switch(mixer, app):
    mixer.set_page(REVERB_PAGE, 1)
    for clicks, value in ((1, 127), (1, 127), (-1, 0), (-1, 0)):
        mixer.on_encoder_rotated(ENCODERS[3], clicks)
        assert app.m2k_reverb.values["freeze"] == value


def test_the_reverbs_other_page_is_previewed_along_the_bottom(mixer):
    """As on a synth's device with two pages: the page shown big, the other small."""
    first, second = ("Decay", "Return"), ("Width", "Duck", "Crunch", "Freeze")
    for page, big, small in ((0, first, second), (1, second, first)):
        mixer.set_page(REVERB_PAGE, page)
        sizes = dict(sized_text(mixer))
        assert all(sizes[name] > sizes[other] for name in big for other in small)


def test_the_knob_slots_are_drawn_as_a_synths_device(mixer, app):
    """The very same calls: nothing of the mixer's own on top."""
    from modes.osc_device import OSCDevice
    import m2k_reverb
    device = OSCDevice(m2k_reverb.DEVICE, {"client": MagicMock(), "dispatcher": MagicMock()}, app=app,
                       get_color=lambda: definitions.WHITE, osc_in_port=1, osc_out_port=2)
    for control in device.controls:
        control.value = app.m2k_reverb.values[control.address[1:]]
    app.steps_held = []
    synth, mix = RecordingContext(), RecordingContext()
    device.draw(synth)
    mixer.set_page(REVERB_PAGE)
    mixer.update_display(mix, 960, 160)
    assert mix.commands[-len(synth.commands):] == synth.commands


def test_a_held_step_shows_none_of_the_synths_locks(mixer, app):
    mixer.set_page(REVERB_PAGE)
    app.steps_held = []
    before = drawn_text(mixer)
    app.steps_held = [0]
    app.metro_sequencer_mode.instrument_sequencers = MagicMock()
    assert drawn_text(mixer) == before


def test_settings_changed_meanwhile_show_when_the_mixer_opens(mixer, app):
    mixer.set_page(REVERB_PAGE)
    app.m2k_reverb.set_value("decay", 127)
    mixer.activate()
    assert "24 s" in drawn_text(mixer)


def test_reverb_page_says_when_there_is_no_mono2k(mixer, app):
    app.m2k_reverb = M2KReverb(lambda: None, state_path=app.m2k_reverb.state_path)
    mixer.set_page(REVERB_PAGE)
    assert any("isn't running" in t for t in drawn_text(mixer))


def drawn_text(mixer):
    ctx = RecordingContext()
    mixer.update_display(ctx, 960, 160)
    return [c[1] for c in ctx.commands if c[0] == "show_text"]


def sized_text(mixer):
    """(text, font size) of everything drawn."""
    ctx = RecordingContext()
    mixer.update_display(ctx, 960, 160)
    size, out = None, []
    for c in ctx.commands:
        if c[0] == "set_font_size":
            size = c[1]
        elif c[0] == "show_text":
            out.append((c[1], size))
    return out


def test_display_is_a_device_page_of_track_faders(mixer, app):
    app.instrument_selection_mode.get_current_instrument_color.return_value = definitions.YELLOW
    texts = drawn_text(mixer)
    assert texts[:2] == ["Synth", "Post-fader"]                     # the slot row
    assert [t for t in texts if t.startswith("Trk ")] == [f"Trk {i}" for i in range(1, 9)]
    assert texts.count("Post-fader") == 1


def test_each_fader_has_its_value_above_it_the_turned_ones_bigger(mixer):
    from modes.mixer_mode import VALUE_FONT_ACTIVE, VALUE_FONT_INACTIVE
    drawn = sized_text(mixer)
    # track 1: synth 100 (turned, big), then its post-fader in dB (small)
    assert ("100", VALUE_FONT_ACTIVE) in drawn
    assert (fader_db_text(0.5), VALUE_FONT_INACTIVE) in drawn
    assert ("30", VALUE_FONT_ACTIVE) in drawn                       # track 8's synth
    mixer.set_page(FADER_PAGE)
    drawn = sized_text(mixer)
    assert ("100", VALUE_FONT_INACTIVE) in drawn
    assert (fader_db_text(0.5), VALUE_FONT_ACTIVE) in drawn
    assert (fader_db_text(0.64), VALUE_FONT_ACTIVE) in drawn        # track 8's post-fader


def test_values_stay_inside_their_tracks_column(mixer):
    ctx = RecordingContext()
    mixer.set_page(FADER_PAGE)
    mixer.update_display(ctx, 960, 160)
    commands = ctx.commands
    for n, c in enumerate(commands):
        if c[0] == "show_text" and c[1].endswith("dB"):
            x = next(m[1] for m in reversed(commands[:n]) if m[0] == "move_to")
            column = int(x // 120)
            width = ctx.text_extents(c[1])[2]                       # (last font set: close enough)
            assert column * 120 <= x and x + width <= (column + 1) * 120 + 1


def test_display_leaves_the_track_strip_at_the_bottom(mixer):
    ctx = RecordingContext()
    mixer.update_display(ctx, 960, 160)
    assert ("rectangle", 0, 0, 960, 140) in ctx.commands


def test_fader_db_text():
    assert fader_db_text(1.0) == "0.0 dB"
    assert fader_db_text(0.9) == "-6.0 dB"
    assert fader_db_text(0.0) == "-inf dB"


# ------------------------------------------------------------------ the app


def fake_app():
    fake = SimpleNamespace(active_modes=["main", "osc"], buttons_need_update=False)
    fake.mixer_mode = MagicMock()
    fake.engine_selection_mode = MagicMock()
    fake.menu_mode = MagicMock()
    fake.is_mode_active = lambda m: m in fake.active_modes
    fake.toggle_engine_selection_mode = MagicMock(
        side_effect=lambda: fake.active_modes.remove(fake.engine_selection_mode))
    fake.toggle_menu_mode = MagicMock()
    fake.close_scale_menu = MagicMock()
    return fake


def test_toggle_puts_the_mixer_on_top_and_takes_it_off():
    fake = fake_app()
    PyshaApp.toggle_mixer_mode(fake)
    assert fake.active_modes[-1] is fake.mixer_mode
    fake.mixer_mode.activate.assert_called_once()
    PyshaApp.toggle_mixer_mode(fake)
    assert fake.mixer_mode not in fake.active_modes
    fake.mixer_mode.deactivate.assert_called_once()
    assert fake.buttons_need_update is True


def test_opening_the_mixer_closes_the_engine_menu():
    fake = fake_app()
    fake.active_modes.append(fake.engine_selection_mode)
    PyshaApp.toggle_mixer_mode(fake)
    fake.toggle_engine_selection_mode.assert_called_once()
    assert fake.active_modes == ["main", "osc", fake.mixer_mode]


def test_adjust_track_volume_at_moves_both_channels():
    fake = SimpleNamespace(volumes=[0.5] * 16, set_main_volumes=MagicMock())
    PyshaApp.adjust_track_volume_at(fake, 3, 4)
    assert fake.volumes[6] == fake.volumes[7] == pytest.approx(0.54)
    assert fake.volumes[5] == fake.volumes[8] == 0.5
    fake.set_main_volumes.assert_called_once()


def bar_widths(mixer):
    """The line widths of the coloured bars drawn, in order (the thick ones)."""
    ctx = RecordingContext()
    mixer.update_display(ctx, 960, 160)
    return [c[1] for c in ctx.commands if c[0] == "set_line_width" and c[1] > 2]


def test_the_other_faders_arrow_is_smaller_still(mixer):
    from modes.mixer_mode import ACTIVE_SCALE, FADER_TRIANGLE_SIZE, INACTIVE_ARROW_SCALE
    ctx = RecordingContext()
    mixer.update_display(ctx, 960, 160)
    # each arrow: move_to the tip, line_to the back corner 2 x size to its left
    widths = []
    cmds = ctx.commands
    for n in range(len(cmds) - 3):
        if cmds[n][0] == "move_to" and cmds[n + 1][0] == "line_to" and cmds[n + 3][0] == "close_path":
            widths.append(round(cmds[n][1] - cmds[n + 1][1], 6))
    assert widths == [round(2 * FADER_TRIANGLE_SIZE * ACTIVE_SCALE, 6),
                      round(2 * FADER_TRIANGLE_SIZE * INACTIVE_ARROW_SCALE, 6)] * 8


def test_every_track_shows_both_faders_the_turned_one_bigger(mixer):
    from modes.mixer_mode import ACTIVE_SCALE, FADER_BAR_WIDTH, INACTIVE_SCALE
    big, small = FADER_BAR_WIDTH * ACTIVE_SCALE, FADER_BAR_WIDTH * INACTIVE_SCALE
    assert bar_widths(mixer) == [big, small] * 8                    # synth turned, then fader
    mixer.set_page(FADER_PAGE)
    assert bar_widths(mixer) == [small, big] * 8


def test_a_tracks_two_values_never_touch():
    from modes.mixer_mode import VALUE_GAP, VALUE_MARGIN, place_values
    # a small synth value, and a long dB value that would run into it if centred
    lx, rx = place_values(0, 120, (43, 18), (83, 62))
    assert lx + 18 + VALUE_GAP <= rx + 1e-9
    assert lx >= VALUE_MARGIN and rx + 62 <= 120 - VALUE_MARGIN
    # with room to spare both stay centred over their faders
    assert place_values(0, 120, (43, 18), (83, 20)) == (34, 73)


def sized_positioned_text(draw):
    """(text, font size, baseline y) of everything ``draw(ctx)`` writes."""
    ctx = RecordingContext()
    draw(ctx)
    out, size, y = [], None, None
    for c in ctx.commands:
        if c[0] == "set_font_size":
            size = c[1]
        elif c[0] == "move_to":
            y = c[2]
        elif c[0] == "show_text":
            out.append((c[1], size, y))
    return out


def test_names_and_turned_values_match_a_device_pages_text(mixer):
    """No jump switching between a synth page and the mixer: a track's name and
    its turned value sit where OSCControl.draw puts a control's, the same size."""
    from osc_controls import OSCControl
    control = OSCControl({"$type": "control-range", "label": "Trk 1", "address": "/x", "min": 0.0, "max": 1.0})
    control.value = 1.0
    (_, name_size, name_y), (_, value_size, value_y) = sized_positioned_text(lambda ctx: control.draw(ctx, 0))[:2]
    drawn = sized_positioned_text(lambda ctx: mixer.update_display(ctx, 960, 160))
    assert ("Trk 1", name_size, name_y) in drawn
    assert ("100", value_size, value_y) in drawn                    # track 1's synth volume, turned


# ------------------------------------------------------------------ the master bus


def test_upper_row_buttons_3_and_4_pick_master_comp_and_master_drive(mixer):
    assert mixer.on_button_pressed(B.BUTTON_UPPER_ROW_3) is True
    assert mixer.page == COMP_PAGE
    assert mixer.on_button_pressed(B.BUTTON_UPPER_ROW_4) is True
    assert mixer.page == DRIVE_PAGE


def test_slot_row_names_the_master_pages(mixer):
    assert drawn_text(mixer)[:4] == ["Synth", "Post-fader", "Master Comp", "Master Drive"]


def test_master_comp_page_shows_the_compressors_knobs(mixer):
    mixer.set_page(COMP_PAGE)
    texts = drawn_text(mixer)
    for label in ("Pressure", "Speed", "Mewiness", "PawClaw", "Output", "Mix"):
        assert label in texts
    assert "25%" in texts and "0.0 dB" in texts and "100%" in texts
    assert not any(t.startswith("Trk ") for t in texts)             # no track faders


def test_master_drive_page_shows_the_saturations_knobs(mixer):
    mixer.set_page(DRIVE_PAGE)
    texts = drawn_text(mixer)
    assert {"Type", "Drive", "Curve", "Mix", "Output", "Inflate"} <= set(texts)
    assert "50%" in texts


def test_the_type_knob_picks_a_saturation_three_clicks_at_a_time(mixer, app):
    mixer.set_page(DRIVE_PAGE)
    picked = []
    for _ in range(15):
        mixer.on_encoder_rotated(ENCODERS[0], 1)
        picked.append(app.master_bus.values["drive_type"])
    assert sorted(set(picked)) == [0, 1, 2, 3, 4]                   # every one, none skipped
    assert "Fold" in drawn_text(mixer)
    for _ in range(20):
        mixer.on_encoder_rotated(ENCODERS[0], -1)
    assert app.master_bus.values["drive_type"] == 0


def test_master_eq_is_the_fifth_slot(mixer, app):
    assert mixer.on_button_pressed(B.BUTTON_UPPER_ROW_5) is True
    assert mixer.page == EQ_PAGE
    texts = drawn_text(mixer)
    assert {"Master EQ", "Low", "Mid", "High", "Low Freq", "High Freq", "103 Hz", "1.1 kHz"} <= set(texts)
    mixer.on_encoder_rotated(ENCODERS[2], -3)                       # high, half a dB a click
    assert app.master_bus.values["eq_high"] == -1.5
    assert "-1.5 dB" in drawn_text(mixer)
    mixer.on_encoder_rotated(ENCODERS[2], 100)
    assert app.master_bus.values["eq_high"] == 12.0


def test_master_page_says_when_the_bus_isnt_running(mixer, app):
    mixer.set_page(COMP_PAGE)
    assert any("not running" in t for t in drawn_text(mixer))
    app.master_bus.node_id = 5
    app.master_bus.inputs = {"FL": 1, "FR": 2}
    app.master_bus.outputs = {"FL": 3, "FR": 4}
    assert not any("not running" in t for t in drawn_text(mixer))


def test_encoder_n_turns_the_master_pages_nth_knob(mixer, app):
    mixer.set_page(COMP_PAGE)
    assert mixer.on_encoder_rotated(ENCODERS[0], 4) is True         # pressure, 1% a click
    assert app.master_bus.values["pressure"] == pytest.approx(0.29)
    mixer.set_page(DRIVE_PAGE)
    mixer.on_encoder_rotated(ENCODERS[3], 10)                       # mix, 1% a click
    assert app.master_bus.values["drive_mix"] == pytest.approx(0.6)
    # the tracks' levels are left alone
    assert all(not inst.set_global_volume.called for inst in app.instruments.values())
    app.adjust_track_volume_at.assert_not_called()


def test_encoders_past_a_master_pages_knobs_do_nothing(mixer, app):
    mixer.set_page(DRIVE_PAGE)
    before = dict(app.master_bus.values)
    assert mixer.on_encoder_rotated(ENCODERS[len(DRIVE_PARAMS)], 5) is True
    assert app.master_bus.values == before


def test_turning_a_master_knob_sends_it_when_the_bus_runs(mixer, app):
    bus = app.master_bus
    bus.node_id, bus.inputs, bus.outputs = 5, {"FL": 1, "FR": 2}, {"FL": 3, "FR": 4}
    mixer.set_page(COMP_PAGE)
    mixer.on_encoder_rotated(ENCODERS[1], 1)
    mixer.on_encoder_rotated(ENCODERS[1], 1)
    assert len(app.queue) == 1                                      # one send for both clicks
    app.queue.pop().close()


def test_master_page_knobs_are_white(mixer, app):
    mixer.set_page(COMP_PAGE)
    assert all(knob.get_color_func() == definitions.WHITE for knob in mixer.device.controls)
