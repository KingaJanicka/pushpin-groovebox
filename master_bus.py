"""The master bus: every track's post-fader output, summed, then run through
two Airwindows plugins before the hardware output:

    Pressure5 (compressor) -> Inflamer (saturation)

* Pressure5 is Airwindows' vari-mu style bus compressor. It has no threshold:
  Pressure sets how hard it works (and makes up the gain), Speed how fast,
  Mewiness and PawClaw the character of its movement. It ends in its own
  clipper (Airwindows ClipOnly2), which rounds off anything that would go
  over 0 dBFS.
* Inflamer is a take on the Oxford Inflator's waveshapers: a lift that makes
  the mix sound fuller and louder, in the spirit of an "enhance" circuit.

Both are MIT-licensed. On the Pi they're the LV2 port
(github.com/hannesbraun/airwindows-lv2) hosted by PipeWire's own filter-chain
module, in a process of its own (``pipewire -c <generated conf>``). Its input is
a node called ``pushpin_master`` and its output ``pushpin_master_out``; pushpin
makes both ends' links itself, as it does for every other node. The browser
demo runs a JavaScript port of the same two (web/pyodide-spike/master-worklet.js)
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

logger = logging.getLogger("master_bus")

AIRWINDOWS_URI = "https://hannesbraun.net/ns/lv2/airwindows/{}"


@dataclass(frozen=True)
class Plugin:
    name: str                       # its node name in the filter graph
    uri: str
    inputs: tuple[str, str] = ("inL", "inR")      # its (L, R) audio port symbols
    outputs: tuple[str, str] = ("outL", "outR")


# Input to output
CHAIN = (
    Plugin("comp", AIRWINDOWS_URI.format("pressure5")),
    Plugin("sat", AIRWINDOWS_URI.format("inflamer")),
)
CAPTURE_NODE = "pushpin_master"        # the chain's input side
PLAYBACK_NODE = "pushpin_master_out"   # and its output side
CHANNELS = ("FL", "FR")

# One encoder click: every knob runs 0..1
STEP = 0.01


@dataclass(frozen=True)
class MasterParam:
    key: str            # name in master-bus.json
    label: str          # shown on the Push
    control: str        # filter-chain control: "<node>:<LV2 port symbol>"
    default: float      # all run 0..1
    unit: str = "%"     # "%", or "gain": Pressure5's Output, (2 x value)^2, shown in dB

    def knob(self) -> dict[str, Any]:
        """Its knob, as a device definition's control."""
        return {"$type": "control-range", "label": self.label, "address": f"/{self.key}", "min": 0.0, "max": 1.0,
                "step": STEP, "value_table": [self.text(i * STEP) for i in range(round(1 / STEP) + 1)]}

    def clamp(self, value: float) -> float:
        return min(max(float(value), 0.0), 1.0)

    def text(self, value: float) -> str:
        if self.unit == "gain":
            if value <= 0.0:
                return "-inf dB"
            db = 40.0 * math.log10(2.0 * value)
            return "0.0 dB" if abs(db) < 0.05 else f"{db:+.1f} dB"
        return f"{round(value * 100)}%"


# The "Master Comp" page: Pressure5 (its LV2 defaults, but some pressure)
COMP_PARAMS = (
    MasterParam("pressure", "Pressure", "comp:pressure", 0.25),
    MasterParam("speed", "Speed", "comp:speed", 0.25),
    MasterParam("mewiness", "Mewiness", "comp:mewiness", 1.0),
    MasterParam("pawclaw", "PawClaw", "comp:pawclaw", 0.5),
    MasterParam("comp_output", "Output", "comp:output", 0.5, "gain"),
    MasterParam("comp_mix", "Mix", "comp:drywet", 1.0),
)
# The "Master Drive" page: Inflamer
DRIVE_PARAMS = (
    MasterParam("drive", "Drive", "sat:drive", 0.5),
    MasterParam("curve", "Curve", "sat:curve", 0.5),
    MasterParam("drive_mix", "Mix", "sat:effect", 0.5),
)
PARAMS = COMP_PARAMS + DRIVE_PARAMS
# The mixer's Master Comp and Master Drive, as a synth's devices are defined
COMP_DEVICE = {"name": "Master Comp", "controls": [p.knob() for p in COMP_PARAMS]}
DRIVE_DEVICE = {"name": "Master Drive", "controls": [p.knob() for p in DRIVE_PARAMS]}
PARAMS_BY_KEY = {p.key: p for p in PARAMS}


def state_dir() -> str:
    """Where the bus keeps its generated config and its knobs' settings: next
    to the child-process logs (~/.local/state/pushpin-groovebox)."""
    return os.path.dirname(child_log_dir())


def filter_chain_conf(values: dict[str, float]) -> str:
    """A PipeWire config that runs the chain with ``values`` (by key) as its
    starting settings."""
    controls: dict[str, list[str]] = {}
    for p in PARAMS:
        node, symbol = p.control.split(":")
        controls.setdefault(node, []).append(f'"{symbol}" = {float(values[p.key])!r}')
    nodes = []
    for plugin in CHAIN:
        control = " ".join(controls.get(plugin.name, []))
        nodes.append(
            f'{{ type = lv2 name = {plugin.name} plugin = "{plugin.uri}"'
            + (f" control = {{ {control} }}" if control else "")
            + " }"
        )
    links = [
        f'{{ output = "{a.name}:{out}" input = "{b.name}:{inp}" }}'
        for a, b in zip(CHAIN, CHAIN[1:])
        for out, inp in zip(a.outputs, b.inputs)
    ]
    first, last = CHAIN[0], CHAIN[-1]
    inputs = " ".join(f'"{first.name}:{port}"' for port in first.inputs)
    outputs = " ".join(f'"{last.name}:{port}"' for port in last.outputs)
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
            os.makedirs(os.path.dirname(self.state_path), exist_ok=True)
            with open(self.state_path, "w") as f:
                json.dump(self.values, f, indent=1)
        except OSError as e:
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
            self.values[key] = value
            self._pending[p.control] = value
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
