"""The master bus: every track's post-fader output, summed, then run through
a compressor, a saturation and an EQ before the hardware output:

    Pressure5 (compressor) -> one of five saturations -> EQ -> ClipOnly2

* Pressure5 is Airwindows' vari-mu style bus compressor. It has no threshold:
  Pressure sets how hard it works (and makes up the gain), Speed how fast,
  Mewiness and PawClaw the character of its movement. It ends in its own
  clipper (Airwindows ClipOnly2), which rounds off anything that would go
  over 0 dBFS.
* The saturation (DRIVE_TYPES) is one of five Airwindows plugins. They all run,
  side by side, and a mixer after them lets the chosen one through, next to
  the dry signal: a filter-chain's plugins can't be swapped while it plays.
  Inflamer (a take on the Oxford Inflator) has a drive of its own; the others
  are driven by the level they're fed, and what that adds in loudness is taken
  off again (``loudness``).
* EQ is Airwindows' own: three bands, and where the outer two start. It's
  bypassed with every band at 0; a band turned up is saturated a little too.
* ClipOnly2 again after it, so a boost is rounded off as well.

The plugins are MIT-licensed. On the Pi they're the LV2 port
(github.com/hannesbraun/airwindows-lv2) hosted by PipeWire's own filter-chain
module, in a process of its own (``pipewire -c <generated conf>``). Its input is
a node called ``pushpin_master`` and its output ``pushpin_master_out``; pushpin
makes both ends' links itself, as it does for every other node. The browser
demo runs a JavaScript port of the same chain (web/pyodide-spike/master-worklet.js)
and gives the bus a ``send`` of its own.

If the chain doesn't come up (the plugins or PipeWire's LV2 support missing),
its nodes never appear: ``available`` stays False and each track goes straight
to the hardware as before.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import threading
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from engine import child_log_dir, connectPipewireSourceToPipewireDest, spawn_logged
from utilities.atomic_json import write_json_atomic

logger = logging.getLogger("master_bus")

AIRWINDOWS_URI = "https://hannesbraun.net/ns/lv2/airwindows/{}"


@dataclass(frozen=True)
class Plugin:
    name: str                       # its node name in the filter graph
    uri: str
    inputs: tuple[str, str] = ("inL", "inR")      # its (L, R) audio port symbols
    outputs: tuple[str, str] = ("outL", "outR")


COMP = Plugin("comp", AIRWINDOWS_URI.format("pressure5"))
EQ = Plugin("eq", AIRWINDOWS_URI.format("eq"))
CLIP = Plugin("clip", AIRWINDOWS_URI.format("cliponly2"))


@dataclass(frozen=True)
class DriveType:
    label: str                      # shown on the Push
    plugin: Plugin
    # The level into it at Drive 0 and 1, in dB (None: it has a drive of its own)
    feed_db: tuple[float, float] | None = None
    # How much louder it makes a mix, in dB, at Drive 0, 25, 50, 75 and 100 %:
    # at Curve 0, 50 and 100 % (one row: it has no curve). Measured on a kick, a
    # bass, a chord and hats at -14 and -20 dBFS RMS.
    louder_db: tuple[tuple[float, ...], ...] = ((0.0,) * 5,)


# Gentlest first. The order is what master-bus.json's drive_type counts
DRIVE_TYPES = (
    DriveType("Inflate", Plugin("sat", AIRWINDOWS_URI.format("inflamer"))),
    DriveType("Tape", Plugin("tape", AIRWINDOWS_URI.format("tapehack")), (0.0, 36.0),
              ((0.0, 7.5, 13.4, 16.0, 16.9),)),
    DriveType("Desk", Plugin("desk", AIRWINDOWS_URI.format("mackity")), (0.0, 36.0),
              ((0.0, 8.0, 13.0, 14.8, 15.3),)),
    DriveType("Crunch", Plugin("crunch", AIRWINDOWS_URI.format("drive")), (0.0, 36.0),
              ((0.0, 8.6, 14.3, 16.4, 17.0), (6.5, 13.3, 17.0, 18.2, 18.7), (17.3, 18.4, 18.7, 18.8, 18.8))),
    DriveType("Fold", Plugin("fold", AIRWINDOWS_URI.format("fracture")), (-18.0, 6.0),
              ((-4.6, 1.3, 6.8, 11.2, 13.7), (-0.2, 5.5, 10.3, 13.3, 14.3), (2.5, 7.9, 12.0, 13.9, 14.4))),
)
PLUGINS = (COMP, *(t.plugin for t in DRIVE_TYPES), EQ, CLIP)
# PipeWire's builtins are mono: one a channel, named with its letter after
SIDES = ("L", "R")
CAPTURE_NODE = "pushpin_master"        # the chain's input side
PLAYBACK_NODE = "pushpin_master_out"   # and its output side
CHANNELS = ("FL", "FR")

# One encoder click
STEP = 0.01             # a 0..1 knob
EQ_DB = 12.0            # an EQ band's most, up and down
EQ_STEP = 0.5
# Where the EQ's low band ends and its high band starts: what the plugin's bassFrq
# (Hz) and trebFrq (kHz) are set to, and where a boost is down to half there (Hz,
# measured), which is what the Push shows. The knob runs over the first evenly in pitch.
EQ_FREQS = {
    "low": ((108.0, 40), (200.0, 73), (281.0, 104), (500.0, 194), (900.0, 379), (1600.0, 798)),
    "high": ((1.0, 289), (2.0, 609), (3.4, 1055), (6.0, 1975), (10.0, 3558), (16.0, 5924)),
}
TYPE_STEP = 1 / 3       # (three clicks a type)


@dataclass(frozen=True)
class MasterParam:
    key: str            # name in master-bus.json
    label: str          # shown on the Push
    default: float
    # "%", "gain" (Pressure5's Output: (2 x value)^2, shown in dB), both 0..1,
    # "dB" (-EQ_DB..EQ_DB), "low" or "high" (0..1 over EQ_FREQS), or "type" (an
    # index into DRIVE_TYPES)
    unit: str = "%"

    @property
    def range(self) -> tuple[float, float]:
        return {"dB": (-EQ_DB, EQ_DB), "type": (0.0, len(DRIVE_TYPES) - 1.0)}.get(self.unit, (0.0, 1.0))

    def knob(self) -> dict[str, Any]:
        """Its knob, as a device definition's control."""
        address = f"/{self.key}"
        if self.unit == "type":
            return {"$type": "control-menu", "menu_label": self.label, "step": TYPE_STEP, "items": [
                {"$type": "menu-item", "label": t.label, "onselect": {"$type": "message", "address": address, "value": i}}
                for i, t in enumerate(DRIVE_TYPES)]}
        low, high = self.range
        step = EQ_STEP if self.unit == "dB" else STEP
        return {"$type": "control-range", "label": self.label, "address": address, "min": low, "max": high,
                "bipolar": self.unit == "dB",
                "step": step, "value_table": [self.text(low + i * step) for i in range(round((high - low) / step) + 1)]}

    def clamp(self, value: float) -> float:
        low, high = self.range
        value = min(max(float(value), low), high)
        return float(round(value)) if self.unit == "type" else value

    def frequency(self, value: float) -> tuple[float, float]:
        """(what the plugin is set to, the Hz shown) with an EQ_FREQS knob at ``value``."""
        points = EQ_FREQS[self.unit]
        setting = points[0][0] * (points[-1][0] / points[0][0]) ** value
        for (x0, y0), (x1, y1) in zip(points, points[1:]):
            if setting <= x1:
                break
        return setting, y0 * (y1 / y0) ** (math.log(setting / x0) / math.log(x1 / x0))

    def text(self, value: float) -> str:
        if self.unit == "type":
            return DRIVE_TYPES[int(value)].label
        if self.unit in EQ_FREQS:
            hz = self.frequency(value)[1]
            return f"{hz / 1000:.1f} kHz" if hz >= 1000 else f"{hz:.0f} Hz"
        if self.unit == "dB":
            return "0.0 dB" if abs(value) < 0.05 else f"{value:+.1f} dB"
        if self.unit == "gain":
            if value <= 0.0:
                return "-inf dB"
            return f"{40.0 * math.log10(2.0 * value):+.1f} dB" if abs(value - 0.5) > 1e-3 else "0.0 dB"
        return f"{round(value * 100)}%"


# The "Master Comp" page: Pressure5 (its LV2 defaults, but some pressure)
COMP_PARAMS = (
    MasterParam("pressure", "Pressure", 0.25),
    MasterParam("speed", "Speed", 0.25),
    MasterParam("mewiness", "Mewiness", 1.0),
    MasterParam("pawclaw", "PawClaw", 0.5),
    MasterParam("comp_output", "Output", 0.5, "gain"),
    MasterParam("comp_mix", "Mix", 1.0),
)
# The "Master Drive" page: the saturation
DRIVE_PARAMS = (
    MasterParam("drive_type", "Type", 0.0, "type"),
    MasterParam("drive", "Drive", 0.5),
    MasterParam("curve", "Curve", 0.5),
    MasterParam("drive_mix", "Mix", 0.5),
    MasterParam("drive_output", "Output", 0.5, "gain"),
)
# The "Master EQ" page
EQ_PARAMS = (
    MasterParam("eq_low", "Low", 0.0, "dB"),
    MasterParam("eq_mid", "Mid", 0.0, "dB"),
    MasterParam("eq_high", "High", 0.0, "dB"),
    MasterParam("eq_low_freq", "Low Freq", 0.35, "low"),        # (the plugin's defaults, nearly)
    MasterParam("eq_high_freq", "High Freq", 0.44, "high"),
)
PARAMS = COMP_PARAMS + DRIVE_PARAMS + EQ_PARAMS
# The mixer's Master Comp, Master Drive and Master EQ, as a synth's devices are defined
COMP_DEVICE = {"name": "Master Comp", "controls": [p.knob() for p in COMP_PARAMS]}
DRIVE_DEVICE = {"name": "Master Drive", "controls": [p.knob() for p in DRIVE_PARAMS]}
EQ_DEVICE = {"name": "Master EQ", "controls": [p.knob() for p in EQ_PARAMS]}
PARAMS_BY_KEY = {p.key: p for p in PARAMS}


def state_dir() -> str:
    """Where the bus keeps its generated config and its knobs' settings: next
    to the child-process logs (~/.local/state/pushpin-groovebox)."""
    return os.path.dirname(child_log_dir())


def db_to_gain(db: float) -> float:
    return 10.0 ** (db / 20.0)


def _between(points: Any, at: float) -> float:
    """``points``, evenly spaced over 0..1, read ``at`` (a straight line between two)."""
    place = at * (len(points) - 1)
    i = min(int(place), max(len(points) - 2, 0))
    return points[i] if len(points) == 1 else points[i] + (points[i + 1] - points[i]) * (place - i)


def loudness(drive_type: DriveType, drive: float, curve: float) -> float:
    """How much louder the saturation makes a mix, in dB."""
    return _between([_between(row, drive) for row in drive_type.louder_db], curve)


def chain_controls(values: dict[str, float]) -> dict[str, float]:
    """What every filter-chain control ("<node>:<port symbol>") is set to for the
    knobs' ``values``."""
    drive, curve, wet = values["drive"], values["curve"], values["drive_mix"]
    chosen = int(values["drive_type"])
    drive_type = DRIVE_TYPES[chosen]
    output = (2.0 * values["drive_output"]) ** 2
    feed = 1.0
    if drive_type.feed_db is not None:
        low, high = drive_type.feed_db
        feed = db_to_gain(low + (high - low) * drive)
    controls = {
        "comp:pressure": values["pressure"],
        "comp:speed": values["speed"],
        "comp:mewiness": values["mewiness"],
        "comp:pawclaw": values["pawclaw"],
        "comp:output": values["comp_output"],
        "comp:drywet": values["comp_mix"],
        # The plugins' own dry/wet is all wet: the mixer after them does that
        "sat:drive": drive,
        "sat:curve": curve,
        "sat:effect": 1.0,
        "tape:input": 0.1,                              # (x 10: as it comes)
        "desk:intrim": 0.1,                             # (the same, squared)
        "crunch:drive": 100.0 * curve,                  # from a plain hard clip to several shapers in a row
        "fold:fracture": 1.5 + 2.0 * curve,             # how many times it can fold
        "eq:bass": values["eq_low"],
        "eq:mid": values["eq_mid"],
        "eq:treble": values["eq_high"],
        "eq:bassFrq": PARAMS_BY_KEY["eq_low_freq"].frequency(values["eq_low_freq"])[0],
        "eq:trebFrq": PARAMS_BY_KEY["eq_high_freq"].frequency(values["eq_high_freq"])[0],
    }
    for side in SIDES:
        controls[f"pre{side}:Mult"] = feed
        controls[f"drive{side}:Gain 1"] = (1.0 - wet) * output
        for i in range(len(DRIVE_TYPES)):
            gain = wet * output * db_to_gain(-loudness(drive_type, drive, curve)) if i == chosen else 0.0
            controls[f"drive{side}:Gain {i + 2}"] = gain
    return {name: round(float(value), 5) for name, value in controls.items()}


def chain_links() -> list[tuple[str, str]]:
    """(output, input) of every connection inside the chain."""
    links = []
    for side in SIDES:
        links.append((f"comp:out{side}", f"pre{side}:In"))
        links.append((f"comp:out{side}", f"drive{side}:In 1"))
        for i, drive_type in enumerate(DRIVE_TYPES):
            name = drive_type.plugin.name
            fed = f"comp:out{side}" if drive_type.feed_db is None else f"pre{side}:Out"
            links += [(fed, f"{name}:in{side}"), (f"{name}:out{side}", f"drive{side}:In {i + 2}")]
        links += [(f"drive{side}:Out", f"eq:in{side}"), (f"eq:out{side}", f"clip:in{side}")]
    return links


def filter_chain_conf(values: dict[str, float]) -> str:
    """A PipeWire config that runs the chain with ``values`` (by key) as its
    starting settings."""
    controls: dict[str, list[str]] = {}
    for control, value in chain_controls(values).items():
        node, symbol = control.split(":")
        controls.setdefault(node, []).append(f'"{symbol}" = {value!r}')
    kinds = [(p.name, f'type = lv2 name = {p.name} plugin = "{p.uri}"') for p in PLUGINS]
    for side in SIDES:
        kinds += [(f"{name}{side}", f"type = builtin name = {name}{side} label = {label}")
                  for name, label in (("pre", "linear"), ("drive", "mixer"))]
    nodes = []
    for name, kind in kinds:
        control = " ".join(controls.get(name, []))
        nodes.append(f"{{ {kind}" + (f" control = {{ {control} }}" if control else "") + " }")
    links = [f'{{ output = "{out}" input = "{inp}" }}' for out, inp in chain_links()]
    inputs = " ".join(f'"{COMP.name}:{port}"' for port in COMP.inputs)
    outputs = " ".join(f'"{CLIP.name}:{port}"' for port in CLIP.outputs)
    positions = " ".join(CHANNELS)
    nl = "\n" + " " * 20
    return f"""# Generated by pushpin (master_bus.py) on every start: edit that, not this.
context.properties = {{ log.level = 0 }}
context.spa-libs = {{
    audio.convert.* = audioconvert/libspa-audioconvert
    support.*       = support/libspa-support
}}
context.modules = [
    {{ name = libpipewire-module-rt flags = [ ifexists nofail ] }}
    {{ name = libpipewire-module-protocol-native }}
    {{ name = libpipewire-module-client-node }}
    {{ name = libpipewire-module-adapter }}
    {{ name = libpipewire-module-filter-chain
        args = {{
            node.description = "Pushpin Master"
            media.name       = "Pushpin Master"
            filter.graph = {{
                nodes = [{nl}{nl.join(nodes)}
                ]
                links = [{nl}{nl.join(links)}
                ]
                inputs  = [ {inputs} ]
                outputs = [ {outputs} ]
            }}
            audio.channels = {len(CHANNELS)}
            audio.position = [ {positions} ]
            # pushpin links both sides itself
            capture.props  = {{ node.name = "{CAPTURE_NODE}" node.autoconnect = false }}
            playback.props = {{ node.name = "{PLAYBACK_NODE}" node.autoconnect = false }}
        }}
    }}
]
"""


def set_param_args(node_id: Any, controls: dict[str, float]) -> list[str]:
    """``pw-cli`` command setting filter-chain ``controls`` on node ``node_id``."""
    params = " ".join(f'"{name}" {float(value)!r}' for name, value in controls.items())
    return ["pw-cli", "set-param", str(node_id), "Props", f"{{ params = [ {params} ] }}"]


async def run_quietly(*args: str) -> None:
    """Run a command, logging its stderr if it fails."""
    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE
    )
    _, stderr = await proc.communicate()
    if proc.returncode:
        logger.warning("%s failed: %s", args[0], stderr.decode(errors="replace").strip())


class MasterBus:
    def __init__(
        self,
        saved: dict[str, float] | None = None,
        state_path: str | None = None,
        spawn: Callable[..., Awaitable[Any]] = spawn_logged,
        run: Callable[..., Awaitable[None]] = run_quietly,
        link: Callable[[Any, Any], Awaitable[None]] = connectPipewireSourceToPipewireDest,
    ) -> None:
        self.state_path = state_path or os.path.join(state_dir(), "master-bus.json")
        if saved is None:
            saved = self.load()
        saved = saved if isinstance(saved, dict) else {}
        self.values: dict[str, float] = {}
        for p in PARAMS:
            try:
                self.values[p.key] = p.clamp(saved.get(p.key, p.default))
            except (TypeError, ValueError):
                self.values[p.key] = p.default
        self._spawn, self._run, self._link = spawn, run, link
        self.process: Any = None
        self.node_id: Any = None                 # the input node: takes the controls
        self.inputs: dict[str, Any] = {}         # channel -> port id
        self.outputs: dict[str, Any] = {}
        self.linked_sinks: set[tuple[Any, ...]] = set()
        # Encoders turn on push2_python's MIDI thread; the sends run on the loop
        self._lock = threading.Lock()
        self._pending: dict[str, float] = {}
        self._flush_queued = False

    # ------------------------------------------------------------ starting

    def conf_path(self) -> str:
        return os.path.join(os.path.dirname(self.state_path), "master-bus.conf")

    def load(self) -> dict[str, Any]:
        """The knobs' settings as last saved ({} if none or unreadable)."""
        try:
            with open(self.state_path) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def save(self) -> None:
        """Keep the knobs' settings for the next start."""
        try:
            write_json_atomic(self.state_path, self.values, indent=1)
        except (OSError, TypeError, ValueError) as e:
            logger.warning("Master bus: could not save %s (%s)", self.state_path, e)

    async def start(self) -> None:
        path = self.conf_path()
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(filter_chain_conf(self.values))
        except OSError as e:
            logger.warning("Master bus off: could not write %s (%s)", path, e)
            return
        self.process = await self._spawn("master-bus", "pipewire", "-c", path)

    def stop(self) -> None:
        if self.process is not None and self.process.returncode is None:
            try:
                self.process.terminate()
            except ProcessLookupError:
                pass

    @property
    def starting(self) -> bool:
        """Its process is there, so its nodes may still appear."""
        return self.process is not None and self.process.returncode is None

    def find_ports(self, pipewire: list[dict[str, Any]] | None, quiet: bool = False) -> bool:
        """Find the chain's nodes and ports in a ``pw-dump``. Returns ``available``
        (and logs a warning if it isn't, unless ``quiet``)."""
        self.node_id, self.inputs, self.outputs = None, {}, {}
        nodes: dict[str, Any] = {}
        for obj in pipewire or []:
            if obj.get("type") == "PipeWire:Interface:Node":
                name = obj.get("info", {}).get("props", {}).get("node.name")
                if name in (CAPTURE_NODE, PLAYBACK_NODE):
                    nodes[name] = obj["id"]
        for obj in pipewire or []:
            if obj.get("type") != "PipeWire:Interface:Port":
                continue
            info = obj.get("info", {})
            props = info.get("props", {})
            channel = props.get("audio.channel")
            if channel not in CHANNELS:
                continue
            node = props.get("node.id")
            if node == nodes.get(CAPTURE_NODE) and info.get("direction") == "input":
                self.inputs[channel] = obj["id"]
            elif node == nodes.get(PLAYBACK_NODE) and info.get("direction") == "output":
                self.outputs[channel] = obj["id"]
        self.node_id = nodes.get(CAPTURE_NODE)
        if not self.available and not quiet:
            logger.warning("Master bus not running (is airwindows-lv2 installed, and PipeWire's "
                           "filter-chain built with LV2?): tracks go straight to the hardware")
        return self.available

    @property
    def available(self) -> bool:
        return (self.node_id is not None and len(self.inputs) == len(CHANNELS)
                and len(self.outputs) == len(CHANNELS))

    async def route(self, sources: tuple[Any, Any], sinks: tuple[Any, Any]) -> None:
        """Send a track's (L, R) output ports into the bus, and the bus to the
        hardware ports (L, R) the track was on (once per pair of ports: the bus
        sums every track that goes there)."""
        for source, channel in zip(sources, CHANNELS):
            await self._link(source, self.inputs[channel])
        if tuple(sinks) not in self.linked_sinks:
            self.linked_sinks.add(tuple(sinks))
            for channel, sink in zip(CHANNELS, sinks):
                await self._link(self.outputs[channel], sink)

    # ------------------------------------------------------------ the knobs

    def set_value(self, key: str, value: float) -> float:
        p = PARAMS_BY_KEY[key]
        value = round(p.clamp(value), 3)
        with self._lock:
            before = chain_controls(self.values)
            self.values[key] = value
            self._pending.update(
                {name: v for name, v in chain_controls(self.values).items() if v != before[name]})
        return value

    def schedule_flush(self, queue: list[Any]) -> None:
        """Put one send of the changed knobs on the app's task ``queue``; changes
        made before it runs (a fast turn) go in that same send."""
        if not self.available:
            return
        with self._lock:
            if self._flush_queued or not self._pending:
                return
            self._flush_queued = True
        queue.append(self.flush())

    async def flush(self) -> None:
        while True:
            with self._lock:
                batch, self._pending = self._pending, {}
                if not batch:
                    self._flush_queued = False
                    return
            try:
                await self.send(batch)
            except Exception as e:  # never leave the flag stuck on
                logger.warning("Master bus: could not set %s (%s)", batch, e)

    async def send(self, controls: dict[str, float]) -> None:
        """Set filter-chain ``controls`` ("<node>:<symbol>" -> value) on the
        running chain (the browser demo's bus sends them to the page instead)."""
        await self._run(*set_param_args(self.node_id, controls))
