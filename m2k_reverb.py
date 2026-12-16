"""MNM Reverb: the one reverb every Monomachine (mono2k) track sends to.

m2k-jack plays it (engines/m2k/README.md, NRPN 2); this keeps its knobs and sends
them. The mixer's MNM Reverb slot shows them, as a device like a synth's
(``DEVICE``). They can go out on any track's mono2k MIDI port: there's one
reverb, so the first track's is used.

Each knob is 0..127, as mono2k's own are. As they start, the reverb sounds as it
did before it had any.
"""
from __future__ import annotations

import json
import logging
import math
import os
from dataclasses import dataclass
from typing import Any, Callable

from master_bus import state_dir

logger = logging.getLogger("m2k_reverb")

TOP = 127


def _percent(p: float) -> str:
    return f"{round(p * 100 / TOP)}%"


def _decay(p: float) -> str:
    """mono2k's DCAY: the time to fall 60 dB, 0.3 to 24 s."""
    if p <= 0:
        return "Off"
    seconds = 0.3 * 1.0354 ** (p - 1)
    return f"{seconds:.1f} s" if seconds < 10 else f"{seconds:.0f} s"


def _low_cut(p: float) -> str:
    return "Off" if p <= 0 else f"{round(20 * 50 ** (p / TOP))} Hz"


def _return(p: float) -> str:
    if p <= 0:
        return "-inf dB"
    db = 40 * math.log10(p / 100)
    return "0.0 dB" if abs(db) < 0.05 else f"{db:+.1f} dB"


def _width(p: float) -> str:
    return "Mono" if p <= 0 else f"{round(p * 100 / 64)}%"


@dataclass(frozen=True)
class ReverbParam:
    key: str                            # its name in m2k-reverb.json
    label: str                          # shown on the Push
    number: int                         # m2k-jack's NRPN 2:<number>
    default: int
    words: Callable[[float], str] = _percent
    switch: bool = False                # off (0) or on (127)
    saved: bool = True

    def knob(self) -> dict[str, Any]:
        """Its knob, as a device definition's control."""
        return {"$type": "control-range", "label": self.label, "address": f"/{self.key}", "min": 0, "max": TOP,
                "step": TOP if self.switch else 1,
                "value_table": [self.words(p) for p in ((0, TOP) if self.switch else range(TOP + 1))]}


PARAMS = (
    ReverbParam("decay", "Decay", 0, 38, _decay),
    ReverbParam("damping", "Damping", 1, 92),
    ReverbParam("size", "Size", 2, 49),
    ReverbParam("predelay", "Pre-delay", 3, 0, lambda p: f"{round(p * 250 / TOP)} ms"),
    ReverbParam("low_cut", "Low Cut", 4, 0, _low_cut),
    ReverbParam("modulation", "Modulation", 5, 41),
    ReverbParam("shimmer", "Shimmer", 6, 0),
    ReverbParam("return", "Return", 7, 100, _return),
    # (the second page)
    ReverbParam("width", "Width", 8, 64, _width),
    ReverbParam("duck", "Duck", 9, 0),
    ReverbParam("crunch", "Crunch", 10, 0),
    # A tail held from the last time would start out of nowhere: never saved
    ReverbParam("freeze", "Freeze", 11, 0, lambda p: "On" if p else "Off", switch=True, saved=False),
)
PARAMS_BY_KEY = {p.key: p for p in PARAMS}
DEVICE = {"name": "MNM Reverb", "controls": [p.knob() for p in PARAMS]}
# Not a knob: the master volume, which the reverb doesn't pass on its way out
MASTER_GAIN = 12


class M2KReverb:
    def __init__(self, client: Callable[[], Any], state_path: str | None = None) -> None:
        """``client()`` is the MidiCCClient of a track that has a mono2k voice, or None."""
        self._client = client
        self.state_path = state_path or os.path.join(state_dir(), "m2k-reverb.json")
        self.master_gain = 1.0
        saved = self._load()
        self.values: dict[str, int] = {}
        for p in PARAMS:
            value = saved.get(p.key) if p.saved else None
            self.values[p.key] = min(max(value, 0), TOP) if type(value) is int else p.default

    def _load(self) -> dict[str, Any]:
        try:
            with open(self.state_path) as f:
                saved = json.load(f)
        except (OSError, ValueError):
            return {}
        return saved if isinstance(saved, dict) else {}

    def save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
            with open(self.state_path, "w") as f:
                json.dump({p.key: self.values[p.key] for p in PARAMS if p.saved}, f, indent=1)
        except OSError as e:
            logger.warning("MNM Reverb: could not save %s (%s)", self.state_path, e)

    @property
    def available(self) -> bool:
        """Whether there's a mono2k to play it."""
        return self._client() is not None

    def set_value(self, key: str, position: float) -> None:
        """Set a knob (0..127), and send it."""
        position = min(max(round(position), 0), TOP)
        if position != self.values[key]:
            self.values[key] = position
            self._send(PARAMS_BY_KEY[key].number, position)

    def set_master_gain(self, gain: float) -> None:
        if gain != self.master_gain:
            self.master_gain = gain
            self._send(MASTER_GAIN, gain * TOP)

    def send_all(self) -> None:
        """Everything, to an m2k-jack that just started."""
        for p in PARAMS:
            self._send(p.number, self.values[p.key])
        self._send(MASTER_GAIN, self.master_gain * TOP)

    def _send(self, number: int, value: float) -> None:
        client = self._client()
        if client is not None:
            client.send_nrpn(NRPN_REVERB, number, value)


# m2k-jack's NRPN bank (CC 99) for the reverb; 0 and 1 are a track's own
NRPN_REVERB = 2
