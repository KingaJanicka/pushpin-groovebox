from __future__ import annotations

from abc import ABC
import asyncio
import traceback
import sys
import json
import logging
import os
import time
from signal import SIGINT
from typing import IO, Any
from pythonosc.udp_client import SimpleUDPClient
from pythonosc.osc_server import AsyncIOOSCUDPServer
from pythonosc.dispatcher import Dispatcher

logger = logging.getLogger("engine.py")
# logging.basicConfig(level=logging.DEBUG)
# logging.getLogger().setLevel(level=logging.DEBUG)

# Child processes (surge-xt-cli, puredata) are chatty. Their output must never
# go to an unread PIPE: once the ~64 KB pipe buffer fills the child blocks on
# write and stalls (audio drops out, OSC stops answering). Instead each child
# writes to its own log file, truncated on every start.
LOG_DIR_ENV = "PUSHPIN_LOG_DIR"
DEFAULT_LOG_DIR = os.path.join("~", ".local", "state", "pushpin-groovebox", "logs")


def child_log_dir() -> str:
    """Directory for child-process logs ($PUSHPIN_LOG_DIR or the XDG state dir)."""
    return os.path.expanduser(os.environ.get(LOG_DIR_ENV) or DEFAULT_LOG_DIR)


def open_child_log(name: str) -> IO[bytes] | int:
    """Open ``<log dir>/<name>.log`` for a child's stdout/stderr.

    Falls back to ``DEVNULL`` if the log can't be created, so a read-only or
    missing home directory never stops the synths from starting. The caller
    should close the returned file once the child has been spawned (the child
    keeps its own copy of the descriptor).
    """
    try:
        log_dir = child_log_dir()
        os.makedirs(log_dir, exist_ok=True)
        return open(os.path.join(log_dir, f"{name}.log"), "wb")
    except OSError as e:
        logger.warning("Could not open log for %s (%s); discarding its output", name, e)
        return asyncio.subprocess.DEVNULL


async def spawn_logged(name: str, *args: str) -> asyncio.subprocess.Process:
    """Start ``args`` with stdout+stderr going to the ``name`` log file.

    stdin stays a pipe: surge-xt-cli reads commands from stdin and would treat
    an immediate EOF as a request to exit.
    """
    log = open_child_log(name)
    try:
        return await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.PIPE,
            stdout=log,
            stderr=asyncio.subprocess.STDOUT,
        )
    finally:
        if not isinstance(log, int):
            log.close()


# How Pure Data's audio runs. "callback" (the default): Pd computes inside
# JACK's process callback, so a Pd node adds no delay of its own. "nocallback":
# Pd runs its own scheduler and swaps audio with JACK through a FIFO
# -audiobuf ms deep; every Pd node on the path adds that much latency (audio-in
# tracks pass through two). Set PUSHPIN_PD_SCHEDULER=nocallback if Pd proves
# unstable in callback mode; PUSHPIN_PD_AUDIOBUF sets its FIFO (ms).
PD_SCHEDULER_ENV = "PUSHPIN_PD_SCHEDULER"
PD_AUDIOBUF_ENV = "PUSHPIN_PD_AUDIOBUF"
DEFAULT_PD_AUDIOBUF_MS = 5


def pd_scheduler_args() -> list[str]:
    """Pd flags for the scheduler chosen by $PUSHPIN_PD_SCHEDULER."""
    mode = os.environ.get(PD_SCHEDULER_ENV, "callback").strip().lower()
    if mode != "nocallback":
        if mode != "callback":
            logger.warning("%s=%r is not callback/nocallback; using callback", PD_SCHEDULER_ENV, mode)
        return ["-callback"]
    audiobuf = os.environ.get(PD_AUDIOBUF_ENV, "").strip()
    if not audiobuf.isdigit() or int(audiobuf) < 1:
        if audiobuf:
            logger.warning("%s=%r is not a whole number of ms; using %d", PD_AUDIOBUF_ENV, audiobuf, DEFAULT_PD_AUDIOBUF_MS)
        audiobuf = str(DEFAULT_PD_AUDIOBUF_MS)
    return ["-nocallback", "-audiobuf", audiobuf]


def puredata_args(buffer_size: int, patch: str) -> list[str]:
    """Command line for a headless 16-channel Pd JACK node running ``patch``."""
    return [
        "pw-jack",
        "-p",
        f"{buffer_size}",
        "puredata",
        "-jack",
        # pushpin makes every link itself (Pd would take the first JACK
        # client with outputs, e.g. m2k-jack, for its inputs)
        "-nojackconnect",
        "-nogui",
        "-rt",
        "-channels",
        "16",
        *pd_scheduler_args(),
        patch,
    ]


# surge-xt-cli's --midi-input takes an index into *Surge's own* device list, which
# is ordered differently from mido/rtmidi's. On the Pi, rtmidi lists Midi Through
# and the two Push 2 ports first, so its index for "Pushpin N" was 3 too high:
# each synth listened to another track, and one listened to the app's own Push 2
# LED output (rtmidi's "RtMidi output" port) and played every pad colour change
# as a note. So look the port up by name in Surge's list instead.
SURGE_MIDI_DEVICE_PREFIX = "MIDI Device: ["
SURGE_LIST_DEVICES_TIMEOUT = 30

_surge_midi_devices: dict[str, int] | None = None
_surge_midi_devices_lock: asyncio.Lock | None = None


def parse_surge_midi_devices(output: str) -> dict[str, int]:
    """Map MIDI port name -> index from ``surge-xt-cli --list-devices`` output.

    Lines look like ``20:04:25.663 - MIDI Device: [3] : Pushpin 3``.
    """
    devices: dict[str, int] = {}
    for line in output.splitlines():
        start = line.find(SURGE_MIDI_DEVICE_PREFIX)
        if start == -1:
            continue
        index_text, sep, name = line[start + len(SURGE_MIDI_DEVICE_PREFIX):].partition("] : ")
        if sep and index_text.isdigit():
            devices.setdefault(name.strip(), int(index_text))
    return devices


async def list_surge_midi_devices() -> dict[str, int]:
    """Run ``surge-xt-cli --list-devices`` and return its MIDI inputs by name."""
    proc = await asyncio.create_subprocess_exec(
        "pw-jack",
        "surge-xt-cli",
        "--list-devices",
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), SURGE_LIST_DEVICES_TIMEOUT)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        logger.warning("surge-xt-cli --list-devices timed out")
        return {}
    return parse_surge_midi_devices(out.decode(errors="replace"))


async def surge_midi_input_index(port_name: str) -> int | None:
    """Surge's index for the MIDI port called ``port_name``, or None if absent.

    The listing is shared by all synths (they start concurrently) and re-read
    once if the port isn't in it yet.
    """
    global _surge_midi_devices, _surge_midi_devices_lock
    if _surge_midi_devices_lock is None:
        _surge_midi_devices_lock = asyncio.Lock()
    async with _surge_midi_devices_lock:
        if _surge_midi_devices is None or port_name not in _surge_midi_devices:
            _surge_midi_devices = await list_surge_midi_devices()
        return _surge_midi_devices.get(port_name)


class Engine(ABC):
    app: Any
    type: str | None = None
    PID: int | None = None
    PD_PID: int | None = None
    pipewireID: Any = None
    pipewire: dict[str, Any] | None = None
    process: asyncio.subprocess.Process | None = None
    pd_process: asyncio.subprocess.Process | None = None
    instrument_nodes: list[Any] | None = None
    connections: list[dict[str, Any]]
    pw_ports: dict[str, list[Any]]
    sample_rate: int = 96000
    buffer_size: int = 16
    midi_in_port: Any = None
    midi_out_port: Any = None
    midi_port: Any = None
    midi_device_idx: Any = None
    osc_in_port: Any = None
    osc_out_port: Any = None
    jack_client: Any = None
    instrument: dict[str, Any] | None = None
    duplex_node: dict[str, Any] | None = None
    duplex_ports: dict[str, dict[str, dict[str, Any]]]
    audio_in_gains: list[float]

    def __init__(
        self,
        app,
        sample_rate=44100,
        buffer_size=128,
        midi_device_idx=None,
        instrument_definition=None,
    ):
        self.app = app
        self.sample_rate = sample_rate
        self.buffer_size = buffer_size
        self.midi_device_idx = midi_device_idx
        self.instrument = instrument_definition

        self.pw_ports = {"input": [], "output": []}
        self.reset_duplex_state()
        if self.midi_device_idx == None:
            raise Exception("Midi not init")

    def reset_duplex_state(self) -> None:
        """Forget the duplex (Audio In) node: its ports, and which source
        feeds each of its 8 stereo columns. A new node has new port ids."""
        self.duplex_node = None
        self.duplex_ports = {
            "inputs": {f"Input {c}": {"L": None, "R": None} for c in range(8)},
            "outputs": {f"Output {c}": {"L": None, "R": None} for c in range(8)},
        }
        # One dict per column ("L"/"R": the source port ids linked into it)
        self.connections = [{"L": None, "R": None} for _ in range(8)]
        # Each column's level (the "In N Gain" knobs); a new node starts at 0
        self.audio_in_gains = [0.0] * 8

    async def start(self):
        # TODO: We should prob init all the isobar timeline and midi in/out right here
        # This should be after midi
        # self.connections.append(await self.createLoopback())
        
        pass

  
        


    async def configure_pipewire(self) -> None:

        instrument_nodes = await self.get_instrument_nodes() or []
        self.instrument_nodes = instrument_nodes
        all_ports = filter(
            lambda x: x["type"] == "PipeWire:Interface:Port", self.app.pipewire
        )
        if self.instrument and self.instrument["instrument_name"] == "Overwitch":
            self.pw_ports["output"].clear()
            self.pw_ports["input"].clear()
        for port in all_ports:
            # with nodes we can associate nodes with clients/instruments via PID
            # And ports with nodes via ID/node.id
            # With those IDs in place we can start calling pw-link
            for instrument_node in instrument_nodes:
                if port.get("info", {}).get("props", {}).get(
                    "node.id", None
                ) == instrument_node.get("id", None):
                    if port.get("info", {}).get("direction", None):
                        # TODO: this needs to be re-written to be handled a bit better with the PW rewrite
                        # So we don't have sperate cases for surge and OW
                        # Need to make sure monitor outs won't end up in "outputs"
                        
                        if self.instrument and self.instrument["instrument_name"] == "Overwitch":
                            if (
                                port.get("info", [])
                                .get("props", [])
                                .get("port.direction", "None")
                                == "out"
                                and port.get("info", [])
                                .get("props", [])
                                .get("format.dsp", "None")
                                != "8 bit raw midi"
                            ):
                                self.pw_ports["output"].append(port)
                            elif (
                                port.get("info", [])
                                .get("props", [])
                                .get("port.direction", "None")
                                == "in"
                                and port.get("info", [])
                                .get("props", [])
                                .get("format.dsp", "None")
                                != "8 bit raw midi"
                            ):
                                self.pw_ports["input"].append(port)

                        # elif "output" in port.get("info", []).get("props", []).get(
                        #     "port.name", "None"
                        # ):
                        #     self.pw_ports["output"].append(port)

                        # elif "input" in port.get("info", []).get("props", []).get(
                        #     "port.name", "None"
                        # ):
                        #     self.pw_ports["input"].append(port)


    def stop(self) -> None:
        if self.process is not None:
            self.process.kill()

    def setVolume(self, volume: Any) -> None:
        setVolumeByPipewireID(pipewire_id=self.pipewireID, volume=volume)  # type: ignore[unused-coroutine]

    def connectNodes(self, source_node_id: Any, dest_node_id: Any) -> None:
        connectPipewireSourceToPipewireDest(  # type: ignore[unused-coroutine]
            source_id=source_node_id, dest_id=dest_node_id
        )

    def connectEngineToNode(self, dest_node_id: Any) -> None:
        if not self.pipewireID:
            raise Exception("Pipewire not instantiated")

        source_node_id = self.pipewireID  # TODO does this actually take a PWID?
        connectPipewireSourceToPipewireDest(  # type: ignore[unused-coroutine]
            source_id=source_node_id, dest_id=dest_node_id
        )

    def connectNodeToEngine(self, source_node_id: Any) -> None:
        if not self.pipewireID:
            raise Exception("Pipewire not instantiated")

        dest_node_id = self.pipewireID  # TODO does this actually take a PWID?
        connectPipewireSourceToPipewireDest(  # type: ignore[unused-coroutine]
            source_id=source_node_id, dest_id=dest_node_id
        )

    def disconnectEngineToNode(self, dest_node_id: Any) -> None:
        if not self.pipewireID:
            raise Exception("Pipewire not instantiated")

        source_node_id = self.pipewireID  # TODO does this actually take a PWID?
        disconnectPipewireSourceFromPipewireDest(  # type: ignore[unused-coroutine]
            source_id=source_node_id, dest_id=dest_node_id
        )

    def disconnectNodeToEngine(self, source_node_id: Any) -> None:
        if not self.pipewireID:
            raise Exception("Pipewire not instantiated")

        dest_node_id = self.pipewireID  # TODO does this actually take a PWID?
        disconnectPipewireSourceFromPipewireDest(  # type: ignore[unused-coroutine]
            source_id=source_node_id, dest_id=dest_node_id
        )

    async def get_instrument_nodes(self):
        clients = filter(
            lambda x: x["type"] == "PipeWire:Interface:Client", self.app.pipewire.copy()
        )
        nodes = filter(
            lambda x: x["type"] == "PipeWire:Interface:Node", self.app.pipewire.copy()
        )
        client_id = [None]
        try:
            for client in clients:
                if client and client.get("info", {}).get("props", {}).get(
                    "application.process.id", None
                ) == (self.PID):
                    client_id.append(client["id"])
                    # print("client ID", client_id)

            instrument_nodes = []
            for node in nodes:
                for id in client_id:
                    if (
                        node
                        and id != None
                        and node.get("info", {}).get("props", {}).get("client.id", None)
                        == (id)
                    ):
                        instrument_nodes.append(node)
            return instrument_nodes
        except Exception as e:
            print("Exception in get_instrument_nodes in engine.py")
            traceback.print_exc()

    async def get_instrument_duplex_node(self):
        nodes = filter(
            lambda x: x["type"] == "PipeWire:Interface:Node", self.app.pipewire
        )

        # Gets the right node, so we can adjust volumes and get the ID for ports
        for node in nodes:
            if (
                node.get("info", []).get("props", []).get("application.process.id", None)
                == self.PD_PID
            ):
                self.duplex_node = node
                return node

    async def get_instrument_duplex_ports(self):
        print("get duplex ports called")
        ports = filter(
            lambda x: x["type"] == "PipeWire:Interface:Port", self.app.pipewire
        )
        unsorted_duplex_ports = []

        if not self.duplex_node:
            await self.get_instrument_duplex_node()

        for port in ports:
            # print(port["info"]["props"]["node.id"],  self.duplex_node["id"])
            if (
                self.duplex_node
                and port["info"]["props"]["node.id"] == self.duplex_node["id"]
            ):
                unsorted_duplex_ports.append(port)
        # print("unsorted ports")
        for port in unsorted_duplex_ports:
            
            # TODO: Aendra really hates this perfectly reasonable match statement
            # port_name = port["info"]["props"]["port.name"]

            # port_type, port_index = port_name.split('_')

            # if port_type not in ['playback', 'capture']:
            #     continue

            # channel = "R" if int(port_index) % 2 else "L"
            # input_index = int(port_index) - 1 if channel == 'L' else int(port_index) - 2
            # self.duplex_ports["inputs" if port_type == 'playback' else 'outputs'][f"{'Input' if port_type == 'playback' else 'Output'} {input_index}"][channel] = port
           
            
            match port["info"]["props"]["port.name"]:
                case "pure_data:input_1":
                    self.duplex_ports["inputs"]["Input 0"]["L"] = port
                case "pure_data:input_2":
                    self.duplex_ports["inputs"]["Input 0"]["R"] = port
                case "pure_data:input_3":
                    self.duplex_ports["inputs"]["Input 1"]["L"] = port
                case "pure_data:input_4":
                    self.duplex_ports["inputs"]["Input 1"]["R"] = port
                case "pure_data:input_5":
                    self.duplex_ports["inputs"]["Input 2"]["L"] = port
                case "pure_data:input_6":
                    self.duplex_ports["inputs"]["Input 2"]["R"] = port
                case "pure_data:input_7":
                    self.duplex_ports["inputs"]["Input 3"]["L"] = port
                case "pure_data:input_8":
                    self.duplex_ports["inputs"]["Input 3"]["R"] = port
                case "pure_data:input_9":
                    self.duplex_ports["inputs"]["Input 4"]["L"] = port
                case "pure_data:input_10":
                    self.duplex_ports["inputs"]["Input 4"]["R"] = port
                case "pure_data:input_11":
                    self.duplex_ports["inputs"]["Input 5"]["L"] = port
                case "pure_data:input_12":
                    self.duplex_ports["inputs"]["Input 5"]["R"] = port
                case "pure_data:input_13":
                    self.duplex_ports["inputs"]["Input 6"]["L"] = port
                case "pure_data:input_14":
                    self.duplex_ports["inputs"]["Input 6"]["R"] = port
                case "pure_data:input_15":
                    self.duplex_ports["inputs"]["Input 7"]["L"] = port
                case "pure_data:input_16":
                    self.duplex_ports["inputs"]["Input 7"]["R"] = port
                case "pure_data:output_1":
                    self.duplex_ports["outputs"]["Output 0"]["L"] = port
                case "pure_data:output_2":
                    self.duplex_ports["outputs"]["Output 0"]["R"] = port
                case "pure_data:output_3":
                    self.duplex_ports["outputs"]["Output 1"]["L"] = port
                case "pure_data:output_4":
                    self.duplex_ports["outputs"]["Output 1"]["R"] = port
                case "pure_data:output_5":
                    self.duplex_ports["outputs"]["Output 2"]["L"] = port
                case "pure_data:output_6":
                    self.duplex_ports["outputs"]["Output 2"]["R"] = port
                case "pure_data:output_7":
                    self.duplex_ports["outputs"]["Output 3"]["L"] = port
                case "pure_data:output_8":
                    self.duplex_ports["outputs"]["Output 3"]["R"] = port
                case "pure_data:output_9":
                    self.duplex_ports["outputs"]["Output 4"]["L"] = port
                case "pure_data:output_10":
                    self.duplex_ports["outputs"]["Output 4"]["R"] = port
                case "pure_data:output_11":
                    self.duplex_ports["outputs"]["Output 5"]["L"] = port
                case "pure_data:output_12":
                    self.duplex_ports["outputs"]["Output 5"]["R"] = port
                case "pure_data:output_13":
                    self.duplex_ports["outputs"]["Output 6"]["L"] = port
                case "pure_data:output_14":
                    self.duplex_ports["outputs"]["Output 6"]["R"] = port
                case "pure_data:output_15":
                    self.duplex_ports["outputs"]["Output 7"]["L"] = port
                case "pure_data:output_16":
                    self.duplex_ports["outputs"]["Output 7"]["R"] = port
                case _:
                    pass


class SurgeXTEngine(Engine):

    # JACK client name; PipeWire reports its ports as "<client>:output_0" etc.
    jack_client_name: str = "Surge XT"
    # This engine's own JACK ports (an engine may be one track of a shared process)
    output_port_names: tuple[str, str] = ("output_0", "output_1")
    # Device slots whose devices always show (the rest show the device their
    # slot's address selects, e.g. Surge's oscillator and FX types)
    always_shown_slots: tuple[int, ...] = (2, 3, 4)
    input_port_names: tuple[str, ...] = ("input_0", "input_1")
    # How device pages reach the synth: "osc" (UDP to osc_in_port) or "midi-cc"
    control_transport: str = "osc"
    puredata_process_id: int | None = None
    puredata_client_id: Any = None
    # Magic number is defined in the puradata patch
    duplex_node_osc_address: Any = None
    duplex_node_osc_client: SimpleUDPClient | None = None
    duplex_node_osc_server: Any = None
    duplex_node_osc: dict[str, Any] | None = None
    duplex_client: Any = None
    log_in: logging.Logger | None = None
    instrument_index: int | None = None
    def __init__(
        self,
        app,
        sample_rate=48000,
        buffer_size=128,
        midi_device_idx=None,
        instrument_definition=None,
        
    ):
        super().__init__(
            app=app,
            sample_rate=sample_rate,
            buffer_size=buffer_size,
            midi_device_idx=midi_device_idx,
            instrument_definition=instrument_definition,
        )
        assert self.instrument is not None, "SurgeXTEngine requires an instrument definition"
        self.duplex_node_osc_address = self.instrument["duplex_osc_port"]
        self.instrument_index = self.instrument["instrument_index"]
        # Setup stuff for the volume node osc client
        dispatcher = Dispatcher()
        log_in = logger.getChild(f"in-{self.duplex_node_osc_address}")
        self.log_in = log_in
        dispatcher.set_default_handler(lambda *message: log_in.debug(message))
        self.duplex_node_osc_client = SimpleUDPClient("127.0.0.1", int(self.duplex_node_osc_address))
        self.duplex_node_osc = {"client": self.duplex_node_osc_client, "server": self.duplex_node_osc_server, "dispatcher": dispatcher}
        
    async def configure_pipewire(self) -> None:
        await super().configure_pipewire()
        # d/c from default sinks
        # get instrument links
        # print([instrument['info']['props']['media.class'] for instrument in self.instrument_nodes if instrument['info']['props']['media.class']])

        assert self.instrument_nodes, "No instrument nodes found after configure_pipewire"
        surge_node = self.instrument_nodes[0]  # With JACK there is only one node
        # print(surge_node['id'])
        surge_output_ports = []
        for port in self.app.pipewire:
            if port['type'] == 'PipeWire:Interface:Port':
                if port['info']['props']['node.id'] == surge_node['id']:
                    if self.port_is(port, self.output_port_names):
                        surge_output_ports.append(port)
                        self.pw_ports["output"].append(port)
                    if self.port_is(port, self.input_port_names):
                        self.pw_ports["input"].append(port)

        # Only this engine's own outputs' links: a shared process's other tracks route themselves
        own_output_ids = {port['id'] for port in surge_output_ports}
        init_links = [
            link for link in self.app.pipewire
            if link['type'] == 'PipeWire:Interface:Link'
            and link['info']['output-node-id'] == surge_node['id']
            and link['info']['output-port-id'] in own_output_ids
        ]

        # connect source of link to duplex in
        volume_node = self.app.get_volume_node()
        if not volume_node:
            raise Exception('Volume Duplex node not found')
        
        volume_ports = [port for port in self.app.pipewire if port['type'] == 'PipeWire:Interface:Port' and port['info']['props']['node.id'] == volume_node['id']]
        
        assert self.instrument is not None
        midi_channel = self.instrument['instrument_index']
        volume_input_port_index_L = midi_channel * 2
        volume_input_port_index_R = (midi_channel * 2) + 1
        
        # Those lines here decide what's connecting to what
        volume_L_input = [port for port in volume_ports if port['info']['props']['object.path'] == f"pure_data:input_{volume_input_port_index_L}"].pop()
        volume_R_input = [port for port in volume_ports if port['info']['props']['object.path'] == f"pure_data:input_{volume_input_port_index_R}"].pop()

        out_L_name, out_R_name = self.output_port_names
        surge_L = [port for port in surge_output_ports if self.port_is(port, (out_L_name,))].pop()
        surge_R = [port for port in surge_output_ports if self.port_is(port, (out_R_name,))].pop()

        await connectPipewireSourceToPipewireDest(surge_L['id'], volume_L_input['id'])
        await connectPipewireSourceToPipewireDest(surge_R['id'], volume_R_input['id'])


        # connect duplex out to destination of link
        volume_L_output = [port for port in volume_ports if port['info']['props']['object.path'] == f"pure_data:output_{volume_input_port_index_L}"].pop()
        volume_R_output = [port for port in volume_ports if port['info']['props']['object.path'] == f"pure_data:output_{volume_input_port_index_R}"].pop()

        # Where the engine's sound went before: the hardware output it was
        # linked to, never another client's input (Pd and Surge may have
        # linked themselves to its ports)
        interface_L_port = self.sink_port_of(init_links, surge_L['id'])
        interface_R_port = self.sink_port_of(init_links, surge_R['id'])

        # Through the master bus (compressor, saturation) when it's
        # running, else straight there. ("is True": a test's MagicMock app
        # has a truthy mock for every attribute.)
        master_bus = getattr(self.app, "master_bus", None)
        if getattr(master_bus, "available", False) is True:
            await master_bus.route((volume_L_output['id'], volume_R_output['id']),
                                   (interface_L_port, interface_R_port))
        else:
            await connectPipewireSourceToPipewireDest(volume_L_output['id'], interface_L_port)
            await connectPipewireSourceToPipewireDest(volume_R_output['id'], interface_R_port)

        # SurgeXT will panic and crash if left without any input or output when in JACK
        # Which is why we're disconencting last
        for link in init_links:
            await disconnectPipewireLink(link['id'])

    def sink_port_of(self, links, output_port_id):
        """The input port of a hardware output (an Audio/Sink node) that one of
        ``links`` takes ``output_port_id`` to. Raises LookupError if none does."""
        sinks = {
            obj['id'] for obj in self.app.pipewire
            if obj['type'] == 'PipeWire:Interface:Node'
            and obj.get('info', {}).get('props', {}).get('media.class') == 'Audio/Sink'
        }
        for link in links:
            info = link['info']
            if info['output-port-id'] == output_port_id and info['input-node-id'] in sinks:
                return info['input-port-id']
        raise LookupError(f"port {output_port_id} isn't linked to a hardware output")

    def port_is(self, port, names) -> bool:
        """Whether a PipeWire port is one of this engine's JACK ports called ``names``.

        PipeWire names a JACK client's ports by direction and index in
        ``object.path`` ("M2K:output_2") and keeps the JACK name in
        ``port.alias`` ("M2K:track2_L"). Surge's ports are called output_0/1,
        so for Surge the two agree; for m2k-jack only the alias carries the name.
        """
        props = port.get('info', {}).get('props', {})
        wanted = {f"{self.jack_client_name}:{name}" for name in names}
        return props.get('object.path') in wanted or props.get('port.alias') in wanted

    def initial_slots(self) -> list[dict[str, Any] | None]:
        """The instrument's 16 device slots: the OSC address that says which
        device each slot shows (Surge's oscillator and FX types) and its value
        until Surge reports it. None: the slot's devices are always shown."""
        return [
            {"address": "/param/a/osc/1/type", "value": 0.0},
            {"address": "/param/a/osc/2/type", "value": 0.0},
            None,
            None,
            None,
            {"address": "/param/fx/a/1/type", "value": 0.0},
            {"address": "/param/fx/a/2/type", "value": 0.0},
            {"address": "/param/fx/global/1/type", "value": 0.0},
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
        ]

    async def configure_duplex_node(self):
        self.get_duplex_client()
        self.get_duplex_node()
        self.get_duplex_ports()
        await self.disconnect_links_from_duplex_node()
        await self.connect_links_to_duplex_node()
  
    async def start(self) -> None:
        await super().start()
        assert self.instrument is not None
        self.osc_in_port = self.instrument["osc_in_port"]
        self.osc_out_port = self.instrument["osc_out_port"]

        # The instrument's virtual MIDI port is named after its short name.
        midi_port_name = self.instrument.get("instrument_short_name", "")
        midi_index = await surge_midi_input_index(midi_port_name)
        if midi_index is None:
            # No MIDI is better than the wrong track's (or the Push's LED) MIDI.
            logger.warning(
                "MIDI port %r not found by surge-xt-cli; starting %s without MIDI input",
                midi_port_name,
                self.instrument.get("instrument_name"),
            )
            midi_args: list[str] = []
        else:
            midi_args = [f"--midi-input={midi_index}"]

        proc = await spawn_logged(
            f"surge-xt-{self.instrument_index}",
            f"pw-jack",
            f"-p",
            f"{self.buffer_size}",
            f"surge-xt-cli",
            f"--audio-interface={'1.0'}",
            f"--audio-input-interface={'1.0'}",
            # f"--audio-output-interface={'0.25'}",
            *midi_args,
            f"--osc-in-port={self.osc_in_port}",
            f"--osc-out-port={self.osc_out_port}",
        )
        self.process = proc
        self.PID = proc.pid

        # Sleep 2s to allow Surge boot up
        await asyncio.sleep(2)
        
    async def start_pd_node(self):
        # print("engine start PD node")
        # await asyncio.sleep(1)
        pd_proc = await spawn_logged(
            f"puredata-{self.instrument_index}",
            *puredata_args(self.buffer_size, f"./puredata_nodes/passthrough_{self.instrument_index}.pd"),
        )
        self.pd_process = pd_proc
        self.puredata_process_id = pd_proc.pid
        try:
            # 
            await asyncio.sleep(1)
            await self.app.get_pipewire_config()
            await self.configure_duplex_node()
        except Exception as e:
            print("error in start_pd_node", e)
            return
        # Route and level the new node as the track's current slot was saved
        try:
            self.app.preset_selection_mode.restore_audio_in(self.instrument["instrument_short_name"])
        except Exception:
            logger.exception("Audio In: restoring the saved routing failed")
        # Needs a line that will connect duplex to surge-xt in
    
        
    
    async def kill_pd_node(self) -> None:
        if self.pd_process is not None:
            self.pd_process.kill()
        self.pd_process = None
        self.puredata_process_id = None
        self.puredata_client_id = None
        self.duplex_client = None
        # The next node's ports are new: links to this one's are gone with it
        self.reset_duplex_state()
    
    def get_duplex_client(self):
        for item in self.app.pipewire:
            if item["type"] == "PipeWire:Interface:Client":
                # print(item.get("info", {}).get("props", {}).get("application.process.id",None), self.puredata_process_id)
                try:
                    id = item.get("info", {}).get("props", {}).get("application.process.id",None)
                    if id == self.puredata_process_id:
                        self.duplex_client = item
                        self.puredata_client_id = self.duplex_client.get("id", None)
                except:
                    pass
        
        return self.duplex_client


    def get_duplex_node(self):
        for node in self.app.pipewire:
            if node["type"] == "PipeWire:Interface:Node":
                try:
                    id = node.get("info", {}).get("props", {}).get("client.id",None)
                    if id == self.puredata_client_id:
                        self.duplex_node = node
                except:
                    pass
        return self.duplex_node
        
        

    def get_duplex_ports(self):
        ports = filter(
            lambda x: x["type"] == "PipeWire:Interface:Port", self.app.pipewire
        )
        unsorted_duplex_ports = []
        if not self.duplex_node:
            self.get_duplex_node()
            
        for port in ports:
            # print(port["info"]["props"]["node.id"],  self.duplex_node["id"])
            if (
                self.duplex_node
                and port["info"]["props"]["node.id"] == self.duplex_node["id"]
            ):
                unsorted_duplex_ports.append(port)
        # print(len(unsorted_duplex_ports))
        for port in unsorted_duplex_ports:
            
            # TODO: Aendra really hates this perfectly reasonable match statement
            # port_name = port["info"]["props"]["port.name"]

            # port_type, port_index = port_name.split('_')

            # if port_type not in ['playback', 'capture']:
            #     continue

            # channel = "R" if int(port_index) % 2 else "L"
            # input_index = int(port_index) - 1 if channel == 'L' else int(port_index) - 2
            # self.duplex_ports["inputs" if port_type == 'playback' else 'outputs'][f"{'Input' if port_type == 'playback' else 'Output'} {input_index}"][channel] = port
           
            # print(port["info"]["props"]["port.name"]) 
            match port["info"]["props"]["port.name"]:
                
                case "input_1":
                    self.duplex_ports["inputs"]["Input 0"]["L"] = port
                case "input_2":
                    self.duplex_ports["inputs"]["Input 0"]["R"] = port
                case "input_3":
                    self.duplex_ports["inputs"]["Input 1"]["L"] = port
                case "input_4":
                    self.duplex_ports["inputs"]["Input 1"]["R"] = port
                case "input_5":
                    self.duplex_ports["inputs"]["Input 2"]["L"] = port
                case "input_6":
                    self.duplex_ports["inputs"]["Input 2"]["R"] = port
                case "input_7":
                    self.duplex_ports["inputs"]["Input 3"]["L"] = port
                case "input_8":
                    self.duplex_ports["inputs"]["Input 3"]["R"] = port
                case "input_9":
                    self.duplex_ports["inputs"]["Input 4"]["L"] = port
                case "input_10":
                    self.duplex_ports["inputs"]["Input 4"]["R"] = port
                case "input_11":
                    self.duplex_ports["inputs"]["Input 5"]["L"] = port
                case "input_12":
                    self.duplex_ports["inputs"]["Input 5"]["R"] = port
                case "input_13":
                    self.duplex_ports["inputs"]["Input 6"]["L"] = port
                case "input_14":
                    self.duplex_ports["inputs"]["Input 6"]["R"] = port
                case "input_15":
                    self.duplex_ports["inputs"]["Input 7"]["L"] = port
                case "input_16":
                    self.duplex_ports["inputs"]["Input 7"]["R"] = port
                case "output_1":
                    self.duplex_ports["outputs"]["Output 0"]["L"] = port
                case "output_2":
                    self.duplex_ports["outputs"]["Output 0"]["R"] = port
                case "output_3":
                    self.duplex_ports["outputs"]["Output 1"]["L"] = port
                case "output_4":
                    self.duplex_ports["outputs"]["Output 1"]["R"] = port
                case "output_5":
                    self.duplex_ports["outputs"]["Output 2"]["L"] = port
                case "output_6":
                    self.duplex_ports["outputs"]["Output 2"]["R"] = port
                case "output_7":
                    self.duplex_ports["outputs"]["Output 3"]["L"] = port
                case "output_8":
                    self.duplex_ports["outputs"]["Output 3"]["R"] = port
                case "output_9":
                    self.duplex_ports["outputs"]["Output 4"]["L"] = port
                case "output_10":
                    self.duplex_ports["outputs"]["Output 4"]["R"] = port
                case "output_11":
                    self.duplex_ports["outputs"]["Output 5"]["L"] = port
                case "output_12":
                    self.duplex_ports["outputs"]["Output 5"]["R"] = port
                case "output_13":
                    self.duplex_ports["outputs"]["Output 6"]["L"] = port
                case "output_14":
                    self.duplex_ports["outputs"]["Output 6"]["R"] = port
                case "output_15":
                    self.duplex_ports["outputs"]["Output 7"]["L"] = port
                case "output_16":
                    self.duplex_ports["outputs"]["Output 7"]["R"] = port
                case _:
                    pass


    async def disconnect_links_from_duplex_node(self) -> None:
        # init_links = [link for link in self.pipewire if link['type'] == 'PipeWire:Interface:Link' and link['info']['output-node-id'] == self.volume_node['id']]
        assert self.duplex_node is not None
        duplex_node = self.duplex_node
        link_list = []
        for link in self.app.pipewire:
            if link['type'] == 'PipeWire:Interface:Link':
                if link['info']['output-node-id'] == duplex_node['id'] or link['info']['input-node-id'] == duplex_node['id']:
                    link_list.append(link)
        for link in link_list:
            await disconnectPipewireLink(link['id'])

    async def connect_links_to_duplex_node(self) -> None:
        # Get the node
        # Connect node outputs to surge_xt inputs
        # No need to connect the inputs, that will be handled
        assert self.instrument_nodes, "No instrument nodes available"
        surge_node = self.instrument_nodes[0]
        # print("but not here")
        surge_input_ports = []
        for port in self.app.pipewire:
            if port['type'] == 'PipeWire:Interface:Port':
                if port['info']['props']['node.id'] == surge_node['id']:
                    if port['info']['props']['object.path'] == f"{self.jack_client_name}:input_0" or port['info']['props']['object.path'] == f"{self.jack_client_name}:input_1":
                        surge_input_ports.append(port)
        
        
        
        surge_L_input = [port for port in surge_input_ports if port['info']['props']['object.path'] == f"{self.jack_client_name}:input_0"].pop()
        surge_R_input = [port for port in surge_input_ports if port['info']['props']['object.path'] == f"{self.jack_client_name}:input_1"].pop()


        for idx in range(8):
            duplex_L_out = self.duplex_ports["outputs"][f'Output {idx}']["L"]
            duplex_R_out = self.duplex_ports["outputs"][f'Output {idx}']["R"]
            await connectPipewireSourceToPipewireDest(duplex_L_out['id'], surge_L_input['id'])
            await connectPipewireSourceToPipewireDest(duplex_R_out['id'], surge_R_input['id'])
        
        pass


    def getPID(self):
        return self.PID

    def getInstrumentPipewireID(self) -> Any:
        assert self.pipewire is not None
        return self.pipewire["id"]

    def getObjectSerial(self) -> Any:
        assert self.pipewire is not None
        return self.pipewire["info"]["props"]["object.serial"]

    async def updateConfigPureData(self) -> None:
        assert self.process is not None
        self.PID = self.process.pid

        pwConfig = await getPipewireConfigForPID(self.PID)
        if pwConfig:
            self.pipewire = pwConfig
            self.pipewireID = pwConfig["id"]


async def setVolumeByPipewireID(pipewire_id: Any, volume: Any) -> None:
    cmd = f"pw-cli s {pipewire_id} \"Props '{{mute: false, volume:{volume}}}'\""
    proc = await asyncio.create_subprocess_shell(
        cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )

    stdout, stderr = await proc.communicate()

    if stdout:
        print(stdout.decode().strip())
    elif stderr:
        print(stderr.decode().strip())


async def connectPipewireSourceToPipewireDest(source_id, dest_id):
    if not source_id or not dest_id:
        raise Exception("Invalid call to connectPipewireSourcetoPipewireDest()")

    try:
        # print("source id:", source_id, "dest_id", dest_id)
        cmd = f"pw-link {str(source_id)} {str(dest_id)}"
        # print(cmd)
        proc = await asyncio.create_subprocess_shell(
            cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
    except Exception as e:
        print("Error in connectPipewireSourceToPipewireDest")
        traceback.print_exc()
    stdout, stderr = await proc.communicate()

    if stdout:
        print(stdout.decode().strip())
    elif stderr:
        print(stderr.decode().strip())


async def disconnectPipewireSourceFromPipewireDest(source_id, dest_id):
    if not source_id or not dest_id:
        raise Exception("Invalid call to disconnectPipewireSourceFromPipewireDest()")
    try:
        cmd = f"pw-link -d {str(source_id)} {str(dest_id)}"
        # print(cmd)
        proc = await asyncio.create_subprocess_shell(
            cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
    except Exception as e:
        print("Error in disconnectPipewireSourceToPipewireDest")
        traceback.print_exc()
    stdout, stderr = await proc.communicate()

    if stdout:
        print(stdout.decode().strip())
    elif stderr:
        print(stderr.decode().strip())


async def disconnectPipewireLink(link_id):
    if not link_id:
        raise Exception("Invalid call to disconnectPipewireSourceFromPipewireDest()")
    try:
        cmd = f"pw-link -d {str(link_id)}"
        # print(cmd)
        proc = await asyncio.create_subprocess_shell(
            cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
    except Exception as e:
        print("Error in disconnectPipewireSourceToPipewireDest")
        traceback.print_exc()
    stdout, stderr = await proc.communicate()

    if stdout:
        print(stdout.decode().strip())
    if stderr:
        print(stderr.decode().strip())



# Given an engine PID, run pw-dump until the PID shows up and then return that node config
async def getPipewireConfigForPID(pid):
    if not pid:
        raise Exception("No PID provided to getPipewireConfigForPID()")
    i = 0
    while True:
        try:
            proc = await asyncio.create_subprocess_shell(
                "pw-dump -N Node",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await proc.communicate()
            if stdout:
                data = json.loads(stdout.decode().strip())
                # nodes = filter(lambda x: x["info"]["n-input-ports"] == 0, data)
                input_node, output_node = sorted(
                    filter(
                        lambda x: x["info"]["props"].get("application.process.id")
                        == int(pid),
                        data,
                    ),
                    key=lambda x: x["info"]["n-input-ports"],
                    reverse=True,
                )
                return {"input": input_node, "output": output_node}
        except:
            i += 1
            if i >= 10:
                raise Exception("GetPipewireConfigForPid unable to get nodes")
            await asyncio.sleep(0.25)


M2K_BINARY_ENV = "PUSHPIN_M2K_BIN"
DEFAULT_M2K_BINARY = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "engines", "m2k", "build", "m2k-jack"
)


def m2k_binary() -> str:
    """Path to m2k-jack ($PUSHPIN_M2K_BIN, else the engines/m2k build output)."""
    return os.path.expanduser(os.environ.get(M2K_BINARY_ENV) or DEFAULT_M2K_BINARY)


def m2k_available() -> bool:
    """Whether m2k-jack is built (engines/m2k/build.sh), so tracks can play mono2k."""
    path = m2k_binary()
    return os.path.isfile(path) and os.access(path, os.X_OK)


# A track's mono2k voice gets a MIDI port of its own beside the one Surge listens
# to, so each engine only hears notes while it is the track's active one.
M2K_PORT_SUFFIX = " m2k"


def m2k_port_name(instrument_short_name: str) -> str:
    return f"{instrument_short_name}{M2K_PORT_SUFFIX}"


M2K_TRACKS = 8


class M2KShared:
    """The one m2k-jack process every track's mono2k voice plays in.

    Each M2KEngine registers its track when it is built (all instruments are
    built before any engine starts); the first start() spawns m2k-jack with
    every registered track connected to its MIDI port. A track whose active
    engine is Surge sends nothing on that port, so its mono2k track is silent.
    """

    jack_client_name = "M2K"

    def __init__(self) -> None:
        self.tracks: dict[int, str] = {}  # m2k track (0-7) -> the MIDI port it listens to
        self.process: asyncio.subprocess.Process | None = None
        self._starting: asyncio.Lock | None = None

    def register(self, track: int, midi_port_name: str) -> None:
        if not 0 <= track < M2K_TRACKS:
            raise ValueError(
                f"{midi_port_name}: mono2k has tracks 0-{M2K_TRACKS - 1}, not {track} "
                "(the track is the instrument's instrument_index)"
            )
        other = self.tracks.get(track)
        if other is not None and other != midi_port_name:
            raise ValueError(f"mono2k track {track} is taken by {other}, not free for {midi_port_name}")
        self.tracks[track] = midi_port_name

    def args(self, buffer_size: int) -> list[str]:
        args = ["pw-jack", "-p", f"{buffer_size}", m2k_binary(), "--name", self.jack_client_name]
        # m2k-jack's tracks count from 1
        args += ["--enable", ",".join(str(t + 1) for t in sorted(self.tracks)) or "none"]
        for track, port_name in sorted(self.tracks.items()):
            args += ["--midi-connect", f"{track + 1}={port_name}"]
        return args

    async def ensure_started(self, buffer_size: int) -> asyncio.subprocess.Process:
        if self._starting is None:
            self._starting = asyncio.Lock()
        async with self._starting:
            if self.process is None:
                self.process = await spawn_logged("m2k", *self.args(buffer_size))
                # m2k-jack is up in well under a second; this matches Surge's
                # wait so PipeWire has the node by the time configure_pipewire runs.
                await asyncio.sleep(2)
        return self.process


_m2k_shared = M2KShared()


def m2k_shared() -> M2KShared:
    return _m2k_shared


def reset_m2k_shared() -> None:
    """Forget the shared process and its tracks (tests; a restart)."""
    global _m2k_shared
    _m2k_shared = M2KShared()


async def route_m2k_return(app: Any) -> None:
    """Send mono2k's reverb return through the master bus, with the tracks it's
    the reverb of. m2k-jack links it straight to the hardware, where it stays
    if the bus isn't running. Call it once the tracks are routed: they have
    linked the bus to the hardware output they were on by then."""
    bus = getattr(app, "master_bus", None)
    if getattr(bus, "available", False) is not True:
        return
    try:
        ports = {}
        for port in app.pipewire or []:
            if port["type"] == "PipeWire:Interface:Port":
                alias = port.get("info", {}).get("props", {}).get("port.alias")
                for channel, name in (("FL", "fx_L"), ("FR", "fx_R")):
                    if alias == f"{M2KShared.jack_client_name}:{name}":
                        ports[channel] = port["id"]
        if len(ports) < 2:
            return                       # no m2k-jack
        links = [link for link in app.pipewire if link["type"] == "PipeWire:Interface:Link"
                 and link["info"]["output-port-id"] in ports.values()]
        if bus.linked_sinks:
            for channel, port_id in ports.items():
                await connectPipewireSourceToPipewireDest(port_id, bus.inputs[channel])
        else:                            # no track took the bus anywhere: where the return was going
            sinks = {link["info"]["output-port-id"]: link["info"]["input-port-id"] for link in links}
            await bus.route((ports["FL"], ports["FR"]), (sinks[ports["FL"]], sinks[ports["FR"]]))
        for link in links:
            await disconnectPipewireLink(link["id"])
    except Exception:
        logger.exception("Could not send mono2k's reverb through the master bus")


class M2KEngine(SurgeXTEngine):
    """One MONO2K track (engines/m2k/m2k-jack): a track's mono2k voice.

    All tracks share one m2k-jack process: pushpin instrument N plays its
    track N (the instrument_index), out of that track's own JACK ports
    (trackN_L/R, counted from 1), listening to the instrument's own mono2k
    MIDI port ("<instrument> m2k"). Each track goes through the volume node
    the way a Surge instance does; the process's shared reverb return
    (fx_L/R) goes into the master bus (route_m2k_return). Its device pages
    (engines/m2k/definitions) send MIDI CC through the voice's MidiCCClient
    instead of OSC.
    """

    def __init__(
        self,
        app,
        sample_rate=48000,
        buffer_size=128,
        midi_device_idx=None,
        instrument_definition=None,
    ):
        super().__init__(
            app,
            sample_rate=sample_rate,
            buffer_size=buffer_size,
            midi_device_idx=midi_device_idx,
            instrument_definition=instrument_definition,
        )
        assert self.instrument is not None
        assert self.instrument_index is not None
        self.track = int(self.instrument_index)
        self.machine = self.instrument.get("m2k_machine", None)
        self.jack_client_name = M2KShared.jack_client_name
        self.output_port_names = (f"track{self.track + 1}_L", f"track{self.track + 1}_R")
        self.input_port_names = ()
        self.midi_port_name = m2k_port_name(self.instrument["instrument_short_name"])
        m2k_shared().register(self.track, self.midi_port_name)

    control_transport = "midi-cc"
    # Started after every Surge has opened its audio devices: Surge's
    # --audio-input-interface=1.0 is the first JACK client with outputs by name,
    # and "M2K" sorts ahead of the volume node ("pure_data") that 1.0 means
    start_late = True
    # m2k-jack takes parameter values as 14-bit NRPN (its core keeps 1/256 of a
    # step); these CCs are switches and stay plain 7-bit
    nrpn = True
    # mute, track on/off, machine, the trig types (amp, filter, LFOs), all sound/notes off
    PLAIN_CCS = frozenset({3, 9, 14, 21, 22, 23, 120, 123})
    # m2k-jack's machine-select CC; engines/m2k/definitions' slot-0 devices select on it
    MACHINE_ADDRESS = "/cc/14"

    # A device per slot (p-locks are stored by slot, so no two devices share
    # one). The first page: 1 AMP, 2 FILT, 3 FX, 4 DSTR, 5-7 LFO 1-3. The
    # second instrument page (slots 8-15): 8 VEL, 9 KEY TRACK, 10 FEEDBACK
    always_shown_slots = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10)

    def initial_slots(self) -> list[dict[str, Any] | None]:
        """Slot 0 holds one device per MONO2K machine, chosen by the machine CC.
        Every other page (AMP, FILT, FX, DSTR, the LFOs, VEL, KEY TRACK, FEEDBACK) is always shown."""
        slots: list[dict[str, Any] | None] = [None] * 16
        slots[0] = {"address": self.MACHINE_ADDRESS, "value": float(self.machine or 0)}
        return slots

    async def start(self) -> None:
        assert self.instrument is not None
        self.osc_in_port = self.instrument.get("osc_in_port")
        self.osc_out_port = self.instrument.get("osc_out_port")
        proc = await m2k_shared().ensure_started(self.buffer_size)
        self.process = proc
        self.PID = proc.pid


ENGINES: dict[str, type[Engine]] = {
    "surge-xt-cli": SurgeXTEngine,
    "mono2k": M2KEngine,
}
DEFAULT_ENGINE = "surge-xt-cli"
MONO2K_ENGINE = "mono2k"
# What the ADD TRACK menu calls each engine
ENGINE_LABELS = {"surge-xt-cli": "Surge XT", "mono2k": "Monomachine"}


def create_engine(app, instrument_definition, midi_device_idx) -> Engine:
    """Build the engine named by the definition's "engine" key (default Surge XT)."""
    name = instrument_definition.get("engine", DEFAULT_ENGINE)
    try:
        engine_class = ENGINES[name]
    except KeyError:
        raise ValueError(
            f'Unknown engine "{name}" for {instrument_definition.get("instrument_short_name")}; '
            f"expected one of {sorted(ENGINES)}"
        ) from None
    return engine_class(
        app,
        midi_device_idx=midi_device_idx,
        instrument_definition=instrument_definition,
    )


class ExternalEngine(Engine):
    def __init__(
        self,
        app,
        sample_rate=44100,
        buffer_size=128,
        midi_device_idx=None,
        instrument_definition={},  
        # TODO: create stub instrument def
    ):
        super().__init__(
            app,
            sample_rate=sample_rate,
            buffer_size=buffer_size,
            midi_device_idx=midi_device_idx,
            instrument_definition=instrument_definition,
        )

    def getPID(self):
        return self.PID

    def getInstrumentPipewireID(self) -> Any:
        assert self.pipewire is not None
        return self.pipewire["id"]

    def getObjectSerial(self) -> Any:
        assert self.pipewire is not None
        return self.pipewire["info"]["props"]["object.serial"]

    async def start(self):

        print("________External Engine Start Called________")
        print("________You shoudln't be doing this_________")
        # await asyncio.sleep(1)
        # self.process = await asyncio.create_subprocess_exec(
        #     "pw-jack",
        #     "overwitch-cli",
        #     "-n",
        #     "0",
        #     f"-b",
        #     f"8",
        #     f"-q",
        #     f"4",
        #     stdin=asyncio.subprocess.PIPE,
        #     stdout=asyncio.subprocess.PIPE,
        #     # stderr=asyncio.subprocess.PIPE,
            
        # )
        
        # self.PID = self.process.pid

        # await asyncio.sleep(2)

    async def updateConfig(self) -> None:
        assert self.process is not None
        self.PID = self.process.pid
        pwConfig = await getPipewireConfigForPID(self.PID)
        if pwConfig:
            self.pipewire = pwConfig
            self.pipewireID = pwConfig["id"]

    async def get_instrument_nodes(self):
        clients = filter(
            lambda x: x["type"] == "PipeWire:Interface:Client", self.app.pipewire.copy()
        )
        nodes = filter(
            lambda x: x["type"] == "PipeWire:Interface:Node", self.app.pipewire.copy()
        )
        client_id = [None]
        try:
            for client in clients:
                if client and client.get("info", {}).get("props", {}).get("application.name", {}) == "overwitch-service":
                    client_id.append(client["id"])
                    self.PID = client["info"]["props"]["application.process.id"]
            instrument_nodes = []
            for node in nodes:
                for id in client_id:
                    if (
                        node
                        and id != None
                        and node.get("info", {}).get("props", {}).get("client.id", None)
                        == (id)
                    ):
                        instrument_nodes.append(node)
            return instrument_nodes
        except Exception as e:
            print("Exception in get_instrument_nodes in engine.py")
            traceback.print_exc()