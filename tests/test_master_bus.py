"""The master bus: Pressure5 -> Inflamer in a PipeWire filter-chain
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
    PARAMS,
    PARAMS_BY_KEY,
    PLAYBACK_NODE,
    MasterBus,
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


def test_chain_order_is_compressor_then_saturation():
    assert [p.name for p in master_bus.CHAIN] == ["comp", "sat"]
    assert [p.uri for p in master_bus.CHAIN] == [
        "https://hannesbraun.net/ns/lv2/airwindows/pressure5",
        "https://hannesbraun.net/ns/lv2/airwindows/inflamer",
    ]


def test_conf_links_each_plugin_into_the_next():
    conf = filter_chain_conf(defaults())
    for link in ('{ output = "comp:outL" input = "sat:inL" }',
                 '{ output = "comp:outR" input = "sat:inR" }'):
        assert link in conf
    assert 'inputs  = [ "comp:inL" "comp:inR" ]' in conf
    assert 'outputs = [ "sat:outL" "sat:outR" ]' in conf


def test_conf_starts_every_knob_at_its_value():
    values = defaults() | {"pressure": 0.4, "drive": 0.75}
    conf = filter_chain_conf(values)
    assert '"pressure" = 0.4' in conf
    assert '"drywet" = 1.0' in conf
    assert '"drive" = 0.75' in conf
    assert '"effect" = 0.5' in conf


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
    names = {p.name for p in master_bus.CHAIN}
    for p in PARAMS:
        node, symbol = p.control.split(":")
        assert node in names and symbol


def test_pages_split_compressor_and_saturation():
    assert {p.control.split(":")[0] for p in COMP_PARAMS} == {"comp"}
    assert {p.control.split(":")[0] for p in DRIVE_PARAMS} == {"sat"}
    assert len(COMP_PARAMS) <= 8 and len(DRIVE_PARAMS) <= 8          # one encoder each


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
])
def test_value_text(key, value, text):
    assert PARAMS_BY_KEY[key].text(value) == text


def test_keys_are_unique_and_every_knob_starts_in_range():
    assert len(PARAMS_BY_KEY) == len(PARAMS)
    assert all(0.0 <= p.default <= 1.0 for p in PARAMS)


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
