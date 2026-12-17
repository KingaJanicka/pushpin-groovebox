"""PipeWire command helpers (issue 197).

- A pw-link that couldn't be started raised UnboundLocalError (``proc``).
- getPipewireConfigForPID retried in a bare except, which also caught
  cancellation, and an empty pw-dump answer retried at once, forever.
- PyshaApp.get_pipewire_config retried by calling itself, forever.
"""
import asyncio
import json
from unittest.mock import AsyncMock, MagicMock

import pytest

import app as app_module
import engine
from app import PyshaApp


class FakeProcess:
    def __init__(self, stdout=b"", stderr=b"", error=None):
        self.stdout, self.stderr, self.error = stdout, stderr, error

    async def communicate(self):
        if self.error is not None:
            raise self.error
        return self.stdout, self.stderr


def spawner(*results):
    """A create_subprocess_exec stand-in: each call gives the next result
    (a FakeProcess, or an exception to raise); the last one repeats. Records
    each command line, its arguments joined by spaces."""
    calls = []

    async def spawn(*args, **kwargs):
        calls.append(" ".join(args))
        result = results[min(len(calls), len(results)) - 1]
        if isinstance(result, BaseException):
            raise result
        return result

    spawn.calls = calls
    return spawn


@pytest.fixture
def no_wait(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleep)
    return sleep


# --- pw-link ------------------------------------------------------------------------

@pytest.mark.parametrize("call", [
    lambda: engine.connectPipewireSourceToPipewireDest(10, 20),
    lambda: engine.disconnectPipewireSourceFromPipewireDest(10, 20),
    lambda: engine.disconnectPipewireLink(30),
])
def test_a_pw_link_that_cant_start_is_logged_not_raised(monkeypatch, caplog, call):
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawner(FileNotFoundError("pw-link")))
    asyncio.run(call())
    assert "could not run" in caplog.text


def test_pw_link_commands(monkeypatch):
    spawn = spawner(FakeProcess())
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    asyncio.run(engine.connectPipewireSourceToPipewireDest(10, 20))
    asyncio.run(engine.disconnectPipewireSourceFromPipewireDest(10, 20))
    asyncio.run(engine.disconnectPipewireLink(30))
    assert spawn.calls == ["pw-link 10 20", "pw-link -d 10 20", "pw-link -d 30"]


# --- an engine's nodes ----------------------------------------------------------------

def node(pid, inputs):
    return {"info": {"props": {"application.process.id": pid}, "n-input-ports": inputs}}


def test_nodes_are_found_once_pw_dump_lists_them(monkeypatch, no_wait):
    both = json.dumps([node(7, 0), node(7, 2), node(8, 2)]).encode()
    spawn = spawner(FakeProcess(b""), FakeProcess(json.dumps([node(7, 2)]).encode()), FakeProcess(both))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    nodes = asyncio.run(engine.getPipewireConfigForPID(7))
    assert nodes == {"input": node(7, 2), "output": node(7, 0)}
    assert len(spawn.calls) == 3


def test_an_empty_answer_counts_as_a_failed_attempt(monkeypatch, no_wait):
    spawn = spawner(FakeProcess(b""))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    with pytest.raises(Exception, match="unable to get nodes"):
        asyncio.run(engine.getPipewireConfigForPID(7))
    assert len(spawn.calls) == engine.PIPEWIRE_NODE_ATTEMPTS
    assert no_wait.await_count == engine.PIPEWIRE_NODE_ATTEMPTS


def test_cancelling_the_node_search_cancels_it(monkeypatch, no_wait):
    spawn = spawner(FakeProcess(error=asyncio.CancelledError()))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(engine.getPipewireConfigForPID(7))
    assert len(spawn.calls) == 1


# --- the whole graph ------------------------------------------------------------------

@pytest.fixture
def pysha():
    app = PyshaApp.__new__(PyshaApp)
    app.pipewire = None
    return app


def test_the_graph_is_read(pysha, monkeypatch, no_wait):
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawner(FakeProcess(b'[{"id": 1}]')))
    asyncio.run(pysha.get_pipewire_config())
    assert pysha.pipewire == [{"id": 1}]


def test_pipewire_coming_up_late_is_waited_for(pysha, monkeypatch, no_wait):
    spawn = spawner(OSError("no pipewire"), OSError("no pipewire"), FakeProcess(b"[]"))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    asyncio.run(pysha.get_pipewire_config())
    assert pysha.pipewire == []
    assert len(spawn.calls) == 3


def test_pipewire_never_coming_up_gives_up(pysha, monkeypatch, no_wait, caplog):
    spawn = spawner(OSError("no pipewire"))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    asyncio.run(pysha.get_pipewire_config())
    assert len(spawn.calls) == app_module.PIPEWIRE_DUMP_ATTEMPTS
    assert pysha.pipewire is None
    assert "kept failing" in caplog.text


# --- issue 204: no shell ------------------------------------------------------------

def test_pipewire_commands_are_run_without_a_shell(monkeypatch, no_wait):
    def no_shell(*args, **kwargs):
        raise AssertionError("a shell was started")

    monkeypatch.setattr(asyncio, "create_subprocess_shell", no_shell)
    spawn = spawner(FakeProcess(json.dumps([node(7, 0), node(7, 2)]).encode()))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    asyncio.run(engine.connectPipewireSourceToPipewireDest(10, 20))
    asyncio.run(engine.getPipewireConfigForPID(7))
    asyncio.run(engine.setVolumeByPipewireID(42, 0.5))
    pysha = PyshaApp.__new__(PyshaApp)
    asyncio.run(pysha.get_pipewire_config())
    assert spawn.calls == [
        "pw-link 10 20",
        "pw-dump -N Node",
        "pw-cli s 42 Props '{mute: false, volume:0.5}'",
        "pw-dump -N",
    ]


def test_the_volume_is_one_argument_as_the_shell_made_it(monkeypatch):
    seen = []

    async def spawn(*args, **kwargs):
        seen.append(args)
        return FakeProcess()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    asyncio.run(engine.setVolumeByPipewireID(42, 0.5))
    assert seen == [("pw-cli", "s", "42", "Props '{mute: false, volume:0.5}'")]
