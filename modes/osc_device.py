from osc_controls import (
    OSCControl,
    OSCControlMacro,
    ControlSpacer,
    OSCSpacerAddress,
    OSCControlSwitch,
    OSCControlMenu,
    OSCGroup,
)
import asyncio
import push2_python
import logging
from definitions import PyshaMode
from ratelimit import limits
import definitions
from user_interface.display_utils import show_text

logger = logging.getLogger("osc_device")
# logger.setLevel(level=logging.DEBUG)


# What a page of devices does the same wherever it is: the synths' (OSCMode) and the
# mixer's (MixerMode).

def draw_device_tabs(ctx, labels, selected, color):
    """The devices' names along the top, the selected one in a box."""
    for i, label in enumerate(labels):
        show_text(
            ctx, i, 0, label, height=20,
            font_color=definitions.BLACK if i == selected else color,
            background_color=color if i == selected else definitions.BLACK,
        )


def light_page_buttons(buttons, device):
    """Page Left and Page Right, lit when the device has a page that way."""
    show_prev, show_next = device.get_next_prev_pages()
    for name, lit in (
        (push2_python.constants.BUTTON_PAGE_LEFT, show_prev),
        (push2_python.constants.BUTTON_PAGE_RIGHT, show_next),
    ):
        buttons.set_button_color(name, definitions.WHITE if lit else definitions.BLACK)


def page_after(button_name, device, page):
    """The page ``button_name`` goes to from ``page``: Page Left or Right, or the
    selected device's own button, which goes back a page if it can, else on."""
    show_prev, show_next = device.get_next_prev_pages()
    if button_name == push2_python.constants.BUTTON_PAGE_LEFT:
        return page - 1 if show_prev else page
    if button_name == push2_python.constants.BUTTON_PAGE_RIGHT:
        return page + 1 if show_next else page
    return page - 1 if show_prev else page + 1 if show_next else 0


def build_pages(controls):
    """Lay ``controls`` out on pages of 8 encoders: a control that won't fit
    on the current page starts the next (the rest filled with spacers), and a
    switch is followed by its active group's controls, padded with spacers to
    the switch's full width (its biggest group)."""
    pages = [[]]
    for control in controls:
        current_page = pages[-1]
        # If control won't fit
        if len(current_page) + control.size > 8:
            # Fill remaining page with spacers, and start a new one
            current_page.extend(ControlSpacer() for _ in range(8 - len(current_page)))
            current_page = []
            pages.append(current_page)

        current_page.append(control)
        if isinstance(control, OSCControlSwitch):
            active_group = control.get_active_group()
            group_controls = active_group.controls if active_group is not None else []
            current_page.extend(group_controls)
            # Every group takes the same room: a family with fewer controls (a
            # filter's Allpass or S&H) used to pull every knob after it one
            # place left, and with them the p-locks recorded by position
            used = sum(c.size for c in group_controls)
            current_page.extend(ControlSpacer() for _ in range(control.size - 1 - used))
    return pages


# Layouts kept per device (one per combination of its switches' groups)
PAGES_CACHE_SIZE = 16


def cached_pages(device):
    """device.pages, rebuilt only when the layout can have changed: other
    controls (a new list, or the same list refilled, as AudioInDevice.update
    does), or a switch on another group. Pages are read many times a frame
    and on every encoder turn; building them each time made new lists and
    spacers on every read. The layouts are shared: don't change the lists
    returned."""
    controls = tuple(device.controls)
    groups = tuple(int(c.value) for c in controls if isinstance(c, OSCControlSwitch))
    cache = device.__dict__.get("_pages_cache")
    # The same control objects, in the same order (by identity, not ==)
    if cache is None or len(cache[0]) != len(controls) or any(
        a is not b for a, b in zip(cache[0], controls)
    ):
        cache = (controls, {})
        device.__dict__["_pages_cache"] = cache
    layouts = cache[1]
    pages = layouts.get(groups)
    if pages is None:
        if len(layouts) >= PAGES_CACHE_SIZE:
            layouts.clear()
        pages = layouts[groups] = build_pages(controls)
    return pages


class OSCDevice(PyshaMode):
    @property
    def size(self):
        i = 0
        for control in self.controls:
            i += control.size

        return i

    @property
    def pages(self):
        return cached_pages(self)

    def __init__(
        self, config, osc={"client": {}, "server": {}, "dispatcher": {}}, engine=None, **kwargs
    ):
        self.app = kwargs["app"]
        self.engine = engine
        self.label = ""
        self.definition = {}
        self.controls = []
        self.page = 0
        self.slot = None
        self.definition = config
        self.modmatrix = config.get("modmatrix", True)
        self.osc = osc
        self.label = config.get("name", "Device")
        self.dispatcher = osc.get("dispatcher", None)
        self.slot = config.get("slot", None)
        self.log_in = logger.getChild(f"in-{kwargs['osc_in_port']}")
        self.log_out = logger.getChild(f"out-{kwargs['osc_out_port']}")
        # IMPORTANT: if using query_all_params do not uncomment the following:
        # self.dispatcher.map("*", lambda *message: self.log_in.debug(message))
        self.init = config.get("init", [])
        get_color = kwargs.get("get_color")
        control_definitions = config.get("controls", [])

        # Configure controls
        for control_def in control_definitions:
            match control_def["$type"]:
                case "control-spacer":
                    self.controls.append(ControlSpacer())
                case "control-macro":
                    control = OSCControlMacro(control_def, get_color, self.send_message)
                    for param in control_def["params"]:
                        self.dispatcher.map(param["address"], control.set_state)
                    self.controls.append(control)
                case "control-range":
                    control = OSCControl(control_def, get_color, self.send_message)
                    self.dispatcher.map(control.address, control.set_state)
                    if control.labels_address:
                        self.dispatcher.map(control.labels_address, control.set_labels_source)
                    self.controls.append(control)
                case "control-spacer-address":
                    control = OSCSpacerAddress(control_def, self.send_message)
                    self.dispatcher.map(control.address, control.set_state)
                    self.controls.append(control)
                case "control-switch":
                    control = OSCControlSwitch(
                        control_def, get_color, self.send_message, self.dispatcher
                    )
                    # print(f'ControlSwitch address: {control.address}, label: {control.label}')
                    
                    if control.address:
                        self.dispatcher.map(control.address, control.set_state)

                    self.controls.append(control)

                case "control-menu":
                    control = OSCControlMenu(control_def, get_color, self.send_message)
                    if control.address:
                        self.dispatcher.map(control.address, control.set_state)

                    # for item in control.items:
                    #     if item.address:
                    #         self.dispatcher.map(item.address, control.set_state)
                    #     else:
                    #         raise Exception(f"{item} has no message.address property")

                    self.controls.append(control)
                case _:
                    Exception(
                        f"Invalid parameter: {control_def}; did you forget $type?"
                    )

        # Call /q endpoints for each control currently displayed
        # self.query_visible_controls()
        # mapped_addresses = self.dispatcher
        # Select if it has a select attribute
        # for control in self.get_visible_controls():
        #     if hasattr(control, "select"):
        #         control.select()

    def select_sync(self):
        for cmd in self.init:
            self.send_message(cmd["address"], float(cmd["value"]))

    async def select(self):

        instrument_shortname = self.app.osc_mode.get_current_instrument_short_name_helper()
        instrument = self.app.instruments[instrument_shortname]

        await asyncio.sleep(0.1)
        for cmd in self.init:
            self.send_message(cmd["address"], float(cmd["value"]))
            # instrument.set_slot_state(cmd["address"], float(cmd["value"]))
            await asyncio.sleep(0.1)
    


    def send_message(self, *args):
        self.log_out.debug(args)
        return self.osc["client"].send_message(*args)

    def query(self):
        for control in self.get_visible_controls():
            control.query()

    def query_all(self):
        # print("device q all")
        for control in self.controls:
            control.query()

    def held_step(self):
        """The sequencer step being held, whose locks the knobs show; None if none is."""
        return self.app.steps_held[0] if len(self.app.steps_held) != 0 else None

    def draw(self, ctx):
        visible_controls = self.get_visible_controls()
        instrument_name = self.app.metro_sequencer_mode.get_current_instrument_short_name_helper()

        seq = self.app.metro_sequencer_mode.instrument_sequencers[instrument_name]
        step = self.held_step()
        draw_lock = step is not None

        # When a pad is held, temporarily override each OSCControlSwitch's value
        # to the held pad's lock value so that self.pages shows the locked group's
        # controls instead of the current (playhead-driven) group.
        # The override is restored immediately after pages is computed so it never
        # persists between frames and cannot cause flicker.
        switch_saved_values = {}
        if step is not None:
            pg, pg_offset = 0, 0
            for ctrl in self.controls:
                if pg_offset + ctrl.size > 8:
                    pg += 1
                    pg_offset = 0
                if pg == self.page and isinstance(ctrl, OSCControlSwitch):
                    lv = seq.get_lock_state(step, pg_offset + pg * 8)
                    if lv is not None:
                        switch_saved_values[ctrl] = ctrl.value
                        ctrl.value = lv
                pg_offset += ctrl.size

        all_controls = self.pages

        for ctrl, saved in switch_saved_values.items():
            ctrl.value = saved
        offset = 0
        
        # TODO: Those are broken, subpage does not draw correctly
        other_page = (self.page + 1) % 2
        for control in all_controls[self.page]:
            if offset + 1 <= 8:
                
                # Draw the lock but only if the lock value is not None and pad is pressed
                if step != None and seq.get_lock_state(step, offset + self.page * 8) != None:
                    lock_value = seq.get_lock_state(step, offset + self.page * 8)
                    control.draw(ctx, offset, draw_lock=draw_lock, lock_value=lock_value)
                else:
                    control.draw(ctx, offset)
                offset += 1
        offset = 0
        try:
            for control in all_controls[other_page]:
                if offset + 1 <= 8:
                
                    # Draw the lock but only if the lock value is not None and pad is pressed
                    if step != None and seq.get_lock_state(step, offset+ other_page*8) != None:
                        lock_value = seq.get_lock_state(step, offset+other_page*8)
                        control.draw_submenu(ctx, offset, draw_lock=draw_lock, lock_value=lock_value)
                    else:
                        control.draw_submenu(ctx, offset)
                    offset += 1
        except:
            pass
        

    
    def get_next_prev_pages(self):
        show_prev = False
        if self.page > 0:
            show_prev = True

        show_next = False
        if (self.page + 1) < len(self.pages):
            show_next = True

        return show_prev, show_next

    def set_page(self, page):
        self.page = page
        # self.query_visible_controls()
        # print("PAGE: ", self.page)
        # print(*self.pages[self.page], sep="\n")

    def query_visible_controls(self):
        visible_controls = self.get_visible_controls()
        for control in visible_controls:
            if hasattr(control, "address") and control.address is not None:
                self.send_message("/q" + control.address, None)

    def query_all_controls(self):
        all_controls = self.get_all_controls()
        for control in all_controls:
            if hasattr(control, "address") and control.address is not None:
                self.send_message("/q" + control.address, None)

    def get_visible_controls(self):
        return self.pages[self.page]

    def get_all_controls(self):
        """Every control on every page (it used to stop after the second)."""
        return [control for page in self.pages for control in page]


    def turn(self, encoder_idx, increment):
        visible_controls = self.get_visible_controls()
        # A page with fewer than 8 controls (a device's last page) leaves
        # the encoders past them with nothing to turn
        if encoder_idx < len(visible_controls):
            visible_controls[encoder_idx].update_value(increment)

    def on_encoder_rotated(self, encoder_name, increment):
        try:
            #This if statement is for setting post-synth volume levels
            if encoder_name == push2_python.constants.ENCODER_SWING_ENCODER:
                instrument = self.app.osc_mode.get_current_instrument()
                self.app.adjust_track_volume(instrument, increment)
            else: 
                encoder_idx = [
                    push2_python.constants.ENCODER_TRACK1_ENCODER,
                    push2_python.constants.ENCODER_TRACK2_ENCODER,
                    push2_python.constants.ENCODER_TRACK3_ENCODER,
                    push2_python.constants.ENCODER_TRACK4_ENCODER,
                    push2_python.constants.ENCODER_TRACK5_ENCODER,
                    push2_python.constants.ENCODER_TRACK6_ENCODER,
                    push2_python.constants.ENCODER_TRACK7_ENCODER,
                    push2_python.constants.ENCODER_TRACK8_ENCODER,
                ].index(encoder_name)
                if self.app.metro_sequencer_mode.disable_controls == False:
                    self.turn(encoder_idx, increment)

                    # Update state with current control value
                    # instrument_shortname = self.app.osc_mode.get_current_instrument_short_name_helper()
                    # state = self.app.osc_mode.state 
                    # if len(state) == 0:
                        # self.app.osc_mode.load_state()
                    # state[instrument_shortname][self.slot][encoder_idx] = control.value


        except ValueError:
            pass  # Encoder not in list

        