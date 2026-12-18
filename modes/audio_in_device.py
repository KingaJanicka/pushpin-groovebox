from osc_controls import (
    OSCControl,
    ControlSpacer,
    OSCControlSwitch,
    OSCGroup,
)
import copy
import push2_python
import logging
import asyncio
import traceback
import definitions
from engine import connectPipewireSourceToPipewireDest
from engine import disconnectPipewireSourceFromPipewireDest
import audio_in_state
from modes.osc_device import OSCDevice, log_draw_failure_once
logger = logging.getLogger("osc_device")
# logger.setLevel(level=logging.DEBUG)
from ratelimit import limits
from controllers import push2_constants

# Page 2's source switches: a group per source, its onselect value the
# source's index in AudioInDevice.sources
SOURCE_ADDRESS = "/route"
NO_SOURCE_ADDRESS = "/"
NO_SOURCE_LABEL = "None sel."


class AudioInDevice(OSCDevice):
    """A track's Audio In page: its duplex node's levels (page 1) and where
    each of its 4 columns takes its sound from (page 2). Paging, querying
    and sending are OSCDevice's; it builds its own controls instead of
    reading a device definition."""
    @property
    def instrument(self):
        return self.get_instrument_for_pid(self.engine.PID)

    def __init__(
        self,
        config,
        osc={"client": {}, "server": {}, "dispatcher": {}},
        engine=None,
        **kwargs,
    ):
        self.page_one_controls = []
        self.last_knob_turned = 0
        self.app = kwargs["app"]
        self.input_gains = [0 ,0 ,0 ,0 ,0 ,0 ,0 ,0]
        self.engine = engine
        self.label = ""
        self.definition = {}
        # self.modmatrix = config.get("modmatrix", True)
        self.modmatrix = False
        self.controls = []
        self.page = 0
        self.slot = None
        self.definition = config
        self.osc = osc
        self.label = config.get("name", "Device")
        self.dispatcher = osc.get("dispatcher", None)
        self.instrument_ports = []
        self.switches = []
        self.sources = []
        self.slot = config.get("slot", None)
        self.log_in = logger.getChild(f"in-{kwargs['osc_in_port']}")
        self.log_out = logger.getChild(f"out-{kwargs['osc_out_port']}")
        # IMPORTANT: if using query_all_params do not uncomment the following:
        # self.dispatcher.map("*", lambda *message: self.log_in.debug(message))
        self.init = config.get("init", [])
        self.get_color = kwargs.get("get_color")
        control_definitions = config.get("controls", [])
        # Configure controls
        osc_number = self.slot + 1
        audio_channel_control = OSCControl(
            {
                "$type": "control-range",
                "label": "Audio Channel",
                "address": f"/param/a/osc/{osc_number}/param1",
                "min": 0,
                "max": 1,
                "bipolar": 1,
            },
            self.get_color,
            self.send_message,
        )
        self.dispatcher.map(
            audio_channel_control.address, audio_channel_control.set_state
        )
        self.controls.append(audio_channel_control)
        self.page_one_controls.append(audio_channel_control)

        audio_gain_control = OSCControl(
            {
                "$type": "control-range",
                "label": "Audio Gain",
                "address": f"/param/a/osc/{osc_number}/param2",
                "min": 0,
                "max": 1,
            },
            self.get_color,
            self.send_message,
        )
        self.dispatcher.map(audio_gain_control.address, audio_gain_control.set_state)
        self.page_one_controls.append(audio_gain_control)

        in_1_gain = OSCControl(
            {
                "$type": "control-range",
                "label": "In 1 Gain",
                "address": "None",
                "min": 0,
                "max": 1,
            },
            self.get_color,
            self.set_duplex_volumes,
        )
        self.controls.append(in_1_gain)
        self.page_one_controls.append(in_1_gain)

        in_2_gain = OSCControl(
            {
                "$type": "control-range",
                "label": "In 2 Gain",
                "address": "None",
                "min": 0,
                "max": 1,
            },
            self.get_color,
            self.set_duplex_volumes,
        )
        self.controls.append(in_2_gain)
        self.page_one_controls.append(in_2_gain)

        in_3_gain = OSCControl(
            {
                "$type": "control-range",
                "label": "In 3 Gain",
                "address": "None",
                "min": 0,
                "max": 1,
            },
            self.get_color,
            self.set_duplex_volumes,
        )
        self.controls.append(in_3_gain)
        self.page_one_controls.append(in_3_gain)
        
        in_4_gain = OSCControl(
            {
                "$type": "control-range",
                "label": "In 4 Gain",
                "address": "None",
                "min": 0,
                "max": 1,
            },
            self.get_color,
            self.set_duplex_volumes,
        )
        self.controls.append(in_4_gain)
        self.page_one_controls.append(in_4_gain)

        low_cut_control = OSCControl(
            {
                "$type": "control-range",
                "label": "Low Cut",
                "address": f"/param/a/osc/{osc_number}/param6",
                "min": 0,
                "max": 1,
            },
            self.get_color,
            self.send_message,
        )
        self.dispatcher.map(low_cut_control.address, low_cut_control.set_state)
        self.controls.append(low_cut_control)
        self.page_one_controls.append(low_cut_control)

        high_cut_control = OSCControl(
            {
                "$type": "control-range",
                "label": "High Cut",
                "address": f"/param/a/osc/{osc_number}/param7",
                "min": 0,
                "max": 1,
            },
            self.get_color,
            self.send_message,
        )
        self.dispatcher.map(high_cut_control.address, high_cut_control.set_state)
        self.controls.append(high_cut_control)
        self.page_one_controls.append(high_cut_control)
        self.gain_controls = [in_1_gain, in_2_gain, in_3_gain, in_4_gain]
        for control in self.get_visible_controls():
            if hasattr(control, "select"):
                control.select()
        # self.update()

    def update(self):
        """Rebuild page 2: a source switch (and its menu) for each of this
        device's 4 duplex columns, each showing what the column is linked to."""
        self.controls.clear()
        # The knobs show the engine's levels (a restored slot sets them there)
        base = 4 * (self.slot or 0)
        for offset, control in enumerate(self.gain_controls):
            control.value = float(self.engine.audio_in_gains[base + offset] or 0.0)
        for control in self.page_one_controls:
            self.controls.append(control)
        name = self.engine.instrument["instrument_name"]
        control_def = {
            "$type": "control-switch",
            "label": name,
            "groups": [{
                "$type": "group",
                "label": NO_SOURCE_LABEL,
                "onselect": {
                    "$type": "message",
                    "$comment": "Disconnect the column",
                    "address": NO_SOURCE_ADDRESS,
                    "value": 0,
                },
                "controls": [
                    {
                        "$type": "control-menu",
                        "items": [
                            {
                                "$type": "menu-item",
                                "label": "None",
                                "onselect": {
                                    "$type": "message",
                                    "$comment": "Disconnect the column",
                                    "address": NO_SOURCE_ADDRESS,
                                    "value": 0,
                                },
                            },
                        ],
                    }
                ],
            }],
        }

        # A source is named by its place in self.sources, not its engine's PID:
        # every mono2k track plays in the same m2k-jack process.
        self.sources = list(self.app.instruments.values())
        for index, instrument in enumerate(self.sources):
            control_def["groups"].append({
                "$type": "group",
                "label": definitions.track_label(instrument.name),
                "onselect": {
                    "$type": "message",
                    "$comment": "",
                    "address": SOURCE_ADDRESS,
                    "value": index,
                },
                "controls": [
                    {
                        "$type": "control-menu",
                        "items": [
                            {
                                "$type": "menu-item",
                                "label": "L+R",
                                "onselect": {
                                    "$type": "message",
                                    "$comment": "",
                                    "address": SOURCE_ADDRESS,
                                    "value": index,
                                },
                            },
                        ],
                    }
                ],
            })

        overwitch = self.app.external_instruments[0] if self.app.external_instruments else None
        if overwitch is not None and overwitch.engine.PID is not None:
            index = len(self.sources)
            self.sources.append(overwitch)
            control_def["groups"].append({
                "$type": "group",
                "label": f'{overwitch.name}',
                "onselect": {
                    "$type": "message",
                    "$comment": "",
                    "address": SOURCE_ADDRESS,
                    "value": index,
                },
                "controls": [
                    {
                        "$type": "control-menu",
                        # Each item is one of Overwitch's (mono) outputs; the
                        # column takes the item showing on the menu
                        "items": [
                            {
                                "$type": "menu-item",
                                "label": port["info"]["props"]["port.name"],
                                "onselect": {
                                    "$type": "message",
                                    "$comment": "",
                                    "address": SOURCE_ADDRESS,
                                    "value": index,
                                },
                            }
                            for port in overwitch.engine.pw_ports["output"]
                        ],
                    }
                ],
            })

        self.switches = []
        for column_offset in range(4):
            try:
                switch = OSCControlSwitch(
                    control_def, self.get_color, self.connect_ports_duplex, self.dispatcher
                )
            except Exception:
                logger.exception("Audio In: building the source switch failed")
                continue
            self.show_routing(switch, self.column_for(column_offset))
            self.switches.append(switch)
            self.controls.append(switch)

    def show_routing(self, switch, column):
        """Point a freshly built switch at what its column is linked to."""
        connection = self.engine.connections[column]
        source = connection.get("source")
        if source is None:
            return
        labels = [group.label for group in switch.groups]
        source = definitions.track_label(source)       # (saved by its name, shown as the Push shows it)
        if source not in labels:
            return
        idx = labels.index(source)
        switch.value = float(idx)
        switch.knob_value = float(idx)
        port_label = connection.get("port")
        if port_label is not None:
            menu = switch.groups[idx].controls[0]
            items = [item.label for item in menu.items]
            if port_label in items:
                menu.value = items.index(port_label)

    def empty_func(self, *args):
        pass

    async def select(self):
        # self.query_visible_controls()
        self.update()
        for cmd in self.init:
            self.send_message(cmd["address"], float(cmd["value"]))
            await asyncio.sleep(0.2)

    async def spawn_puredata_node(self):
        instrument_name = self.app.instrument_selection_mode.get_current_instrument_short_name()
        await self.app.instruments[instrument_name].engine.start_pd_node()
        await self.app.instruments[instrument_name].engine.configure_pipewire()

    async def kill_puredata_node(self):
        instrument_name = self.app.instrument_selection_mode.get_current_instrument_short_name()
        await self.app.instruments[instrument_name].engine.kill_pd_node()

    def set_duplex_volumes(self, *args):
        """An "In N Gain" knob moved: keep this device's 4 columns' levels on
        the engine (slot 0's device has columns 0-3, slot 1's columns 4-7),
        then send every column's level to the duplex node."""
        # The knob has its new value already; the gains must follow it before
        # they're sent, or the node gets the knob's previous value
        base = 4 * (self.slot or 0)
        for offset, control in enumerate(self.gain_controls):
            self.engine.audio_in_gains[base + offset] = control.value
        self.input_gains[:] = self.engine.audio_in_gains
        audio_in_state.send_gains(self.engine)

    def column_for(self, column_offset):
        """Duplex column of this device's ``column_offset``-th switch (0-3)."""
        return column_offset + 4 * (self.slot or 0)

    def source_ports(self, source, column):
        """(L, R) PipeWire port ids that ``source`` feeds a column with, or None."""
        port_label = None
        if source is not None and source in self.app.external_instruments:
            # Overwitch: the mono output its menu shows, to both sides
            item = self.switches[column % 4].get_active_group().controls[0].get_active_menu_item()
            if item is None:
                return None
            port_label = item.label
        return audio_in_state.source_ports(self.app, source, port_label)

    def connect_ports_duplex(self, *args):
        """A column's source switch or menu changed: link the chosen source's
        outputs into that column's duplex input (unlinking the old source).

        The duplex outputs are linked to Surge's input once, when the node
        starts (SurgeXTEngine.connect_links_to_duplex_node), and stay linked:
        the app queue runs its tasks concurrently, so unlinking and relinking
        an output here could leave it unlinked.
        """
        addr, val, *rest = args
        # Switches and menus also ask for "/q..." with no value
        if val is None or addr not in (SOURCE_ADDRESS, NO_SOURCE_ADDRESS):
            return
        column = self.column_for(int(self.last_knob_turned / 2))

        duplex_in = self.engine.duplex_ports["inputs"][f"Input {column}"]
        if not duplex_in["L"] or not duplex_in["R"]:
            logger.warning("Audio In: the duplex node isn't up; can't route column %s", column)
            return
        duplex_in_L = duplex_in["L"]["id"]
        duplex_in_R = duplex_in["R"]["id"]

        source_label = None
        port_label = None
        new_L = new_R = None
        if addr == SOURCE_ADDRESS:
            idx = int(val)
            source = self.sources[idx] if 0 <= idx < len(self.sources) else None
            ports = self.source_ports(source, column)
            if ports is None:
                logger.warning("Audio In: no output ports for source %s", getattr(source, "name", val))
                return
            new_L, new_R = ports
            source_label = source.name
            if source in self.app.external_instruments:
                port_label = self.switches[column % 4].get_active_group().controls[0].label

        connection = self.engine.connections[column]
        old_L, old_R = connection["L"], connection["R"]
        if (old_L, old_R) == (new_L, new_R):
            return

        if old_L is not None and old_R is not None:
            self.app.queue.append(disconnectPipewireSourceFromPipewireDest(old_L, duplex_in_L))
            self.app.queue.append(disconnectPipewireSourceFromPipewireDest(old_R, duplex_in_R))

        connection["L"], connection["R"] = new_L, new_R
        connection["source"] = source_label
        connection["port"] = port_label
        if new_L is not None and new_R is not None:
            self.app.queue.append(connectPipewireSourceToPipewireDest(new_L, duplex_in_L))
            self.app.queue.append(connectPipewireSourceToPipewireDest(new_R, duplex_in_R))


    def draw(self, ctx):
        visible_controls = self.get_visible_controls()
        all_controls = self.pages
        offset = 0
        for control in all_controls[self.page]:
            if offset + 1 <= 8:
                control.draw(ctx, offset)
                offset += 1
        offset = 0
        other_page = (self.page + 1) % 2
        if other_page < len(all_controls):
            try:
                for control in all_controls[other_page]:
                    if offset + 1 <= 8:
                        control.draw_submenu(ctx, offset)
                        offset += 1
            except Exception:
                log_draw_failure_once(self, "the other page's controls")

    def get_pipewire_config(self):
        for item in self.clients:
            pid = item["info"]["props"].get("application.process.id")
            if pid == self.engine.PID:
                return item

    def get_instrument_for_pid(self, pid):
        instruments = self.app.instruments
        external = self.app.external_instruments
        for instrument in instruments.values():
            if instrument.engine.PID == pid:
                return instrument
        for instrument in external:
            if instrument.engine.PID == pid:
                return instrument
        return None

    def turn(self, encoder_idx, increment):
        # Before the knob moves: a source switch's callback routes the column
        # of the knob being turned
        self.last_knob_turned = encoder_idx
        super().turn(encoder_idx, increment)

    def select_sync(self):
        self.update()
        super().select_sync()

    def query_all_controls(self):
        # Page 2 is rebuilt from the engine first, so the queries reach the
        # controls now showing
        self.update()
        super().query_all_controls()

    def on_encoder_released(self, encoder_name):
        try:
            encoder_idx = push2_constants.TRACK_ENCODERS.index(encoder_name)
            if self.page == 1:
                pass
        
        except ValueError:
            pass
