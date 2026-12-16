from __future__ import annotations

import json
import os
import sys
import platform
import time
import traceback
from typing import Any
import cairo
import definitions
import mido
import numpy
import push2_python
import asyncio
import logging
import jack
import isobar as iso
import sequencer.isobar_threads  # noqa: F401  (before any Track exists: stops a thread leak per note)
from sequencer.scheduler import Scheduler, tune_interpreter_for_timing
import re
import shutdown
import updater
from push_connection import PushConnection
from button_lights import ButtonLights
from utilities.volume_taper import DEFAULT_TRACK_FADER, fader_to_gain, step_fader
from ratelimit import limits
from pythonosc.udp_client import SimpleUDPClient
from pythonosc.osc_server import AsyncIOOSCUDPServer
from pythonosc.dispatcher import Dispatcher

from engine import disconnectPipewireLink, puredata_args, spawn_logged
from engine import MONO2K_ENGINE, route_m2k_return
from m2k_reverb import M2KReverb
from master_bus import MasterBus
from startup_screen import StartupScreen, first_boot_pending, run_first_boot
from modes.melodic_mode import MelodicMode
from modes.instrument_selection_mode import InstrumentSelectionMode
from modes.instrument import mono2k_clock_port
from modes.rhythmic_mode import RhythmicMode
from modes.slice_notes_mode import SliceNotesMode
from modes.metro_sequencer_mode import MetroSequencerMode
from modes.settings_mode import SettingsMode
from modes.clip_selection_mode import ClipSelectionMode
from modes.main_controls_mode import MainControlsMode
from modes.midi_cc_mode import MIDICCMode
from modes.osc_mode import OSCMode
from modes.preset_selection_mode import PresetSelectionMode
from modes.ddrm_tone_selector_mode import DDRMToneSelectorMode
from modes.menu_mode import MenuMode
from modes.engine_selection_mode import EngineSelectionMode
from modes.mixer_mode import MixerMode
from modes.rename_mode import RenameMode
from modes.wifi_mode import WifiMode
from modes.mute_mode import MuteMode
from user_interface.display_utils import show_notification
from user_interface.recording_context import RecordingContext
from user_interface.display_process import DisplayProcess
from modes.external_instrument import ExternalInstrument
from definitions import DEFAULT_GLOBAL_TEMPO

# An update is fine once the app has run for this long (seconds)
UPDATE_TRIAL = 10
# How long the master bus may take to appear in PipeWire (seconds)
MASTER_BUS_TIMEOUT = 10

logger = logging.getLogger("app.py")
# logging.basicConfig(level=logging.DEBUG)
# logging.getLogger().setLevel(level=logging.DEBUG)


class PyshaApp(object):
    # global state
    instruments: dict[str, Any] = {}
    tempo = DEFAULT_GLOBAL_TEMPO
    # midi
    midi_out: Any = None
    available_midi_out_device_names: list[Any] = []
    midi_out_channel = 0  # 0-15
    midi_out_tmp_device_idx: Any = None  # store device names while rotating encoders

    midi_in: Any = None
    available_midi_in_device_names: list[Any] = []
    midi_in_channel = 0  # 0-15
    midi_in_tmp_device_idx: Any = None  # store device names while rotating encoders

    notes_midi_in: Any = None  # MIDI input device only used to receive note messages and illuminate pads/keys
    notes_midi_in_tmp_device_idx: Any = None  # store device names while rotating encoders

    # push
    push: Any = None
    use_push2_display: bool | None = None
    target_frame_rate: int | None = None

    # frame rate measurements
    actual_frame_rate = 0
    current_frame_rate_measurement = 0
    current_frame_rate_measurement_second = 0

    # other state vars
    active_modes: list[Any] = []
    previously_active_mode_for_xor_group: dict[str, Any] = {}
    pads_need_update = True
    buttons_need_update = True
    timeline_needs_reset = False
    steps_held: list[Any] = []

    # notifications
    notification_text: str | None = None
    notification_time = 0

    # fixing issue with 2 lumis and alternating channel pressure values
    last_cp_value_recevied = 0
    last_cp_value_recevied_time = 0

    # client = SimpleUDPClient("127.0.0.1", 1032)
    tasks: set[Any] = set()
    queue: list[Any] = []

    # Pipewire-related
    external_instruments: list[Any] = []
    pipewire: list[Any] | None = None
    # Fader positions (0..1) per channel; set_main_volumes() maps them to gain.
    volumes: list[float] = [DEFAULT_TRACK_FADER] * 16
    # Master fader position (0..1, same taper): scales every track's gain.
    # Top (0 dB) by default, so it changes nothing until it's turned down.
    master_volume: float = 1.0
    # Shift held, and whether it was used with an encoder (Shift + Master) while
    # held: then letting go of it doesn't also do Shift's own job.
    shift_held: bool = False
    shift_combo_used: bool = False
    # The last volume change, for the track strip: (track index, text, until
    # when it shows), and the volume encoders being touched (#109)
    volume_readout: tuple[int, str, float] | None = None
    volume_encoders_touched: set[str] = set()
    volume_client: Any = None
    volume_node: Any = None
    iso_midi_in: Any = None
    global_timeline: Any = None
    pwcli: Any = None
    puredata_process_id: int | None = None
    puredata_client_id: Any = None
    # Magic number is defined in the puradata patch
    volume_node_osc_address = 1058
    volume_node_osc_client: Any = None
    volume_node_osc_server: Any = None
    volume_node_osc: Any = None
    log_in: logging.Logger | None = None
    # The progress bar on the Push until run_loop draws (None: not shown)
    startup_screen: StartupScreen | None = None
    update_note: str = ""
    m2k_reverb: M2KReverb | None = None
    
    def __init__(self, show_startup_screen=False):
        if os.path.exists("settings.json"):
            settings = json.load(open("settings.json"))
        else:
            settings = {}

        # Setup stuff for the volume node osc client
        dispatcher = Dispatcher()
        log_in = logger.getChild(f"in-{self.volume_node_osc_address}")
        self.log_in = log_in
        dispatcher.set_default_handler(lambda *message: log_in.debug(message))
        self.volume_node_osc_client = SimpleUDPClient("127.0.0.1", int(self.volume_node_osc_address))
        self.volume_node_osc = {"client": self.volume_node_osc_client, "server": self.volume_node_osc_server, "dispatcher": dispatcher}
        
        self.set_midi_in_channel(settings.get("midi_in_default_channel", 0))
        self.set_midi_out_channel(settings.get("midi_out_default_channel", 0))
        self.target_frame_rate = settings.get("target_frame_rate", 30)
        self.use_push2_display = settings.get("use_push2_display", True)
        self._display_process = DisplayProcess()
        if self.use_push2_display:
            self._display_process.start()

        self.init_midi_in(device_name=settings.get("default_midi_in_device_name", None))
        self.init_midi_out(
            device_name=settings.get("default_midi_out_device_name", None)
        )
        iso_midi_in_device_name = None
        # TODO: this is a bodge and should be made to work without the try/except
        try:
            for port in iso.get_midi_input_names():
                if settings.get("default_midi_in_device_name") in port:
                    iso_midi_in_device_name = port
                    self.iso_midi_in = iso.MidiInputDevice(device_name=iso_midi_in_device_name)
                    self.global_timeline = Scheduler(external=True)
                    self.iso_midi_in.clock_target = self.global_timeline
                    self.global_timeline.listen()
            
            if iso_midi_in_device_name == None:
                self.global_timeline = Scheduler(self.tempo)
    
        except:
            if iso_midi_in_device_name == None:
                self.global_timeline = Scheduler(self.tempo)

    
    
        self.init_notes_midi_in(
            device_name=settings.get("default_notes_midi_in_device_name", None)
        )
        self.tasks = set()
        self.queue = []
        # Every track summed through a compressor and saturation
        # (the mixer's Master Comp and Master Drive pages turn its knobs)
        self.master_bus = MasterBus()
        # The Monomachine tracks' reverb (the mixer's MNM Reverb slot)
        self.m2k_reverb = M2KReverb(self.m2k_client)
        self.init_push()
        if show_startup_screen and self.use_push2_display:
            self.startup_screen = StartupScreen(self._display_process, self.push)
            self.startup_stage("Loading tracks", 0.1)
            self.startup_screen.start()
        self.init_modes(settings)

    def startup_stage(self, text, fraction):
        """Say on the Push how far starting has got (0..1)."""
        if self.startup_screen is not None:
            self.startup_screen.stage(text, fraction)

    def tell_about_update(self, note):
        """Show how an update went, now and on the settings page."""
        if note:
            self.update_note = note
            self.add_display_notification(note)

    def finish_startup(self):
        """Take the display back from the startup screen."""
        if self.startup_screen is not None:
            self.startup_screen.stop()
            self.startup_screen = None


    def init_modes(self, settings):
        self.instrument_selection_mode = InstrumentSelectionMode(
            self, settings=settings
        )

        self.main_controls_mode = MainControlsMode(self, settings=settings)
        self.active_modes.append(self.main_controls_mode)

        self.melodic_mode = MelodicMode(
            self, settings=settings, send_osc_func=self.send_osc
        )
        self.rhythmic_mode = RhythmicMode(self, settings=settings)
        self.slice_notes_mode = SliceNotesMode(self, settings=settings)
        self.clip_selection_mode = ClipSelectionMode(self, settings=settings)

        self.preset_selection_mode = PresetSelectionMode(self, settings=settings)
        
        # Must be initialized after instrument selection mode so it gets info about loaded instruments
        self.midi_cc_mode = MIDICCMode(
            self, settings=settings
        )  
        
        # Must be initialized after instrument selection mode so it gets info about loaded instruments
        self.osc_mode = OSCMode(
            self, settings=settings
        )
        
        self.metro_sequencer_mode = MetroSequencerMode(
            self, settings=settings, send_osc_func=self.send_osc
        ) 
        self.active_modes += [self.instrument_selection_mode, self.osc_mode]
        self.instrument_selection_mode.select_instrument(
            self.instrument_selection_mode.selected_instrument
        )  
        # Pushpin opens on the sequencer (#101)
        self.set_metro_sequencer_mode()
        self.ddrm_tone_selector_mode = DDRMToneSelectorMode(self, settings=settings)
        self.menu_mode = MenuMode(self, settings=settings, send_osc_func=self.send_osc)
        self.engine_selection_mode = EngineSelectionMode(self, settings=settings)
        # MIX: every track's synth level and fader, eight to a page (not active until then)
        self.mixer_mode = MixerMode(self, settings=settings)
        # The name editor the preset browser opens to rename a preset (not active until then)
        self.rename_mode = RenameMode(self, settings=settings)
        # The Wi-Fi menu the About page opens (not active until then)
        self.wifi_mode = WifiMode(self, settings=settings)
        self.settings_mode = SettingsMode(self, settings=settings)
        self.mute_mode = MuteMode(self, settings=settings) 
        overwitch_def = {
            "instrument_name": "Overwitch",
            "instrument_short_name": "Overwitch",
            "midi_channel": 9
            }
        self.external_instruments = [ExternalInstrument(self, 'Overwitch', overwitch_def)]
        
    def get_all_modes(self):
        return [
            getattr(self, element)
            for element in vars(self)
            if isinstance(getattr(self, element), definitions.PyshaMode)
        ]

    def is_mode_active(self, mode):
        return mode in self.active_modes

    def toggle_and_rotate_settings_mode(self):
        if self.is_mode_active(self.settings_mode):
            rotation_finished = self.settings_mode.move_to_next_page()
            if rotation_finished:
                self.active_modes = [
                    mode for mode in self.active_modes if mode != self.settings_mode
                ]
                self.settings_mode.deactivate()
        else:
            self.active_modes.append(self.settings_mode)
            self.settings_mode.activate()

    def toggle_menu_mode(self):
        # print("toggle menu mode")
        previous_mode = self.previously_active_mode_for_xor_group
        # print("modes:",previous_mode)
        # instrument = self.osc_mode.get_current_instrument()
        # instrument.query_slots()
        if self.is_mode_active(self.menu_mode):
            # Deactivate (replace ddrm tone selector mode by midi cc and instrument selection mode)
            new_active_modes = []
            for mode in self.active_modes:
                if mode != self.menu_mode:
                    new_active_modes.append(mode)

            self.active_modes = new_active_modes
            # new_active_modes.append(previous_mode)
            
            self.menu_mode.deactivate()
        else:
            # Activate (replace midi cc and instrument selection mode by ddrm tone selector mode)
            # print(self.active_modes)
            self.previously_active_mode_for_xor_group = self.active_modes[-1]
            
            new_active_modes = []
            for mode in self.active_modes:
                if mode != self.preset_selection_mode:
                    new_active_modes.append(mode)

            new_active_modes.append(self.menu_mode)
            self.active_modes = new_active_modes
            self.preset_selection_mode.deactivate()
            self.menu_mode.activate()

    # TODO: preset sel/trig edit get wonky when switching from one to another
    # One triggering needs to shut down another

    def toggle_engine_selection_mode(self):
        """ADD TRACK: the menu that picks the current track's engine."""
        if self.is_mode_active(self.engine_selection_mode):
            self.active_modes = [m for m in self.active_modes if m != self.engine_selection_mode]
            self.engine_selection_mode.deactivate()
        else:
            if self.is_mode_active(self.menu_mode):
                self.toggle_menu_mode()
            self.active_modes = self.active_modes + [self.engine_selection_mode]
            self.engine_selection_mode.activate()
        self.buttons_need_update = True

    def toggle_mixer_mode(self):
        """MIX: the mixer, over whatever page is showing."""
        if self.is_mode_active(self.mixer_mode):
            self.active_modes = [m for m in self.active_modes if m != self.mixer_mode]
            self.mixer_mode.deactivate()
        else:
            # One overlay at a time over the device pages
            if self.is_mode_active(self.engine_selection_mode):
                self.toggle_engine_selection_mode()
            if self.is_mode_active(self.menu_mode):
                self.toggle_menu_mode()
            self.active_modes = self.active_modes + [self.mixer_mode]
            self.mixer_mode.activate()
        self.buttons_need_update = True

    def toggle_preset_selection_mode(self):
        
        previous_mode = self.previously_active_mode_for_xor_group
        if self.is_mode_active(self.preset_selection_mode):
            # Deactivate (replace ddrm tone selector mode by midi cc and instrument selection mode)
            new_active_modes = []
            for mode in self.active_modes:
                if mode != self.preset_selection_mode:
                    new_active_modes.append(mode)
            new_active_modes.append(self.osc_mode)
            # new_active_modes.append(previous_mode)
            self.active_modes = new_active_modes
            self.preset_selection_mode.deactivate()
            self.metro_sequencer_mode.activate()
            self.osc_mode.activate()
        else:
            # Activate (replace midi cc and instrument selection mode by ddrm tone selector mode)
            # self.previously_active_mode_for_xor_group = self.active_modes[-1]
            new_active_modes = []
            for mode in self.active_modes:
                if mode != self.menu_mode and mode != self.osc_mode:
                    new_active_modes.append(mode)
            new_active_modes.append(self.preset_selection_mode)
            self.active_modes = new_active_modes
            self.menu_mode.deactivate()
            self.osc_mode.deactivate()
            self.metro_sequencer_mode.deactivate()
            self.clip_selection_mode.deactivate()
            self.preset_selection_mode.activate()
            # print(self.active_modes, "active modes")
            
    def toggle_clip_selection_mode(self):
        
        previous_mode = self.previously_active_mode_for_xor_group
        if self.is_mode_active(self.clip_selection_mode):
            # Deactivate (replace ddrm tone selector mode by midi cc and instrument selection mode)
            new_active_modes = []
            for mode in self.active_modes:
                if mode != self.clip_selection_mode:
                    new_active_modes.append(mode)
            new_active_modes.append(self.osc_mode)
            # new_active_modes.append(previous_mode)
            self.active_modes = new_active_modes
            self.clip_selection_mode.deactivate()
            self.metro_sequencer_mode.activate()
            self.osc_mode.activate()
        else:
            # Activate (replace midi cc and instrument selection mode by ddrm tone selector mode)
            # self.previously_active_mode_for_xor_group = self.active_modes[-1]
            new_active_modes = []
            for mode in self.active_modes:
                if mode != self.menu_mode and mode != self.osc_mode:
                    new_active_modes.append(mode)
            new_active_modes.append(self.clip_selection_mode)
            self.active_modes = new_active_modes
            self.menu_mode.deactivate()
            self.osc_mode.deactivate()
            self.preset_selection_mode.deactivate()
            self.metro_sequencer_mode.deactivate()
            self.clip_selection_mode.activate()
            # print(self.active_modes, "active modes")


    def toggle_ddrm_tone_selector_mode(self):
        previous_mode = self.previously_active_mode_for_xor_group
        if self.is_mode_active(self.ddrm_tone_selector_mode):
            # Deactivate (replace ddrm tone selector mode by midi cc and instrument selection mode)
            new_active_modes = []
            for mode in self.active_modes:
                if mode != self.ddrm_tone_selector_mode:
                    new_active_modes.append(mode)
                else:
                    new_active_modes.append(self.instrument_selection_mode)
                    new_active_modes.append(self.osc_mode)
            self.active_modes = new_active_modes
            new_active_modes.append(previous_mode)
            self.ddrm_tone_selector_mode.deactivate()
            self.osc_mode.activate()
            self.instrument_selection_mode.activate()
        else:
            # Activate (replace midi cc and instrument selection mode by ddrm tone selector mode)
            self.previously_active_mode_for_xor_group = self.active_modes[-1]
            new_active_modes = []
            for mode in self.active_modes:
                if mode != self.instrument_selection_mode and mode != self.osc_mode:
                    new_active_modes.append(mode)
                elif mode == self.osc_mode:
                    new_active_modes.append(self.ddrm_tone_selector_mode)
            self.active_modes = new_active_modes
            self.osc_mode.deactivate()
            self.metro_sequencer_mode.deactivate()
            self.instrument_selection_mode.deactivate()
            self.ddrm_tone_selector_mode.activate()

    def set_mode_for_xor_group(self, mode_to_set):
        """This activates the mode_to_set, but makes sure that if any other modes are currently activated
        for the same xor_group, these other modes get deactivated. This also stores a reference to the
        latest active mode for xor_group, so once a mode gets unset, the previously active one can be
        automatically set"""
        if not self.is_mode_active(mode_to_set):
            # First deactivate all existing modes for that xor group
            new_active_modes = []
            for mode in self.active_modes:
                try:
                    if (
                        mode.xor_group is not None
                        and mode.xor_group == mode_to_set.xor_group
                    ):
                        mode.deactivate()
                        self.previously_active_mode_for_xor_group[mode.xor_group] = (
                            mode  # Store last mode that was active for the group
                        )
                    else:
                        new_active_modes.append(mode)
                except:
                    pass
            self.active_modes = new_active_modes

            # Now add the mode to set to the active modes list and activate it
            new_active_modes.append(mode_to_set)
            mode_to_set.activate()

    def unset_mode_for_xor_group(self, mode_to_unset):
        """This deactivates the mode_to_unset and reactivates the previous mode that was active for this xor_group.
        This allows to make sure that one (and onyl one) mode will be always active for a given xor_group.
        """
        if self.is_mode_active(mode_to_unset):

            # Deactivate the mode to unset
            self.active_modes = [
                mode for mode in self.active_modes if mode != mode_to_unset
            ]
            mode_to_unset.deactivate()

            # Activate the previous mode that was activated for the same xor_group. If none listed, activate a default one
            previous_mode = self.previously_active_mode_for_xor_group.get(
                mode_to_unset.xor_group, None
            )
            if previous_mode is not None:
                del self.previously_active_mode_for_xor_group[mode_to_unset.xor_group]
                self.set_mode_for_xor_group(previous_mode)
            else:
                # Enable default
                # TODO: here we hardcoded the default mode for a specific xor_group, I should clean this a little bit in the future...
                if mode_to_unset.xor_group == "pads":
                    self.set_mode_for_xor_group(self.metro_sequencer_mode)

    def toggle_melodic_rhythmic_slice_modes(self):
        if self.is_mode_active(self.metro_sequencer_mode):
            self.set_melodic_mode()
        elif self.is_mode_active(self.melodic_mode):
            self.set_metro_sequencer_mode()
        else:
            # If none of melodic or rhythmic or slice modes were active, enable melodic by default
            self.set_metro_sequencer_mode()

    def set_melodic_mode(self):
        self.set_mode_for_xor_group(self.melodic_mode)

    def set_rhythmic_mode(self):
        self.set_mode_for_xor_group(self.rhythmic_mode)

    def set_slice_notes_mode(self):
        self.set_mode_for_xor_group(self.slice_notes_mode)

    def set_clip_selection_mode(self):
        self.set_mode_for_xor_group(self.clip_selection_mode)

    def set_metro_sequencer_mode(self):
        # pass
        self.set_mode_for_xor_group(self.metro_sequencer_mode)

    def set_mute_mode(self):
        if self.is_mode_active(self.preset_selection_mode):
            self.toggle_preset_selection_mode()
        elif self.is_mode_active(self.clip_selection_mode):
            self.toggle_clip_selection_mode()
        try:
            self.set_mode_for_xor_group(self.mute_mode)
        except Exception as e:
            print(e)

    def set_preset_selection_mode(self):
        self.set_mode_for_xor_group(self.preset_selection_mode)

    def unset_preset_selection_mode(self):
        self.unset_mode_for_xor_group(self.preset_selection_mode)

    def save_current_settings_to_file(self):
        # NOTE: when saving device names, eliminate the last bit with XX:Y numbers as this might vary across runs
        # if different devices are connected
        settings = {
            "midi_in_default_channel": self.midi_in_channel,
            "midi_out_default_channel": self.midi_out_channel,
            "default_midi_in_device_name": (
                self.midi_in.name[:-4] if self.midi_in is not None else None
            ),
            "default_midi_out_device_name": (
                self.midi_out.name[:-4] if self.midi_out is not None else None
            ),
            "default_notes_midi_in_device_name": (
                self.notes_midi_in.name[:-4] if self.notes_midi_in is not None else None
            ),
            "use_push2_display": self.use_push2_display,
            "target_frame_rate": self.target_frame_rate,
        }
        for mode in self.get_all_modes():
            mode_settings = mode.get_settings_to_save()
            if mode_settings:
                settings.update(mode_settings)
        json.dump(settings, open("settings.json", "w"))

    def init_midi_in(self, device_name=None):
        print("Configuring MIDI in to {}...".format(device_name))
        self.available_midi_in_device_names = [
            name
            for name in mido.get_input_names()  # type: ignore[attr-defined]
            if "Ableton Push" not in name
            and "RtMidi" not in name
            and "Through" not in name
        ]
        if device_name is not None:
            try:
                full_name = [
                    name
                    for name in self.available_midi_in_device_names
                    if device_name in name
                ][0]
            except IndexError:
                full_name = None
            if full_name is not None:
                if self.midi_in is not None:
                    self.midi_in.callback = None  # Disable current callback (if any)
                try:
                    self.midi_in = mido.open_input(full_name)  # type: ignore[attr-defined]
                    self.midi_in.callback = self.midi_in_handler
                    print('Receiving MIDI in from "{0}"'.format(full_name))
                except IOError:
                    print(
                        'Could not connect to MIDI input port "{0}"\nAvailable device names:'.format(
                            full_name
                        )
                    )
                    for name in self.available_midi_in_device_names:
                        print(" - {0}".format(name))
            else:
                print("No available device name found for {}".format(device_name))
        else:
            if self.midi_in is not None:
                self.midi_in.callback = None  # Disable current callback (if any)
                self.midi_in.close()
                self.midi_in = None

        if self.midi_in is None:
            print("Not receiving from any MIDI input")

    def init_midi_out(self, device_name=None):
        pass
        # print("Configuring MIDI out to {}...".format(device_name))
        # self.available_midi_out_device_names = [
        #     name
        #     for name in mido.get_output_names()
        #     if "Ableton Push" not in name
        #     and "RtMidi" not in name
        #     and "Through" not in name
        # ]
        # self.available_midi_out_device_names += [
        #     "Pushpin 0",
        #     "Pushpin 1",
        #     "Pushpin 2",
        #     "Pushpin 3",
        #     "Pushpin 4",
        #     "Pushpin 5",
        #     "Pushpin 6",
        #     "Pushpin 7",
        # ]
        # virtual_device_names = [
        #     "Pushpin 0",
        #     "Pushpin 1",
        #     "Pushpin 2",
        #     "Pushpin 3",
        #     "Pushpin 4",
        #     "Pushpin 5",
        #     "Pushpin 6",
        #     "Pushpin 7",
        # ]
        # if device_name is not None:
        #     try:
        #         full_name = [
        #             name
        #             for name in self.available_midi_out_device_names
        #             if device_name in name
        #         ][0]
        #     except IndexError:
        #         full_name = None
        #     if full_name is not None:
        #         try:
        #             if full_name in virtual_device_names:
        #                 self.midi_out = mido.open_output(full_name, virtual=True)
        #             else:
        #                 self.midi_out = mido.open_output(full_name)
        #             print('Will send MIDI to "{0}"'.format(full_name))
        #         except IOError:
        #             print(
        #                 'Could not connect to MIDI output port "{0}"\nAvailable device names:'.format(
        #                     full_name
        #                 )
        #             )
        #             for name in self.available_midi_out_device_names:
        #                 print(" - {0}".format(name))
        #     else:
        #         print("No available device name found for {}".format(device_name))
        # else:
        #     if self.midi_out is not None:
        #         self.midi_out.close()
        #         self.midi_out = None

        # if self.midi_out is None:
        #     print("Won't send MIDI to any device")

    def init_notes_midi_in(self, device_name=None):
        print("Configuring notes MIDI in to {}...".format(device_name))
        self.available_midi_in_device_names = [
            name
            for name in mido.get_input_names()  # type: ignore[attr-defined]
            if "Ableton Push" not in name
            and "RtMidi" not in name
            and "Through" not in name
        ]

        if device_name is not None:
            try:
                full_name = [
                    name
                    for name in self.available_midi_in_device_names
                    if device_name in name
                ][0]
            except IndexError:
                full_name = None
            if full_name is not None:
                if self.notes_midi_in is not None:
                    self.notes_midi_in.callback = (
                        None  # Disable current callback (if any)
                    )
                try:
                    self.notes_midi_in = mido.open_input(full_name)  # type: ignore[attr-defined]
                    self.notes_midi_in.callback = self.notes_midi_in_handler
                    print('Receiving notes MIDI in from "{0}"'.format(full_name))
                except IOError:
                    print(
                        'Could not connect to notes MIDI input port "{0}"\nAvailable device names:'.format(
                            full_name
                        )
                    )
                    for name in self.available_midi_in_device_names:
                        print(" - {0}".format(name))
            else:
                print("No available device name found for {}".format(device_name))
        else:
            if self.notes_midi_in is not None:
                self.notes_midi_in.callback = None  # Disable current callback (if any)
                self.notes_midi_in.close()
                self.notes_midi_in = None

        if self.notes_midi_in is None:
            print("Could not configures notes MIDI input")

    def set_midi_in_channel(self, channel, wrap=False):
        self.midi_in_channel = channel
        if self.midi_in_channel < -1:  # Use "-1" for "all channels"
            self.midi_in_channel = -1 if not wrap else 15
        elif self.midi_in_channel > 15:
            self.midi_in_channel = 15 if not wrap else -1

    def set_midi_out_channel(self, channel, wrap=False):
        # We use channel -1 for the "instrument setting" in which midi channel is taken from currently selected instrument
        self.midi_out_channel = channel
        if self.midi_out_channel < -1:
            self.midi_out_channel = -1 if not wrap else 15
        elif self.midi_out_channel > 15:
            self.midi_out_channel = 15 if not wrap else -1

    def set_osc_in_port(self, port, wrap=False):
        # We use channel -1 for the "instrument setting" in which midi channel is taken from currently selected instrument
        self.osc_in_port = port
        if self.osc_in_port < 1030:
            self.osc_in_port = -1 if not wrap else 10
        elif self.osc_in_port > 1038:
            self.osc_in_port = 15 if not wrap else -1

    def set_midi_in_device_by_index(self, device_idx):
        if device_idx >= 0 and device_idx < len(self.available_midi_in_device_names):
            self.init_midi_in(self.available_midi_in_device_names[device_idx])
        else:
            self.init_midi_in(None)

    def set_midi_out_device_by_index(self, device_idx):
        if device_idx >= 0 and device_idx < len(self.available_midi_out_device_names):
            self.init_midi_out(self.available_midi_out_device_names[device_idx])
        else:
            self.init_midi_out(None)

    def set_notes_midi_in_device_by_index(self, device_idx):
        if device_idx >= 0 and device_idx < len(self.available_midi_in_device_names):
            self.init_notes_midi_in(self.available_midi_in_device_names[device_idx])
        else:
            self.init_notes_midi_in(None)

    def send_midi(self, msg, use_original_msg_channel=False):
        # Unless we specifically say we want to use the original msg mnidi channel, set it to global midi out channel or to the channel of the current instrument
        if not use_original_msg_channel and hasattr(msg, "channel"):
            midi_out_channel = self.midi_out_channel
            if self.midi_out_channel == -1:
                # Send the message to the midi channel of the currently selected instrument (or to instrument 1 if selected instrument has no midi channel information)
                instrument_midi_channel = (
                    self.instrument_selection_mode.get_current_instrument_info()[
                        "midi_channel"
                    ]
                )
                if instrument_midi_channel == -1:
                    midi_out_channel = 0
                else:
                    midi_out_channel = (
                        instrument_midi_channel - 1
                    )  # msg.channel is 0-indexed
            msg = msg.copy(channel=midi_out_channel)

        if self.midi_out is not None:
            self.midi_out.send(msg)

    def send_osc(self, address, value, instrument_short_name=None):
        # print(
        #     instrument_short_name,
        #     self.instrument_selection_mode.get_current_instrument_short_name(),
        #     "SEND OSC",
        # )
        # print("App.py send_osc", address, value, instrument_short_name)
        try:
            if instrument_short_name is None:
                # This is for wiggling knobs
                instrument_short_name = self.instrument_selection_mode.get_current_instrument_short_name()
            # The instrument picks the client: its active engine's, or Surge's
            # for patch commands
            self.instruments[instrument_short_name].send_message(address, value)
        except Exception as e:
            print("Exception in app.py send_osc")
            traceback.print_exc()

    def send_osc_multi(self, commands, instrument_short_name=None):
        for command in commands:
            address, val = command
            self.send_osc(address, val, instrument_short_name)

    def midi_in_handler(self, msg):
        # if msg.type != 'clock':
        #     print(msg.type)
        
        # TODO: Does this work without midi in? I think it should
        # TODO: I think we need to reset the seq playhead_track on start or maybe stop
        # so that the clocks line up proper
        if msg.type == "stop":
            self.metro_sequencer_mode.sequencer_is_playing = False
            for (instrument_short_name) in self.metro_sequencer_mode.get_all_distinct_instrument_short_names_helper():
                sequencer = self.metro_sequencer_mode.instrument_sequencers[instrument_short_name]
                # sequencer.reschedule_playhead_track()
        
        if msg.type == "start" or msg.type == "continue":
            self.metro_sequencer_mode.sequencer_is_playing = True
            # self.metro_sequencer_mode.reschedule_playhead_tracks()
        
        if msg.type == "songpos" or msg.type == "stop":
            # self.metro_sequencer_mode.sequencer_is_playing = False
            for (instrument_short_name) in self.metro_sequencer_mode.get_all_distinct_instrument_short_names_helper():
                
                try:
                    sequencer = self.metro_sequencer_mode.instrument_sequencers[instrument_short_name]
                    sequencer.reset_index()
                    sequencer.scale_count = 0
                    sequencer.next_step_index = 0
                except Exception as e:
                    print(e)
                try:
                    self.global_timeline.reset()
                except Exception as e:
                    print(e)
            # shouldn't this be just update_pads
            self.metro_sequencer_mode.update_pads_to_seq_state()
                
        if hasattr(msg, "channel"):
            instrument = next(
                (
                    item
                    for item in self.instrument_selection_mode.instruments_info
                    if item["midi_channel"] == msg.channel
                ),
                None,
            )
            if instrument:
                instance = self.instruments.get(instrument["instrument_short_name"], None)
                if instance is not None and instance.midi_in_device:
                    instance.midi_in_device.send(msg)
            # This will rule out sysex and other "strange" messages that don't have channel info
            # if (
            #     self.midi_in_channel == -1 or msg.channel == self.midi_in_channel
            # ):  # If midi input channel is set to -1 (all) or a specific channel

            #     skip_message = False
            #     if msg.type == "aftertouch":
            #         now = time.time()
            #         if (abs(self.last_cp_value_recevied - msg.value) > 10) and (
            #             now - self.last_cp_value_recevied_time < 0.5
            #         ):
            #             skip_message = True
            #         else:
            #             self.last_cp_value_recevied = msg.value
            #         self.last_cp_value_recevied_time = time.time()

            #     if not skip_message:
            #         # Forward message to the main MIDI out
            #         self.send_midi(msg)

            #         # Forward the midi message to the active modes
            #         for mode in self.active_modes:
            #             mode.on_midi_in(msg, source=self.midi_in.name)

    def notes_midi_in_handler(self, msg):
        # Check if message is note on or off and check if the MIDI channel is the one assigned to the currently selected instrument
        # Then, send message to the melodic/rhythmic active modes so the notes are shown in pads/keys
        if msg.type == "note_on" or msg.type == "note_off":
            instrument_midi_channel = (
                self.instrument_selection_mode.get_current_instrument_info()[
                    "midi_channel"
                ]
            )
            if msg.channel == instrument_midi_channel - 1:  # msg.channel is 0-indexed
                for mode in self.active_modes:
                    if mode == self.melodic_mode or mode == self.rhythmic_mode:
                        mode.on_midi_in(msg, source=self.notes_midi_in.name)


    def add_display_notification(self, text):
        self.notification_text = text
        self.notification_time = time.time()

    async def init_jack_server(self):

        argv = iter(sys.argv)
        # By default, use script name without extension as client name:
        defaultclientname = os.path.splitext(os.path.basename(next(argv)))[0]
        clientname = next(argv, defaultclientname)
        servername = next(argv, None)

        client = jack.Client(clientname, servername=servername)
        client.blocksize = 512
        if client.status.server_started:
            print("JACK server started")
        if client.status.name_not_unique:
            print(f"unique name {client.name!r} assigned")

        @client.set_process_callback
        def process(frames):
            assert len(client.inports) == len(client.outports)
            assert frames == client.blocksize
            for i, o in zip(client.inports, client.outports):
                o.get_buffer()[:] = i.get_buffer()  # type: ignore[attr-defined]

        @client.set_shutdown_callback
        def shutdown(status, reason):
            print("JACK shutdown!")
            print("status:", status)
            print("reason:", reason)
            # event.set()

        client.activate()
        # # create two port pairs
        # for number in 1, 2:
        #     client.inports.register(f"input_{number}")
        #     client.outports.register(f"output_{number}")

        # with client:
        #     # When entering this with-statement, client.activate() is called.
        #     # This tells the JACK server that we are ready to roll.
        #     # Our process() callback will start running now.

        #     # Connect the ports.  You can't do this before the client is activated,
        #     # because we can't make connections to clients that aren't running.
        #     # Note the confusing (but necessary) orientation of the driver backend
        #     # ports: playback ports are "input" to the backend, and capture ports
        #     # are "output" from it.

        #     capture = client.get_ports(is_physical=True, is_output=True)
        #     if not capture:
        #         raise RuntimeError("No physical capture ports")

        #     for src, dest in zip(capture, client.inports):
        #         client.connect(src, dest)

        #     playback = client.get_ports(is_physical=True, is_input=True)
        #     if not playback:
        #         raise RuntimeError("No physical playback ports")

        #     for src, dest in zip(client.outports, playback):
        #         client.connect(src, dest)

        #     print("Press Ctrl+C to stop")
        #     try:
        #         event.wait()
        #     except KeyboardInterrupt:
        #         print("\nInterrupted by user")

        # When the above with-statement is left (either because the end of the
        # code block is reached, or because an exception was raised inside),
        # client.deactivate() and client.close() are called automatically.

    def init_push(self):
        print("Configuring Push...")
        self.push = push2_python.Push2()
        if platform.system() == "Linux":
            # When this app runs in Linux is because it is running on the Raspberrypi
            #  I've overved problems trying to reconnect many times withotu success on the Raspberrypi, resulting in
            # "ALSA lib seq_hw.c:466:(snd_seq_hw_open) open /dev/snd/seq failed: Cannot allocate memory" issues.
            # A work around is make the reconnection time bigger, but a better solution should probably be found.
            self.push.set_push2_reconnect_call_interval(2)
        self.button_lights = ButtonLights(self.push.buttons)
        # Late plug-in, unplug and replug: handled on the main loop
        self.push_connection = PushConnection(
            self.push, self.on_midi_push_connection_established
        )
            
        # for y in range(0, 8):
        #     for x in range(0, 8):
        #         self.push.pads.set_pad_color((x, y), color=definitions.OFF_BTN_COLOR)

    def update_push2_pads(self):
        for mode in self.active_modes:
            mode.update_pads()

    def update_menu_lights(self):
        """While a menu that takes every button is on top (it has ``lit()``), light
        only the ones it can use right now."""
        menu = self.active_modes[-1] if self.active_modes else None
        if hasattr(menu, "lit"):
            self.button_lights.show_only(menu.lit(), keep=menu.KEEP_LIGHTS)
        else:
            self.button_lights.show_all()

    def update_push2_buttons(self):
        for mode in self.active_modes:
            mode.update_buttons()

    def update_push2_display(self):
        if not self.use_push2_display:
            return

        w, h = (
            push2_python.constants.DISPLAY_LINE_PIXELS,
            push2_python.constants.DISPLAY_N_LINES,
        )

        # Collect draw commands via a RecordingContext — no real Cairo rendering
        # happens here, only font-metric shadow calls (microseconds of GIL time).
        recording = RecordingContext()
        for mode in self.active_modes:
            mode.update_display(recording, w, h)
        # Metro sequencer sub-menus always draw on top of other modes.
        self.metro_sequencer_mode.update_display(recording, w, h)

        if self.notification_text is not None:
            time_since_notification_started = time.time() - self.notification_time
            if time_since_notification_started < definitions.NOTIFICATION_TIME:
                show_notification(
                    recording,
                    self.notification_text,
                    opacity=1
                    - time_since_notification_started
                    / definitions.NOTIFICATION_TIME,
                )
            else:
                self.notification_text = None

        # Hand the command list to the subprocess for rendering.  Non-blocking:
        # if the worker is still busy with the previous frame, this is dropped.
        self._display_process.submit(recording.commands)

        # Pick up the latest rendered frame (may be one iteration behind — fine
        # for a display).  USB I/O in display_frame() releases the GIL, so this
        # does not block the isobar clock thread.
        frame = self._display_process.get_frame()
        if frame is not None:
            self.push.display.display_frame(
                frame, input_format=push2_python.constants.FRAME_FORMAT_RGB565
            )

    def check_for_delayed_actions(self):
        # Open the Push's MIDI ports if they're closed, and set the Push up
        # once it has been heard from (also after a late plug-in or a replug)
        self.push_connection.poll()

        # Call dalyed actions in active modes
        for mode in self.active_modes:
            mode.check_for_delayed_actions()

        if self.pads_need_update:
            self.update_push2_pads()
            self.pads_need_update = False

        if self.buttons_need_update:
            self.update_push2_buttons()
            self.buttons_need_update = False

        self.update_menu_lights()

        if self.timeline_needs_reset:
            self.timeline_needs_reset = False
            try:
                self.global_timeline.reset()
            except Exception as e:
                logger.warning("timeline reset failed: %s", e)

        # Refresh sequencer param snapshots so the MIDI clock thread can read
        # up-to-date UI state without touching mode objects directly.
        self.metro_sequencer_mode.refresh_sequencer_params()

        # mono2k tracks' sounds, saved into their slots when they change
        try:
            self.preset_selection_mode.autosave_m2k()
        except Exception as e:
            logger.warning("mono2k autosave failed: %s", e)

        # The SCALE page, saved when it changes
        try:
            self.metro_sequencer_mode.autosave_scale_state()
        except Exception as e:
            logger.warning("SCALE page autosave failed: %s", e)

    async def queue_tasks(self):
        # Take tasks off the front one at a time. Removing from the list while a
        # for loop walked it skipped every other task (they waited a frame), and
        # other threads append to it meanwhile.
        while self.queue:
            task = self.queue.pop(0)
            if task:
                t = asyncio.create_task(task)
                self.tasks.add(t)
                t.add_done_callback(self.tasks.discard)


    async def run_loop(self):
        print("Loading State ...")
        self.metro_sequencer_mode.load_state()
        self.preset_selection_mode.init_surge_preset_state()
        # Tracks playing mono2k: their current slot's saved sound
        self.preset_selection_mode.restore_m2k_slots()
        
        for idx, instrument_shortname in enumerate(self.instruments):
            instrument = self.instruments[instrument_shortname]
                
            self.queue.append(self.preset_selection_mode.load_init_state(instrument_shortname=instrument_shortname))
            # instrument.update_current_devices()


        # self.osc_mode.load_state()
        
        print("Pysha is running...")
        self.finish_startup()
        self.tell_about_update(updater.take_note())      # undone, that is
        asyncio.get_running_loop().call_later(
            UPDATE_TRIAL, lambda: self.tell_about_update(updater.mark_started()))
        while True:
            before_draw_time = time.time()

            # Draw ui
            self.update_push2_display()

            # Frame rate measurement
            now = time.time()
            self.current_frame_rate_measurement += 1
            if time.time() - self.current_frame_rate_measurement_second > 1.0:
                self.actual_frame_rate = self.current_frame_rate_measurement
                self.current_frame_rate_measurement = 0
                self.current_frame_rate_measurement_second = now
                # Uncomment to display FPS in terminal
                # print('{0} fps'.format(self.actual_frame_rate))

            # Check if any delayed actions need to be applied
            self.check_for_delayed_actions()

            # Schedule tasks from queue
            await self.queue_tasks()

            after_draw_time = time.time()

            # Calculate sleep time to aproximate the target frame rate
            sleep_time = (1.0 / (self.target_frame_rate or 30)) - (
                after_draw_time - before_draw_time
            )

            if sleep_time > 0:
                await asyncio.sleep(sleep_time)
            else:
                await asyncio.sleep(0)

    def on_midi_push_connection_established(self):
        # Do initial configuration of Push
        print("Doing initial Push config...")

        # Force configure MIDI out (in case it wasn't...)
        self.push.configure_midi_out()

        # Configure custom color palette
        self.push.color_palette = {}
        for count, color_name in enumerate(definitions.COLORS_NAMES):
            self.push.set_color_palette_entry(
                count,
                [color_name, color_name],
                rgb=definitions.get_color_rgb_float(color_name),
                allow_overwrite=True,
            )
        self.push.reapply_color_palette()

        # Initialize all buttons to black, initialize all pads to off
        self.push.buttons.set_all_buttons_color(color=definitions.BLACK)
        self.push.pads.set_all_pads_to_color(color=definitions.BLACK)

        # Iterate over modes and (re-)activate them
        for mode in self.active_modes:
            mode.activate()

        # Update buttons and pads (just in case something was missing!)
        self.update_push2_buttons()
        self.update_push2_pads()
        self.button_lights.forget_shown()

    async def get_pipewire_config(self):
        try:
            proc = await asyncio.create_subprocess_shell(
                f"pw-dump -N",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await proc.communicate()

            if stdout:
                self.pipewire = json.loads(stdout.decode().strip())
            if stderr:
                print(stderr)
        except Exception as e:
            traceback.print_exc()
            print("Waiting 2 seconds for device to become available and trying again...")
            await asyncio.sleep(2)
            await self.get_pipewire_config()



    
    async def start_master_bus(self):
        """Start the master bus and wait for it to show up in PipeWire.

        Only call this once every Surge has opened its audio devices: Surge takes
        the first JACK client by name, and with the bus running that can be the
        bus. Surge then isn't linked to the hardware, and routing its track fails
        (the same trap as mono2k's, see M2KEngine.start_late)."""
        await self.master_bus.start()
        for _ in range(MASTER_BUS_TIMEOUT):
            if not self.master_bus.starting:
                break
            await self.get_pipewire_config()
            if self.master_bus.find_ports(self.pipewire, quiet=True):
                break
            await asyncio.sleep(1)

    async def configure_track_audio(self, name):
        """Route a track's engines. A track that can't be routed is logged and
        left as it is: it must not stop the rest of the app from starting."""
        try:
            await self.instruments[name].configure_pipewire()
        except Exception:
            logger.exception("Could not route %s's audio", name)

    async def start_pd_node(self, file_index = 8):
        self.pd_process = await spawn_logged(
            f"puredata-{file_index}",
            *puredata_args(128, f"./puredata_nodes/passthrough_{file_index}.pd"),
        )
        
        self.puredata_process_id = self.pd_process.pid
        
    def get_volume_client(self) -> Any:
        if self.pipewire is None:
            return None
        for item in self.pipewire:
            if item["type"] == "PipeWire:Interface:Client":
                # print(item.get("info", {}).get("props", {}).get("application.process.id",None), self.puredata_process_id)
                try:
                    id = item.get("info", {}).get("props", {}).get("application.process.id",None)
                    if id == self.puredata_process_id:
                        self.volume_client = item
                        self.puredata_client_id = self.volume_client.get("id", None)
                except:
                    pass
        
        return self.volume_client


    def get_volume_node(self) -> Any:
        if self.pipewire is None:
            return None
        for node in self.pipewire:
            if node["type"] == "PipeWire:Interface:Node":
                try:
                    id = node.get("info", {}).get("props", {}).get("client.id",None)
                    if id == self.puredata_client_id:
                        self.volume_node = node
                except:
                    pass
        return self.volume_node
        
        
    async def disconnect_links_from_volume_node(self) -> None:
        # init_links = [link for link in self.pipewire if link['type'] == 'PipeWire:Interface:Link' and link['info']['output-node-id'] == self.volume_node['id']]
        if self.pipewire is None:
            return
        link_list = []
        for link in self.pipewire:
            if link['type'] == 'PipeWire:Interface:Link':
                # print(link['info']['output-node-id'], "  ", link['info']['input-node-id'], "  ", self.volume_node['id'], )
                if link['info']['output-node-id'] == self.volume_node['id'] or link['info']['input-node-id'] == self.volume_node['id']:
                    link_list.append(link)
        for link in link_list:
            await disconnectPipewireLink(link['id'])
    
        # print("disconnected __________")
    
    def m2k_client(self):
        """The MIDI client of the first track that can play mono2k, or None."""
        for instrument in getattr(self, "instruments", {}).values():
            voice = instrument.voices.get(MONO2K_ENGINE)
            if voice is not None:
                return voice.osc.get("client")
        return None

    def set_main_volumes(self, *args):
        # The MNM Reverb doesn't pass the volume node the tracks' gains are on
        reverb = getattr(self, "m2k_reverb", None)
        if reverb is not None:
            reverb.set_master_gain(fader_to_gain(self.master_volume))
        # TODO: need to make a client for all them nodes
        # This is done in instrument, just copy
        for idx, instrument in enumerate(self.instruments):
            left_channel_idx = idx * 2
            right_channel_idx = left_channel_idx + 1
            # Value only from left because we want to have it center
            volume_value = fader_to_gain(self.volumes[left_channel_idx]) * fader_to_gain(self.master_volume)
            self.volume_node_osc_client.send_message(f"/vol_{left_channel_idx}", float(volume_value))
            self.volume_node_osc_client.send_message(f"/vol_{right_channel_idx}", float(volume_value))

    def adjust_track_volume(self, instrument: Any, increment: int) -> None:
        """Move a track's post-synth fader by ``increment`` encoder clicks (the
        Swing encoder), and show its post-fader volume in its box."""
        index = instrument.osc_in_port % 10
        self.adjust_track_volume_at(index, increment)
        self.show_volume_readout(index, f"Post-Fader: {round(self.volumes[index * 2] * 100)}")

    def show_volume_readout(self, track_index: int, text: str) -> None:
        """Show ``text`` in place of the track's box label at the bottom of the
        display while its volume is being turned (see current_volume_readout)."""
        self.volume_readout = (track_index, text, time.time() + definitions.VOLUME_READOUT_AFTER_TURN)

    def current_volume_readout(self) -> tuple[int, str] | None:
        """(track index, text) while a volume is being turned: its encoder is
        touched, or it was let go of / last turned only just now."""
        readout = self.volume_readout
        if not isinstance(readout, tuple):
            return None
        index, text, until = readout
        if self.volume_encoders_touched or time.time() < until:
            return index, text
        return None

    def note_volume_encoder_touch(self, encoder_name: str, touched: bool) -> None:
        """Keep the volume readout up while the Swing or Master encoder is
        touched, and for a moment after it's let go of."""
        if encoder_name not in (push2_python.constants.ENCODER_SWING_ENCODER,
                                push2_python.constants.ENCODER_MASTER_ENCODER):
            return
        if touched:
            self.volume_encoders_touched = self.volume_encoders_touched | {encoder_name}
            return
        self.volume_encoders_touched = self.volume_encoders_touched - {encoder_name}
        if isinstance(self.volume_readout, tuple) and not self.volume_encoders_touched:
            index, text, _ = self.volume_readout
            self.volume_readout = (index, text, time.time() + definitions.VOLUME_READOUT_AFTER_RELEASE)

    def adjust_track_volume_at(self, track_index: int, increment: int) -> None:
        """Move the fader of track ``track_index`` (0..7) by ``increment`` encoder clicks."""
        position = step_fader(self.volumes[track_index * 2], increment)
        self.volumes[track_index * 2] = position
        self.volumes[track_index * 2 + 1] = position
        self.set_main_volumes()

    def adjust_master_volume(self, increment: int) -> None:
        """Move the master fader, which scales every track, by ``increment`` clicks."""
        self.master_volume = step_fader(self.master_volume, increment)
        self.set_main_volumes()
        self.add_display_notification(f"Master volume: {round(self.master_volume * 100)}")

    def note_shift(self, name: str, pressed: bool) -> None:
        """Keep track of Shift for Shift + encoder combinations."""
        if name != push2_python.constants.BUTTON_SHIFT:
            return
        self.shift_held = pressed
        if pressed:
            self.shift_combo_used = False
        
  

# Bind push action handlers with class methods
@push2_python.on_encoder_rotated()
def on_encoder_rotated(_, encoder_name, increment):
    try:
        for mode in app.active_modes[::-1]:
            action_performed = mode.on_encoder_rotated(encoder_name, increment)
            if action_performed:
                break  # If mode took action, stop event propagation
    except NameError as e:
        print("Error:  {}".format(str(e)))
        traceback.print_exc()


@push2_python.on_encoder_touched()
def on_encoder_touched(_, encoder_name):
    try:
        app.note_volume_encoder_touch(encoder_name, True)
        for mode in app.active_modes[::-1]:
            action_performed = mode.on_encoder_touched(encoder_name)
            if action_performed:
                break  # If mode took action, stop event propagation
    except NameError as e:
        print("Error:  {}".format(str(e)))
        traceback.print_exc()


@push2_python.on_encoder_released()
def on_encoder_released(_, encoder_name):
    try:
        app.note_volume_encoder_touch(encoder_name, False)
        for mode in app.active_modes[::-1]:
            action_performed = mode.on_encoder_released(encoder_name)
            if action_performed:
                break  # If mode took action, stop event propagation
    except NameError as e:
        print("Error:  {}".format(str(e)))
        traceback.print_exc()


@push2_python.on_pad_pressed()
def on_pad_pressed(_, pad_n, pad_ij, velocity):
    try:
        for mode in app.active_modes[::-1]:
            action_performed = mode.on_pad_pressed(pad_n, pad_ij, velocity)
            if action_performed:
                break  # If mode took action, stop event propagation
    except NameError as e:
        print("Error:  {}".format(str(e)))
        traceback.print_exc()


@push2_python.on_pad_released()
def on_pad_released(_, pad_n, pad_ij, velocity):
    try:
        for mode in app.active_modes[::-1]:
            action_performed = mode.on_pad_released(pad_n, pad_ij, velocity)
            if action_performed:
                break  # If mode took action, stop event propagation
    except NameError as e:
        print("Error:  {}".format(str(e)))
        traceback.print_exc()


@push2_python.on_pad_aftertouch()
def on_pad_aftertouch(_, pad_n, pad_ij, velocity):
    try:
        for mode in app.active_modes[::-1]:
            action_performed = mode.on_pad_aftertouch(pad_n, pad_ij, velocity)
            if action_performed:
                break  # If mode took action, stop event propagation
    except NameError as e:
        print("Error:  {}".format(str(e)))
        traceback.print_exc()


@push2_python.on_button_pressed()
def on_button_pressed(_, name):
    try:
        app.note_shift(name, True)
        for mode in app.active_modes[::-1]:
            action_performed = mode.on_button_pressed(name)
            if action_performed:
                break  # If mode took action, stop event propagation
    except NameError as e:
        print("Error:  {}".format(str(e)))
        traceback.print_exc()


@push2_python.on_button_released()
def on_button_released(_, name):
    try:
        for mode in app.active_modes[::-1]:
            action_performed = mode.on_button_released(name)
            if action_performed:
                break  # If mode took action, stop event propagation
        # After the modes: a Shift release can still see whether Shift was used
        app.note_shift(name, False)
    except NameError as e:
        print("Error:  {}".format(str(e)))
        traceback.print_exc()


@push2_python.on_touchstrip()
def on_touchstrip(_, value):
    try:
        for mode in app.active_modes[::-1]:
            action_performed = mode.on_touchstrip(value)
            if action_performed:
                break  # If mode took action, stop event propagation
    except NameError as e:
        print("Error:  {}".format(str(e)))
        traceback.print_exc()


@push2_python.on_sustain_pedal()
def on_sustain_pedal(_, sustain_on):
    try:
        for mode in app.active_modes[::-1]:
            action_performed = mode.on_sustain_pedal(sustain_on)
            if action_performed:
                break  # If mode took action, stop event propagation
    except NameError as e:
        print("Error:  {}".format(str(e)))
        traceback.print_exc()


midi_connected_received_before_app = False


@push2_python.on_midi_connected()
def on_midi_connected(_):
    # push2_python calls this on its MIDI input thread: hand the setup to the
    # main loop instead of drawing pads/buttons from here
    try:
        app.push_connection.notify_connected()
    except NameError as e:
        global midi_connected_received_before_app
        midi_connected_received_before_app = True
        # print("Error:  {}".format(str(e)))
        # traceback.print_exc()

async def main():
    # ow = await asyncio.create_subprocess_exec("overwitch-cli","-l", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    # stdout, stderr = await ow.communicate()
    # overwitch_devices = []
    
    # for dev in stdout.splitlines():
    #     """
    #     String Template:
    #     0: Analog Heat (ID 1935:000a) at bus 001, address 002
    #     """
    #     # TODO: this splitline will be key to state recall of overwitch connections
    #     m = re.search(r'(?P<device_number>\d+):\s(?P<device_name>[^\(]+)\(ID (?P<device_id>\d+:[^\)]+)\) at bus (?P<device_bus>\d+), address (?P<device_address>\d+)', dev)
        
    #     overwitch_devices.append({'idx': m.group('device_number'), 'name': m.group('device_name')})
    #     print(overwitch_devices)
    # Initialise OSC sockets
    loop = asyncio.get_event_loop()

    app.startup_stage("Starting the synths", 0.3)
    await app.start_pd_node()
    for index, instrument in enumerate(app.instruments):
        await app.instruments[instrument].start(loop)
        # await app.instruments[instrument].engine.start_pd_node()

    # for instrument in app.external_instruments:
    #     await instrument.start(loop)
        
    # mono2k after the Surges have picked their audio devices (M2KEngine.start_late)
    await asyncio.sleep(3)
    for instrument in app.instruments:
        await app.instruments[instrument].start_late_engines()
    # And the master bus, for the same reason
    await app.start_master_bus()

    print("Initialising Pipewire support...")
    app.startup_stage("Connecting audio", 0.6)
    await asyncio.sleep(2)
    await app.get_pipewire_config()
    
    app.master_bus.find_ports(app.pipewire)
    app.get_volume_client()
    app.get_volume_node()
    await app.disconnect_links_from_volume_node()
    app.set_main_volumes()
    
    #Querry controls to update initial state

    for index, instrument in enumerate(app.instruments):
        app.startup_stage(
            f"Connecting track {index + 1} of {len(app.instruments)}",
            0.65 + 0.3 * index / len(app.instruments),
        )
        # IDK why the fuck but after switch to JACK
        # The config_pw call makes surge-xt instances crash
        # Every engine the track can play (Surge, and mono2k when built)
        await app.configure_track_audio(instrument)
        
        app.queue.append(app.instruments[instrument].init_devices_sync())
        # The clock goes to each Surge port, as before
        app.global_timeline.add_output_device(app.instruments[instrument].surge_midi_out_device)
    await route_m2k_return(app)
    app.m2k_reverb.send_all()
    # ...and to one mono2k port: m2k-jack's tempo (after the routing, which may drop a mono2k voice)
    m2k_clock = mono2k_clock_port(app.instruments)
    if m2k_clock is not None:
        m2k_clock.send_clock = True
        app.global_timeline.add_output_device(m2k_clock)
    for instrument in app.external_instruments:
        await instrument.engine.configure_pipewire()
    app.startup_stage("Loading sounds", 0.95)
    while True:
        await app.run_loop()


# Run app main loop
if __name__ == "__main__":
    # systemd stops the service with SIGTERM: exit through the same path as Ctrl-C
    shutdown.install_sigterm_handler()
    # The sequencer clock thread gets the GIL within ~1 ms of waking, not 5 ms
    tune_interpreter_for_timing()
    try:
        if first_boot_pending():
            run_first_boot(DisplayProcess, push2_python.Push2)
        app = PyshaApp(show_startup_screen=True)
        if midi_connected_received_before_app:
            # App received the "on_midi_connected" call before it was initialized. Do it now!
            print("Missed MIDI initialization call, doing it now...")
            app.on_midi_push_connection_established()

        asyncio.run(main())
    except Exception:
        # Say why, then really exit, so that systemd starts the app again.
        # push2_python's timer thread otherwise keeps the process alive: lit
        # pads, a blank display, and nothing that answers.
        traceback.print_exc()
        shutdown.exit_after_crash()
    except KeyboardInterrupt:
        print("Exiting Pysha...")
        # Keep each track's sequence (in the clip it's on) and the SCALE page
        if "app" in globals():
            shutdown.save_on_exit(app)
            app.master_bus.stop()
        try:
            app.finish_startup()
            app._display_process.stop()
            app.push.f_stop.set()
            app.osc_mode.close_transports()
    
            # cancel all tasks in the event loop    
            tasks = asyncio.all_tasks()
            for task in tasks:
                try:
                    task.cancel()
                except:
                    pass
        except:
            pass
        
        