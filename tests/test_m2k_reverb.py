"""MNM Reverb: its knobs (m2k_reverb.py), m2k-jack's side of them (NRPN 2) and the
return's way through the master bus (engine.route_m2k_return).

The render tests run the built binary (engines/m2k/build.sh); skipped without it.
"""
import asyncio
import json
import os
import struct
import subprocess
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

import engine
from cc_client import MidiCCClient
from m2k_reverb import MASTER_GAIN, PARAMS, PARAMS_BY_KEY, M2KReverb

BINARY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "engines", "m2k", "build", "m2k-jack")
needs_binary = pytest.mark.skipif(not os.access(BINARY, os.X_OK), reason="m2k-jack isn't built")


@pytest.fixture
def sent():
    return []


@pytest.fixture
def reverb(tmp_path, sent):
    client = SimpleNamespace(send_nrpn=lambda bank, number, value: sent.append((bank, number, value)))
    return M2KReverb(lambda: client, state_path=str(tmp_path / "m2k-reverb.json"))


# ------------------------------------------------------------------- the knobs

def test_a_click_is_one_step_and_is_sent(reverb, sent):
    reverb.adjust("decay", 1)
    reverb.adjust("decay", -200)
    reverb.adjust("decay", -1)                       # at the end already
    assert sent == [(2, 0, 39), (2, 0, 0)]


def test_freeze_is_a_switch_and_starts_off_every_time(reverb, sent, tmp_path):
    reverb.adjust("freeze", 1)
    reverb.adjust("freeze", 1)
    assert sent == [(2, 11, 127)]
    reverb.adjust("size", 3)
    reverb.save()
    again = M2KReverb(lambda: None, state_path=reverb.state_path)
    assert (again.positions["freeze"], again.positions["size"]) == (0, 52)


@pytest.mark.parametrize("saved", ["not json", "[1]", json.dumps({"decay": "x", "size": 900, "width": None})])
def test_an_unreadable_setting_is_the_default(tmp_path, saved):
    path = tmp_path / "m2k-reverb.json"
    path.write_text(saved)
    positions = M2KReverb(lambda: None, state_path=str(path)).positions
    assert positions["decay"] == 38 and positions["width"] == 64 and positions["size"] in (49, 127)


def test_send_all_sends_every_knob_and_the_master(reverb, sent):
    reverb.set_master_gain(0.5)
    sent.clear()
    reverb.send_all()
    assert sent == [(2, p.number, p.default) for p in PARAMS] + [(2, MASTER_GAIN, 63.5)]


def test_without_a_mono2k_nothing_is_sent(tmp_path):
    reverb = M2KReverb(lambda: None, state_path=str(tmp_path / "x.json"))
    assert reverb.available is False
    reverb.adjust("decay", 1)
    reverb.send_all()
    assert reverb.positions["decay"] == 39


@pytest.mark.parametrize("key,position,text", [
    ("decay", 0, "Off"), ("decay", 38, "1.1 s"), ("decay", 127, "24 s"), ("damping", 127, "100%"),
    ("predelay", 127, "250 ms"), ("low_cut", 0, "Off"), ("low_cut", 127, "1000 Hz"), ("return", 100, "0.0 dB"),
    ("return", 0, "-inf dB"), ("return", 127, "+4.2 dB"), ("width", 0, "Mono"), ("width", 64, "100%"),
    ("freeze", 0, "Off"), ("freeze", 127, "On")])
def test_words_on_the_push(key, position, text):
    assert PARAMS_BY_KEY[key].text(position / 127) == text


def test_goes_out_as_nrpn_bank_2():
    midi = MagicMock()
    MidiCCClient(midi, MagicMock(), nrpn=True).send_nrpn(2, 7, 100)
    assert [c.args[:2] for c in midi.control.call_args_list][:3] == [(99, 2), (98, 7), (6, 100)]


# ------------------------------------------------------------------ the return

def port(id, alias):
    return {"id": id, "type": "PipeWire:Interface:Port", "info": {"props": {"port.alias": alias}}}


def link(id, out, into):
    return {"id": id, "type": "PipeWire:Interface:Link", "info": {"output-port-id": out, "input-port-id": into}}


@pytest.fixture
def pipewire(monkeypatch):
    connect, disconnect = AsyncMock(), AsyncMock()
    monkeypatch.setattr(engine, "connectPipewireSourceToPipewireDest", connect)
    monkeypatch.setattr(engine, "disconnectPipewireLink", disconnect)
    bus = MagicMock(available=True, inputs={"FL": 501, "FR": 502}, linked_sinks={(1, 2)}, route=AsyncMock())
    app = SimpleNamespace(master_bus=bus, pipewire=[
        port(10, "M2K:fx_L"), port(11, "M2K:fx_R"), port(12, "M2K:track1_L"),
        link(90, 10, 1), link(91, 11, 2), link(92, 12, 1)])
    return SimpleNamespace(app=app, bus=bus, connect=connect, disconnect=disconnect)


def test_the_return_moves_into_the_master_bus(pipewire):
    asyncio.run(engine.route_m2k_return(pipewire.app))
    assert [c.args for c in pipewire.connect.call_args_list] == [(10, 501), (11, 502)]
    assert [c.args for c in pipewire.disconnect.call_args_list] == [(90,), (91,)]      # not the track's
    pipewire.bus.route.assert_not_called()      # the bus is on the hardware already: not on this output too


def test_the_return_takes_the_bus_along_if_no_track_did(pipewire):
    pipewire.bus.linked_sinks = set()
    asyncio.run(engine.route_m2k_return(pipewire.app))
    pipewire.bus.route.assert_awaited_once_with((10, 11), (1, 2))


@pytest.mark.parametrize("change", ["no bus", "no m2k", "error"])
def test_the_return_stays_where_it_is_otherwise(pipewire, change):
    if change == "no bus":
        pipewire.bus.available = False
    elif change == "no m2k":
        pipewire.app.pipewire = [port(12, "Surge XT:out_1")]
    else:
        pipewire.connect.side_effect = OSError("no pw-link")
    asyncio.run(engine.route_m2k_return(pipewire.app))            # doesn't raise: the app still starts
    pipewire.disconnect.assert_not_called()


# -------------------------------------------------------------------- the sound

def nrpn(number, value, at=0.0):
    return [f"{at} 176 99 2", f"{at} 176 98 {number}", f"{at} 176 6 {value}"]


def fx(tmp_path, setup=(), seconds=3.0, note=(0.1, 0.4), later=()):
    """The return's samples (left, right) for one saw note, everything sent to the reverb."""
    events = ["0 176 14 5", "0 176 19 100", *setup, f"{note[0]} 144 60 100", f"{note[1]} 128 60 0", *later]
    script = tmp_path / "s.txt"
    script.write_text("\n".join(events))
    subprocess.run([BINARY, "--render", str(tmp_path / "x.wav"), "--seconds", str(seconds), "--script", str(script),
                    "--stems", str(tmp_path / "x")], check=True)
    data = (tmp_path / "x_fx.wav").read_bytes()[44:]
    samples = struct.unpack(f"<{len(data) // 2}h", data)
    return samples[::2], samples[1::2]


def rms(x, start, end, rate=48000):
    part = x[int(start * rate):int(end * rate)]
    return (sum(s * s for s in part) / len(part)) ** 0.5


@needs_binary
def test_the_defaults_change_nothing(tmp_path):
    defaults = [line for p in PARAMS for line in nrpn(p.number, p.default)] + nrpn(MASTER_GAIN, 127)
    plain = fx(tmp_path)
    assert fx(tmp_path, defaults) == plain
    assert rms(plain[0], 0.2, 1) > 50


@needs_binary
def test_each_knob_is_heard(tmp_path):
    plain = fx(tmp_path, seconds=1.5)
    for p in PARAMS:
        if p.key != "freeze":
            assert fx(tmp_path, nrpn(p.number, 20 if p.default == 127 else 120), seconds=1.5) != plain, p.key


@needs_binary
def test_decay_predelay_width_return_and_master(tmp_path):
    left, right = fx(tmp_path)
    assert rms(fx(tmp_path, nrpn(0, 90))[0], 2, 3) > 4 * rms(left, 2, 3)
    late = fx(tmp_path, nrpn(3, 127))[0]
    assert max(map(abs, late[:int(0.34 * 48000)])) < 3 < max(map(abs, left[:int(0.34 * 48000)]))
    mono = fx(tmp_path, nrpn(8, 0))
    assert max(abs(a - b) for a, b in zip(*mono)) <= 1 < max(abs(a - b) for a, b in zip(left, right))
    assert not any(fx(tmp_path, nrpn(7, 0))[0][4800:])
    assert not any(fx(tmp_path, nrpn(MASTER_GAIN, 0))[0][4800:])


@needs_binary
def test_freeze_holds_the_tail_and_lets_go(tmp_path):
    held = fx(tmp_path, seconds=14, later=nrpn(11, 127, 0.5) + nrpn(11, 0, 11))[0]
    assert rms(held, 9, 10) > 0.9 * rms(held, 1, 2) > 50
    assert rms(held, 13.5, 14) < 0.1 * rms(held, 9, 10)


@needs_binary
@pytest.mark.parametrize("decay", [38, 92, 127])
def test_shimmer_dies_away_to_silence(tmp_path, decay):
    """Its octave is fed back into the reverb: too much of it grows without end,
    and its filter's rounding used to leave a hum that never stopped."""
    tail = fx(tmp_path, nrpn(0, decay) + nrpn(1, 0) + nrpn(6, 127), seconds=45)[0]
    assert rms(tail, 5, 6) < rms(tail, 0.5, 1.5)
    assert rms(tail, 43, 45) < 3
