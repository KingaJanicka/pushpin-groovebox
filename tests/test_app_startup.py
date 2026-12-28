"""app.py's main(): the order things start in, and what a failure does."""
import asyncio
import logging
import os
import subprocess
import sys
import textwrap
from unittest.mock import AsyncMock, MagicMock

import pytest

import app as app_module
from app import MASTER_BUS_TIMEOUT, PyshaApp

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Started(Exception):
    """Raised by the fake run_loop: startup got all the way."""


@pytest.fixture
def no_sleep(monkeypatch):
    monkeypatch.setattr(app_module.asyncio, "sleep", AsyncMock())


@pytest.fixture
def pysha(no_sleep, monkeypatch):
    """A PyshaApp with two tracks whose parts note in ``pysha.log`` when they run."""
    a = PyshaApp.__new__(PyshaApp)
    a.log = []

    def step(name, result=None):
        async def run(*args, **kwargs):
            a.log.append(name)
            return result
        return run

    a.instruments = {}
    for name in ("T1", "T2"):
        track = MagicMock()
        track.start = step(f"{name} start")
        track.start_late_engines = step(f"{name} late")
        track.configure_pipewire = step(f"{name} route")
        track.init_devices_sync = MagicMock()
        a.instruments[name] = track
    a.external_instruments, a.queue, a.pipewire = [], [], []
    a.global_timeline = MagicMock()
    a.master_bus = MagicMock()
    a.master_bus.start = step("bus start")
    a.master_bus.find_ports.return_value = True
    a.m2k_reverb = MagicMock()
    a.start_pd_node = step("pd start")
    a.get_pipewire_config = step("pw-dump")
    a.disconnect_links_from_volume_node = step("unlink")
    a.get_volume_client = a.get_volume_node = a.set_main_volumes = MagicMock()

    async def run_loop():
        raise Started

    a.run_loop = run_loop
    monkeypatch.setattr(app_module, "app", a, raising=False)
    monkeypatch.setattr(app_module, "mono2k_clock_port", lambda instruments: None)
    monkeypatch.setattr(app_module.cpu_speed, "hold_full_speed", lambda: a.log.append("full speed"))
    return a


def test_master_bus_starts_after_every_synth_and_before_the_routing(pysha):
    """Regression (v1.0.0-rc7): Surge opens the first JACK client by name. With the
    bus already up that could be the bus, and no track was linked to the hardware."""
    with pytest.raises(Started):
        asyncio.run(app_module.main())
    bus = pysha.log.index("bus start")
    for name in ("T1", "T2"):
        assert pysha.log.index(f"{name} start") < bus
        assert pysha.log.index(f"{name} late") < bus
        assert bus < pysha.log.index(f"{name} route")


def test_the_cpu_goes_to_full_speed_before_any_audio_starts(pysha):
    with pytest.raises(Started):
        asyncio.run(app_module.main())
    assert pysha.log[0] == "full speed"
    assert pysha.log.index("full speed") < pysha.log.index("pd start")


def test_a_track_with_no_sound_card_output_does_not_stop_the_app_starting(pysha, caplog):
    caplog.set_level(logging.WARNING)       # (push2_python sets the root logger to ERROR)
    pysha.instruments["T1"].configure_pipewire = AsyncMock(
        side_effect=LookupError("port 40 isn't linked to a hardware output"))
    with pytest.raises(Started):
        asyncio.run(app_module.main())
    assert "T2 route" in pysha.log
    assert "T1 has no sound card output to play through" in caplog.text
    assert "isn't linked to a hardware output" in caplog.text


def test_a_track_that_cannot_be_routed_does_not_stop_the_app_starting(pysha, caplog):
    pysha.instruments["T1"].configure_pipewire = AsyncMock(side_effect=RuntimeError("no volume node"))
    with pytest.raises(Started):
        asyncio.run(app_module.main())
    assert "T2 route" in pysha.log
    assert "Could not route T1's audio" in caplog.text


def test_waits_for_the_master_bus_to_appear(pysha):
    pysha.master_bus.starting = True
    pysha.master_bus.find_ports.side_effect = [False, False, True]
    asyncio.run(pysha.start_master_bus())
    assert pysha.log == ["bus start"] + ["pw-dump"] * 3


def test_does_not_wait_for_a_master_bus_that_exited(pysha):
    pysha.master_bus.starting = False
    asyncio.run(pysha.start_master_bus())
    assert pysha.log == ["bus start"]


def test_stops_waiting_for_a_master_bus_that_never_appears(pysha):
    pysha.master_bus.starting = True
    pysha.master_bus.find_ports.return_value = False
    asyncio.run(pysha.start_master_bus())
    assert pysha.log.count("pw-dump") == MASTER_BUS_TIMEOUT


def test_a_crash_ends_the_process_despite_running_threads():
    """push2_python's timer thread kept a crashed app alive, so systemd never
    restarted it: lit pads, a blank display and dead buttons."""
    script = textwrap.dedent(f"""
        import sys, threading
        sys.path.insert(0, {REPO!r})
        import shutdown
        threading.Thread(target=threading.Event().wait).start()
        print("why it crashed")
        shutdown.exit_after_crash()
    """)
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=20)
    assert done.returncode == 1
    assert "why it crashed" in done.stdout
