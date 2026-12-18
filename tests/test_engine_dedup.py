"""engine.py without its duplicated code (issue 216)."""
import asyncio
from unittest.mock import MagicMock

import pytest

from engine import ExternalEngine, SurgeXTEngine, duplex_port_slot


@pytest.mark.parametrize("name, slot", [
    ("input_1", ("inputs", "Input 0", "L")),
    ("input_2", ("inputs", "Input 0", "R")),
    ("input_8", ("inputs", "Input 3", "R")),
    ("input_16", ("inputs", "Input 7", "R")),
    ("output_1", ("outputs", "Output 0", "L")),
    ("output_9", ("outputs", "Output 4", "L")),
    ("output_16", ("outputs", "Output 7", "R")),
])
def test_duplex_port_slots(name, slot):
    assert duplex_port_slot(name) == slot
    assert duplex_port_slot(f"pure_data:{name}", "pure_data:") == slot


@pytest.mark.parametrize("name", ["input_0", "input_17", "output_01", "capture_1", "input_1x", "monitor_FL"])
def test_other_ports_have_no_slot(name):
    assert duplex_port_slot(name) is None


def test_the_prefix_must_match():
    assert duplex_port_slot("input_1", "pure_data:") is None
    assert duplex_port_slot("pure_data:input_1") is None


def client(cid, pid, name="x"):
    return {"type": "PipeWire:Interface:Client", "id": cid,
            "info": {"props": {"application.process.id": pid, "application.name": name}}}


def node(nid, cid):
    return {"type": "PipeWire:Interface:Node", "id": nid, "info": {"props": {"client.id": cid}}}


GRAPH = [client(1, 100), client(2, 200, "overwitch-service"), node(10, 1), node(11, 1), node(20, 2), node(30, 3)]


def test_an_engine_finds_the_nodes_of_its_own_process():
    eng = SurgeXTEngine.__new__(SurgeXTEngine)
    eng.app = MagicMock(pipewire=GRAPH)
    eng.PID = 100
    nodes = asyncio.run(eng.get_instrument_nodes())
    assert [n["id"] for n in nodes] == [10, 11]


def test_overwitch_is_found_by_name_and_its_pid_learnt():
    eng = ExternalEngine.__new__(ExternalEngine)
    eng.app = MagicMock(pipewire=GRAPH)
    eng.PID = None
    nodes = asyncio.run(eng.get_instrument_nodes())
    assert [n["id"] for n in nodes] == [20]
    assert eng.getPID() == 200


def test_every_engine_has_the_pipewire_getters():
    for cls in (SurgeXTEngine, ExternalEngine):
        eng = cls.__new__(cls)
        eng.PID = 7
        eng.pipewire = {"id": 3, "info": {"props": {"object.serial": 99}}}
        assert (eng.getPID(), eng.getInstrumentPipewireID(), eng.getObjectSerial()) == (7, 3, 99)
