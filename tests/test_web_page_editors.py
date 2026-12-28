"""The web page's sequence and sound editors (#180), and the controls' set_to."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import definitions
from osc_controls import OSCControl, OSCControlMacro, OSCControlMenu, OSCControlSwitch
from sequencer.sequencer_metro import Gate
from tests.test_clip_copy_paste import clips, seq  # noqa: F401  (fixture)
from tests.test_seq_state_saving import in_tmp_dir  # noqa: F401  (autouse fixture)
from tests.test_web_page import call, login, page  # noqa: F401  (fixture)
from web_page import sequence, sound


def run(coroutine):
    return asyncio.run(coroutine)


# ------------------------------------------------------------- the controls

def range_config(label="Cutoff", address="/a", lo=0.0, hi=1.0, **more):
    return {"$type": "control-range", "label": label, "address": address, "min": lo, "max": hi, **more}


def menu_config(label="Mode", address="/m", n=3):
    return {"$type": "control-menu", "items": [
        {"$type": "menu-item", "label": f"{label} {i}", "onselect": {"$type": "message", "address": address, "value": i}}
        for i in range(n)]}


def switch_config():
    def group(label, value, *controls):
        return {"$type": "group", "label": label, "onselect": {"$type": "message", "address": "/type", "value": value},
                "controls": list(controls)}
    return {"$type": "control-switch", "groups": [
        group("Classic", 0, range_config("Shape", "/shape")),
        group("Sine", 1, range_config("Feedback", "/fb"), menu_config("Wave", "/w", 2)),
    ]}


def test_a_range_is_set_within_its_limits():
    sent = []
    control = OSCControl(range_config(lo=-1.0, hi=1.0), send_osc_func=lambda a, v: sent.append((a, v)))
    control.set_to(0.25)
    control.set_to(5)
    assert control.value == 1.0 and sent == [("/a", 0.25), ("/a", 1.0)] and control.turns == 2


def test_a_macro_is_set_on_all_its_params():
    sent = []
    macro = OSCControlMacro({"$type": "control-macro", "label": "M", "params": [{"address": "/x"}, {"address": "/y"}]},
                            send_osc_func=lambda a, v: sent.append((a, v)))
    macro.set_to(0.5)
    macro.set_to(-3)
    assert sent == [("/x", 0.5), ("/y", 0.5), ("/x", 0.0), ("/y", 0.0)]


def test_a_menu_sends_only_a_new_choice():
    sent = []
    menu = OSCControlMenu(menu_config(), send_osc_func=lambda a, v: sent.append((a, v)))
    menu.set_to(2)
    menu.set_to(2)
    menu.set_to(99)
    assert menu.value == 2 and sent == [("/m", 2.0)]


def test_a_switch_moves_to_a_group_and_tells_the_synth():
    sent = []
    switch = OSCControlSwitch(switch_config(), send_osc_func=lambda a, v: sent.append((a, v)), dispatcher=MagicMock())
    sent.clear()
    switch.set_to(1)
    assert switch.value == switch.knob_value == 1.0 and switch.label == "Sine"
    assert ("/type", 1.0) in sent
    sent.clear()
    switch.set_to(1)
    assert sent == []
    switch.set_to(-4)
    assert switch.value == 0.0


# --------------------------------------------------------------- the clips

@pytest.fixture
def editor(clips):  # noqa: F811
    app = clips.app
    app.clip_selection_mode = clips
    clips.initialize()
    return clips


def test_the_clip_a_track_plays_is_read_from_its_sequencer(editor):
    s = seq(editor)
    for k in range(8):
        s.set_state("octave", 2 * 8 + k, 6)
    s.set_state("gate", 3 * 8 + 1, Gate.TIE)
    s.locks[9][0][0] = 0.5
    t = sequence.table(editor.app, "INST1", 0)
    assert t["playing"] and t["pages"] == 1 and t["stages"] == 8
    assert t["octave"][2] == 6 and t["gate"][3][1] == "tie"
    assert t["locks"][1] and not t["locks"][0]
    assert t["lengths"]["pitch"] == 8 and "gate" not in t["lengths"]


def test_editing_the_playing_clip_changes_the_sequencer_and_the_pads(editor):
    metro = editor.app.metro_sequencer_mode
    sequence.edit(editor.app, "INST1", 0, {"layer": "pitch", "stage": 4, "value": 7})
    s = seq(editor)
    assert s.pitch[32:40] == [7] * 8
    metro.update_pads_to_seq_state.assert_called_with("INST1")
    sequence.edit(editor.app, "INST1", 0, {"layer": "gate", "stage": 0, "value": ["on", "off", "tie"] + ["none"] * 5})
    assert s.gate[:4] == [Gate.ON, Gate.OFF, Gate.TIE, Gate.NONE]
    sequence.edit(editor.app, "INST1", 0, {"layer": "probability", "stage": 1, "value": 3})
    assert s.mutes_skips[9:16] == [False, False, False, True, False, False, False]
    assert sequence.table(editor.app, "INST1", 0)["probability"][1] == 3
    sequence.edit(editor.app, "INST1", 0, {"layer": "skip", "stage": 1, "value": True})
    assert s.mutes_skips[8] is True
    sequence.edit(editor.app, "INST1", 0, {"length": "velocity", "value": 5})
    assert s.get_track_length("velocity") == 5


def test_editing_another_clip_writes_only_its_file(editor):
    assert sequence.table(editor.app, "INST1", 3)["playing"] is False
    sequence.edit(editor.app, "INST1", 3, {"layer": "octave", "stage": 7, "value": 2})
    saved = json.loads(seq(editor).read_clip(3))
    assert saved["octave"][56:64] == [2] * 8
    assert seq(editor).octave[56] != 2 or editor.last_pad_in_column_pressed["INST1"][0] != 3   # (not the one playing)
    assert sequence.table(editor.app, "INST1", 3)["octave"][7] == 2
    sequence.edit(editor.app, "INST1", 3, {"length": "pitch", "value": 3})
    assert json.loads(seq(editor).read_clip(3))["track_lengths"] == {"pitch": 3}
    sequence.edit(editor.app, "INST1", 3, {"length": "pitch", "value": 8})
    assert "track_lengths" not in json.loads(seq(editor).read_clip(3))


def test_a_file_clips_later_pages_are_edited_in_more_pages(editor):
    dump = json.loads(json.dumps(sequence.sequencer_metro.init_state()))
    dump["timing"] = {"pages": 2}
    dump["more_pages"] = [{"locks": [[1 * 8 + 2, 0, 3, 0.7]], **sequence.sequencer_metro.empty_page()}]
    seq(editor).write_clip(2, json.dumps(dump))
    t = sequence.table(editor.app, "INST1", 2)
    assert t["stages"] == 16 and t["locks"][9] and not t["locks"][1]
    sequence.edit(editor.app, "INST1", 2, {"layer": "velocity", "stage": 12, "value": 4})
    saved = json.loads(seq(editor).read_clip(2))
    assert saved["more_pages"][0]["velocity"][32:40] == [4] * 8
    assert saved["more_pages"][0]["locks"] == [[10, 0, 3, 0.7]]       # (left alone)
    assert saved["timing"] == {"pages": 2}


def test_a_clip_with_no_file_starts_empty_and_gets_one(editor):
    assert seq(editor).read_clip(5) is None
    assert sequence.table(editor.app, "INST1", 5)["gate"][0][0] == "on"
    sequence.edit(editor.app, "INST1", 5, {"layer": "octave", "stage": 0, "value": 1})
    assert json.loads(seq(editor).read_clip(5))["octave"][0] == 1


@pytest.mark.parametrize("change, why", [
    ("nope", "No such change"),
    ({"layer": "pitch", "stage": 8, "value": 1}, "No such stage"),
    ({"layer": "pitch", "stage": 0, "value": 13}, "No such value"),
    ({"layer": "octave", "stage": 0, "value": 8}, "No such value"),
    ({"layer": "octave", "stage": 0, "value": True}, "No such value"),
    ({"layer": "aux_3", "stage": 0, "value": 1}, "No such row"),
    ({"layer": "skip", "stage": 0, "value": 1}, "No such value"),
    ({"layer": "probability", "stage": 0, "value": 7}, "No such probability"),
    ({"layer": "gate", "stage": 0, "value": ["on"] * 7}, "No such gate"),
    ({"layer": "gate", "stage": 0, "value": ["none"] * 8}, "go up from its first"),
    ({"layer": "gate", "stage": 0, "value": ["on", "none", "on"] + ["none"] * 5}, "go up from its first"),
    ({"layer": "gate", "stage": 0, "value": ["maybe"] + ["none"] * 7}, "No such gate"),
    ({"length": "gate", "value": 3}, "has no length"),
    ({"length": "pitch", "value": 0}, "No such length"),
    ({"length": "pitch", "value": 9}, "No such length"),
])
def test_edits_that_make_no_sense_are_refused(editor, change, why):
    with pytest.raises(definitions.ActionRefused, match=why):
        sequence.edit(editor.app, "INST1", 0, change)


def test_the_clip_routes(page, editor):  # noqa: F811
    page.app = editor.app
    _, cookie = login(page)
    response = call(page, "GET", "/api/clip", cookie=cookie)
    assert response.status == 400
    from web_page.http_server import Request
    get = run(page.handle(Request("GET", "/api/clip", {"track": ["INST1"], "clip": ["0"]},
                                  {"cookie": f"pushpin_web={cookie}"})))
    assert get.status == 200 and json.loads(get.body)["playing"]
    response = call(page, "POST", "/api/clip", {"track": "INST1", "clip": 0,
                                               "change": {"layer": "octave", "stage": 0, "value": 3}}, cookie=cookie)
    assert response.status == 200 and json.loads(response.body)["clip"]["octave"][0] == 3
    response = call(page, "POST", "/api/clip", {"track": "INST1", "clip": 0,
                                               "change": {"layer": "octave", "stage": 0, "value": 9}}, cookie=cookie)
    body = json.loads(response.body)
    assert response.status == 409 and body["error"] == "No such value" and body["clip"]["octave"][0] == 3
    assert call(page, "POST", "/api/clip", {"track": "INST9", "clip": 0, "change": {}}, cookie=cookie).status == 404


# ---------------------------------------------------------------- the sound

@pytest.fixture
def sound_app(app):
    sent = []
    send = lambda a, v: sent.append((a, v))   # noqa: E731
    dispatcher = MagicMock()
    osc = SimpleNamespace(label="Osc 1", query_all=MagicMock(), pages=[
        [OSCControlSwitch(switch_config(), send_osc_func=send, dispatcher=dispatcher),
         OSCControl(range_config("Pitch", "/p", -7.0, 7.0), send_osc_func=send)],
        [OSCControlMacro({"$type": "control-macro", "label": "Macro 1", "params": [{"address": "/m1"}]},
                         send_osc_func=send),
         OSCControlMenu(menu_config(), send_osc_func=send)],
    ])
    matrix = SimpleNamespace(label="Mod Matrix")                 # (no pages)
    app.instruments = {"T1": SimpleNamespace(current_devices=[osc], devices_modulation=[matrix, osc])}
    presets = app.preset_selection_mode
    presets.current_slot.return_value = 2
    presets.slot_label.return_value = "Deep Bass"
    presets.slot_kind.return_value = "surge"
    app.sent = sent
    return app


def test_the_sound_is_its_device_pages(sound_app):
    d = sound.describe(sound_app, "T1", refresh=True)
    assert (d["slot"], d["sound"], d["engine"]) == (2, "Deep Bass", "Surge")
    assert [dev["label"] for dev in d["devices"]] == ["Osc 1", "Mod Matrix"]      # (each device once)
    assert d["devices"][1] == {"label": "Mod Matrix", "editable": False, "pages": []}
    switch, pitch = d["devices"][0]["pages"][0]
    assert switch["kind"] == "switch" and switch["items"] == ["Classic", "Sine"] and switch["index"] == 0
    assert switch["children"][0]["label"] == "Shape" and switch["children"][0]["path"] == [0, 0, 0, 0]
    assert pitch["kind"] == "range" and (pitch["min"], pitch["max"]) == (-7.0, 7.0) and pitch["path"] == [0, 0, 1]
    macro, menu = d["devices"][0]["pages"][1]
    assert macro["text"] == "0%" and menu["kind"] == "menu" and menu["items"][1] == "Mode 1"
    sound_app.instruments["T1"].current_devices[0].query_all.assert_called_once()


def test_setting_controls(sound_app):
    assert sound.set_control(sound_app, "T1", [0, 0, 1], "Pitch", 2.5) == "Pitch set"
    assert ("/p", 2.5) in sound_app.sent
    sound.set_control(sound_app, "T1", [0, 0, 0], "Classic", 1)               # the switch, to Sine
    d = sound.describe(sound_app, "T1")
    assert [c["label"] for c in d["devices"][0]["pages"][0][0]["children"]] == ["Feedback", "Wave 0"]
    sound.set_control(sound_app, "T1", [0, 0, 0, 0], "Feedback", 0.3)
    assert ("/fb", 0.3) in sound_app.sent
    sound.set_control(sound_app, "T1", [0, 1, 1], "Mode 0", 2)
    assert ("/m", 2.0) in sound_app.sent


@pytest.mark.parametrize("path, label, value, why", [
    ([0, 0, 0, 0], "Shape", 0.5, "changed"),           # (the switch shows Sine now: Feedback is there)
    ([0, 0, 1], "Cutoff", 0.5, "changed"),
    ([0, 5, 0], "Pitch", 0.5, "changed"),
    ([9, 0, 0], "Pitch", 0.5, "changed"),
    ([0, 0], "Pitch", 0.5, "No such control"),
    ([0, 0, -1], "Pitch", 0.5, "No such control"),
    ([0, 0, 1], "Pitch", "1", "No such value"),
    ([0, 0, 1], "Pitch", float("nan"), "No such value"),
    ([0, 0, 1], "Pitch", True, "No such value"),
    ([0, 1, 1], "Mode 0", 1.5, "No such choice"),
])
def test_settings_that_dont_fit_are_refused(sound_app, path, label, value, why):
    sound.set_control(sound_app, "T1", [0, 0, 0], "Classic", 1)
    with pytest.raises(definitions.ActionRefused, match=why):
        sound.set_control(sound_app, "T1", path, label, value)


def test_the_sound_routes(page, sound_app):  # noqa: F811
    page.app = sound_app
    _, cookie = login(page)
    from web_page.http_server import Request
    get = run(page.handle(Request("GET", "/api/sound", {"track": ["T1"], "refresh": ["1"]},
                                  {"cookie": f"pushpin_web={cookie}"})))
    assert get.status == 200 and json.loads(get.body)["devices"][0]["label"] == "Osc 1"
    ok = call(page, "POST", "/api/sound", {"track": "T1", "path": [0, 0, 1], "label": "Pitch", "value": 1.0}, cookie=cookie)
    assert ok.status == 200 and json.loads(ok.body)["message"] == "Pitch set"
    bad = call(page, "POST", "/api/sound", {"track": "T1", "path": [0, 0, 1], "label": "Nope", "value": 1.0}, cookie=cookie)
    assert bad.status == 409 and "devices" in json.loads(bad.body)["sound"]
    assert call(page, "POST", "/api/sound", [], cookie=cookie).status == 400
