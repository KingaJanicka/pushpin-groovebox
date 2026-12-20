"""The master bus: compressor, saturation, EQ and clipper in a PipeWire filter-chain
(master_bus.py). Nothing here starts PipeWire: spawning, pw-cli and pw-link are
all injected fakes."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

import master_bus
from master_bus import (
    CAPTURE_NODE,
    COMP_PARAMS,
    DRIVE_PARAMS,
    DRIVE_TYPES,
    EQ_PARAMS,
    PARAMS,
    PARAMS_BY_KEY,
    PLAYBACK_NODE,
    MasterBus,
    chain_controls,
    chain_links,
    filter_chain_conf,
    set_param_args,
)


@pytest.fixture
def bus(tmp_path):
    return MasterBus(saved={}, state_path=str(tmp_path / "master-bus.json"),
                     spawn=AsyncMock(), run=AsyncMock(), link=AsyncMock())


def turn(bus, key, clicks):
    return bus.set_value(key, bus.values[key] + clicks * master_bus.STEP)


def running(bus):
    bus.node_id, bus.inputs, bus.outputs = 50, {"FL": 501, "FR": 502}, {"FL": 601, "FR": 602}
    return bus


def defaults():
    return {p.key: p.default for p in PARAMS}


# ------------------------------------------------------------------ the chain


def path(start, end):
    """Every way from one port to another through the chain, as the nodes passed."""
    inner = {}
    for out, inp in chain_links():
        inner.setdefault(out, []).append(inp)
    def walk(port, seen):
        if port == end:
            yield seen
        for inp in inner.get(port, []):
            node, symbol = inp.split(":")
            out = symbol.replace("in", "out") if symbol.startswith("in") else "Out"
            yield from walk(f"{node}:{out}", [*seen, node])
    return list(walk(start, []))


@pytest.mark.parametrize("side", ["L", "R"])
def test_the_compressor_feeds_every_saturation_then_the_eq_then_the_clipper(side):
    tail = [f"drive{side}", "eq", "clip"]
    assert path(f"comp:out{side}", f"clip:out{side}") == [
        [f"pre{side}", "tape", *tail], [f"pre{side}", "desk", *tail], [f"pre{side}", "crunch", *tail],
        [f"pre{side}", "fold", *tail], tail, ["sat", *tail]]


def test_each_input_has_one_connection_and_the_mixers_order_is_the_types():
    inputs = [inp for _, inp in chain_links()]
    assert len(inputs) == len(set(inputs))
    for i, drive_type in enumerate(DRIVE_TYPES):
        assert (f"{drive_type.plugin.name}:outL", f"driveL:In {i + 2}") in chain_links()


def test_conf_has_every_node_link_and_both_ends():
    conf = filter_chain_conf(defaults())
    for plugin in master_bus.PLUGINS:
        assert f'type = lv2 name = {plugin.name} plugin = "https://hannesbraun.net/ns/lv2/airwindows/' in conf
    for out, inp in chain_links():
        assert f'{{ output = "{out}" input = "{inp}" }}' in conf
        assert all(f" name = {port.split(':')[0]} " in conf for port in (out, inp))
    assert 'inputs  = [ "comp:inL" "comp:inR" ]' in conf
    assert 'outputs = [ "clip:outL" "clip:outR" ]' in conf


def test_conf_starts_every_knob_at_its_value():
    values = defaults() | {"pressure": 0.4, "drive": 0.75}
    conf = filter_chain_conf(values)
    assert '"pressure" = 0.4' in conf
    assert '"drywet" = 1.0' in conf
    assert '"drive" = 0.75' in conf
    assert '"effect" = 1.0' in conf and '"Gain 1" = 0.5 "Gain 2" = 0.5 "Gain 3" = 0.0' in conf      # half wet


def test_conf_nodes_are_named_and_never_autoconnected():
    conf = filter_chain_conf(defaults())
    assert f'capture.props  = {{ node.name = "{CAPTURE_NODE}" node.autoconnect = false }}' in conf
    assert f'playback.props = {{ node.name = "{PLAYBACK_NODE}" node.autoconnect = false }}' in conf
    assert "libpipewire-module-filter-chain" in conf


def test_conf_braces_balance():
    conf = filter_chain_conf(defaults())
    assert conf.count("{") == conf.count("}")
    assert conf.count("[") == conf.count("]")


def test_every_control_names_a_node_in_the_chain():
    nodes = {port.split(":")[0] for link in chain_links() for port in link}
    assert {name.split(":")[0] for name in chain_controls(defaults())} <= nodes


def test_every_knob_changes_something():
    """(Curve and Drive on a type that has them)"""
    for p in PARAMS:
        values = defaults() | {"drive_type": 3.0}
        assert chain_controls(values) != chain_controls(values | {p.key: p.range[0]}), p.key


def test_a_page_fits_the_encoders():
    assert all(len(page) <= 8 for page in (COMP_PARAMS, DRIVE_PARAMS, EQ_PARAMS))


# ------------------------------------------------------------------ the saturation


def drive(**values):
    return chain_controls(defaults() | values)


def test_settings_saved_before_there_were_types_sound_the_same(tmp_path):
    """Inflate, mixed with the dry signal as the plugin's own Mix did."""
    bus = MasterBus(saved={"drive": 0.75, "curve": 0.54, "drive_mix": 0.35}, state_path=str(tmp_path / "x.json"))
    controls = chain_controls(bus.values)
    assert (controls["sat:drive"], controls["sat:curve"]) == (0.75, 0.54)
    assert [controls[f"driveL:Gain {n}"] for n in range(1, 7)] == [0.65, 0.35, 0, 0, 0, 0]
    assert controls["eq:bass"] == controls["eq:mid"] == controls["eq:treble"] == 0


@pytest.mark.parametrize("kind", range(1, 5))
def test_only_the_chosen_type_is_heard_and_both_sides_match(kind):
    controls = drive(drive_type=kind, drive_mix=1.0)
    heard = [n for n in range(1, 7) if controls[f"driveL:Gain {n}"]]
    assert heard == [kind + 2]
    assert all(value == controls[name.replace("L:", "R:")] for name, value in controls.items() if "L:" in name)


@pytest.mark.parametrize("kind", range(1, 5))
def test_more_drive_feeds_it_harder_and_takes_the_loudness_off(kind):
    soft, hard = (drive(drive_type=kind, drive=d, drive_mix=1.0) for d in (0.2, 0.9))
    assert hard["preL:Mult"] > 5 * soft["preL:Mult"]
    assert hard[f"driveL:Gain {kind + 2}"] < soft[f"driveL:Gain {kind + 2}"]


def test_the_loudness_table_is_read_between_its_points():
    crunch = DRIVE_TYPES[3]
    assert master_bus.loudness(crunch, 0.5, 0.5) == pytest.approx(17.0)
    assert master_bus.loudness(crunch, 0.0, 0.25) == pytest.approx(3.25)
    assert master_bus.loudness(crunch, 1.0, 1.0) == pytest.approx(18.8)
    assert master_bus.loudness(DRIVE_TYPES[0], 1.0, 1.0) == 0.0


def test_output_turns_the_dry_signal_down_too():
    quiet = drive(drive_type=1, drive_output=0.25)
    loud = drive(drive_type=1)
    for n in (1, 3):
        assert quiet[f"driveL:Gain {n}"] == pytest.approx(loud[f"driveL:Gain {n}"] / 4, abs=1e-4)


def test_a_saved_type_that_doesnt_exist_is_the_nearest(tmp_path):
    bus = MasterBus(saved={"drive_type": 9}, state_path=str(tmp_path / "x.json"))
    assert bus.values["drive_type"] == len(DRIVE_TYPES) - 1


# ------------------------------------------------------------------ the EQ


def test_the_eq_shows_where_its_bands_really_start():
    low, high = PARAMS_BY_KEY["eq_low_freq"], PARAMS_BY_KEY["eq_high_freq"]
    assert [low.text(v) for v in (0, low.default, 1)] == ["40 Hz", "103 Hz", "798 Hz"]
    assert [high.text(v) for v in (0, high.default, 1)] == ["289 Hz", "1.1 kHz", "5.9 kHz"]
    controls = drive(eq_low_freq=1.0, eq_high_freq=0.0, eq_low=3.5)
    assert (controls["eq:bassFrq"], controls["eq:trebFrq"], controls["eq:bass"]) == (1600.0, 1.0, 3.5)


def test_set_param_args():
    assert set_param_args(50, {"comp:pressure": 0.3, "sat:drive": 0.5}) == [
        "pw-cli", "set-param", "50", "Props", '{ params = [ "comp:pressure" 0.3 "sat:drive" 0.5 ] }'
    ]


# ------------------------------------------------------------------ knobs


def test_values_start_at_defaults(bus):
    assert bus.values == defaults()


def test_saved_values_are_clamped_and_bad_ones_ignored(tmp_path):
    bus = MasterBus(saved={"pressure": 10.0, "speed": "nope", "drive": 0.2},
                    state_path=str(tmp_path / "x.json"))
    assert bus.values["pressure"] == 1.0
    assert bus.values["speed"] == PARAMS_BY_KEY["speed"].default
    assert bus.values["drive"] == 0.2


def test_a_click_moves_a_knob_one_percent_and_clamps(bus):
    assert turn(bus, "pressure", 4) == pytest.approx(0.29)
    assert turn(bus, "pressure", 1000) == 1.0
    assert turn(bus, "drive", -3) == pytest.approx(0.47)
    assert turn(bus, "drive", -1000) == 0.0


@pytest.mark.parametrize("key, value, text", [
    ("pressure", 0.25, "25%"),
    ("comp_output", 0.5, "0.0 dB"),          # Pressure5's output: (2 x 0.5)^2 = unity
    ("comp_output", 1.0, "+12.0 dB"),
    ("comp_output", 0.25, "-12.0 dB"),
    ("comp_output", 0.0, "-inf dB"),
    ("drive_mix", 0.5, "50%"),
    ("drive_type", 3.0, "Crunch"),
    ("eq_low", 0.0, "0.0 dB"),
    ("eq_low", -4.5, "-4.5 dB"),
])
def test_value_text(key, value, text):
    assert PARAMS_BY_KEY[key].text(value) == text


def test_keys_are_unique_and_every_knob_starts_in_range():
    assert len(PARAMS_BY_KEY) == len(PARAMS)
    assert all(p.range[0] <= p.default <= p.range[1] for p in PARAMS)


# ------------------------------------------------------------------ sending


def test_nothing_is_sent_while_the_bus_isnt_running(bus):
    queue = []
    turn(bus, "pressure", 1)
    bus.schedule_flush(queue)
    assert queue == []


def test_a_fast_turn_goes_in_one_send(bus):
    running(bus)
    queue = []
    for _ in range(5):
        turn(bus, "pressure", 1)
        bus.schedule_flush(queue)
    turn(bus, "drive", 2)
    bus.schedule_flush(queue)
    assert len(queue) == 1
    asyncio.run(queue[0])
    bus._run.assert_awaited_once_with(*set_param_args(50, {"comp:pressure": 0.3, "sat:drive": 0.52}))
    # and once it's sent, the next change queues a new send
    turn(bus, "drive", 1)
    bus.schedule_flush(queue)
    assert len(queue) == 2
    queue[1].close()


def test_a_failed_send_doesnt_stop_later_ones(bus):
    running(bus)
    bus._run.side_effect = OSError("no pw-cli")
    queue = []
    turn(bus, "speed", 1)
    bus.schedule_flush(queue)
    asyncio.run(queue.pop())
    turn(bus, "speed", 1)
    bus.schedule_flush(queue)
    assert len(queue) == 1
    queue[0].close()


# ------------------------------------------------------------------ starting and routing


def test_start_writes_the_conf_and_runs_pipewire_with_it(bus, tmp_path):
    asyncio.run(bus.start())
    path = tmp_path / "master-bus.conf"
    assert path.read_text() == filter_chain_conf(bus.values)
    bus._spawn.assert_awaited_once_with("master-bus", "pipewire", "-c", str(path))


def test_stop_terminates_a_running_chain(bus):
    bus.process = MagicMock(returncode=None)
    bus.stop()
    bus.process.terminate.assert_called_once_with()


def test_stop_leaves_an_exited_chain_alone(bus):
    bus.process = MagicMock(returncode=1)
    bus.stop()
    bus.process.terminate.assert_not_called()


def _node(node_id, name):
    return {"id": node_id, "type": "PipeWire:Interface:Node", "info": {"props": {"node.name": name}}}


def _port(port_id, node_id, channel, direction):
    return {"id": port_id, "type": "PipeWire:Interface:Port",
            "info": {"direction": direction, "props": {"node.id": node_id, "audio.channel": channel}}}


def test_find_ports_in_a_pw_dump(bus):
    dump = [
        _node(50, CAPTURE_NODE), _node(60, PLAYBACK_NODE), _node(70, "something else"),
        _port(501, 50, "FL", "input"), _port(502, 50, "FR", "input"),
        _port(601, 60, "FL", "output"), _port(602, 60, "FR", "output"),
        _port(701, 70, "FL", "input"),
        # a monitor port on the input side isn't an input
        _port(503, 50, "FL", "output"),
    ]
    assert bus.find_ports(dump) is True
    assert bus.node_id == 50
    assert bus.inputs == {"FL": 501, "FR": 502}
    assert bus.outputs == {"FL": 601, "FR": 602}


def test_no_chain_in_the_dump_means_not_available(bus):
    assert bus.find_ports([_node(70, "something else")]) is False
    assert bus.find_ports(None) is False
    assert bus.available is False


def test_route_sends_a_track_in_and_the_bus_out_once_per_output(bus):
    running(bus)
    asyncio.run(bus.route((203, 204), (901, 902)))
    asyncio.run(bus.route((205, 206), (901, 902)))
    assert [c.args for c in bus._link.await_args_list] == [
        (203, 501), (204, 502), (601, 901), (602, 902),   # track 1 in, the bus out
        (205, 501), (206, 502),                           # track 2 in: already out there
    ]


# ------------------------------------------------------------------ saving


def test_save_and_load_round_trip(bus, tmp_path):
    turn(bus, "pressure", 10)
    bus.save()
    assert json.loads((tmp_path / "master-bus.json").read_text())["pressure"] == 0.35
    again = MasterBus(state_path=str(tmp_path / "master-bus.json"))
    assert again.values == bus.values


def test_load_without_a_file_gives_defaults(tmp_path):
    assert MasterBus(state_path=str(tmp_path / "missing.json")).values == defaults()


def test_load_of_a_broken_file_gives_defaults(tmp_path):
    path = tmp_path / "broken.json"
    path.write_text("{not json")
    assert MasterBus(state_path=str(path)).values == defaults()


def test_save_to_an_unwritable_place_doesnt_raise(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("")
    MasterBus(saved={}, state_path=str(blocker / "sub" / "x.json")).save()


def test_send_is_the_seam_a_host_can_replace(tmp_path):
    """The browser demo's bus overrides send() to hand the controls to the page."""
    sent = []

    class PageBus(MasterBus):
        async def send(self, controls):
            sent.append(controls)

    bus = running(PageBus(saved={}, state_path=str(tmp_path / "x.json")))
    queue = []
    turn(bus, "drive", 1)
    bus.schedule_flush(queue)
    asyncio.run(queue.pop())
    assert sent == [{"sat:drive": 0.51}]


def test_starting_while_its_process_runs(bus):
    assert bus.starting is False
    bus.process = MagicMock(returncode=None)
    assert bus.starting is True
    bus.process.returncode = 1
    assert bus.starting is False


def test_looking_for_the_ports_quietly_does_not_warn(bus, monkeypatch):
    log = MagicMock()
    monkeypatch.setattr(master_bus, "logger", log)
    bus.find_ports([], quiet=True)
    log.warning.assert_not_called()
    bus.find_ports([])
    log.warning.assert_called_once()
