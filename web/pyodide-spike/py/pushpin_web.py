"""Pushpin in the browser: the real PyshaApp and modes, with the page as hardware.

Runs in Pyodide, after the stand-ins in shims/ (push2_python, cairo, mido,
isobar, pythonosc, ...) are on sys.path ahead of everything else. What changes
compared with ``python app.py`` on the Pi:

  * Display: PyshaApp.update_push2_display still records each frame with
    RecordingContext; the "display process" here hands the recorded commands
    to the page (``pushpin_bridge.draw``), which replays them on a canvas and
    sends that to the Push over WebUSB.
  * Clock: sequencer/scheduler.py's Scheduler, without its thread.
    ``BrowserScheduler.pump()`` runs what's due (Scheduler.run_due) from an
    asyncio task every 5 ms.
  * Synths: mono2k, as m2k.wasm (engines/m2k/m2k_wasm.c) in the page's
    AudioWorklet. Each track starts on mono2k; its MIDI port ("Pushpin N m2k")
    goes to the page (``pushpin_bridge.synth_midi``), which plays it on that
    track. No Surge XT: its OSC goes to the page's log and is answered as Surge
    would (the pythonosc stand-in's echo), so its device pages keep their values.
  * Push input: the page calls ``event(action, *args)`` with push2_python's
    action names; app.py's handlers run as they do on the Pi.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
import traceback

import pushpin_bridge  # noqa: F401  (registered by the page; fail early if it isn't)
import pythonosc
import sequencer.scheduler as scheduler_module

logger = logging.getLogger("pushpin_web")


class BrowserScheduler(scheduler_module.Scheduler):
    """Pushpin's Scheduler with no thread: pump() runs everything that's due."""

    class _NoThread:
        def join(self, timeout=None):
            pass

    def _start_thread(self) -> None:
        with self._cond:
            if self.running:
                return
            self._generation += 1
            if not self.external:
                self._anchor = (self._now() + scheduler_module.START_DELAY_SECONDS, self._pos)
            self._thread = self._NoThread()  # "running"

    def pump(self, limit: int = 2000) -> int:
        """Run what's due now; how many things ran (bounded, so a stall can't hang the page)."""
        ran = 0
        while self.running and ran < limit and self.run_due() == 0.0:
            ran += 1
        return ran


class BrowserDisplayProcess:
    """In place of user_interface.display_process.DisplayProcess: frames go to the page."""

    def start(self):
        pass

    def stop(self):
        pass

    def submit(self, commands):
        pushpin_bridge.draw(commands)

    def get_frame(self):
        return None


# user_interface/display_process.py needs multiprocessing's shared memory, which
# the browser doesn't have: stand in for the whole module before app.py imports it
import sys  # noqa: E402
import types  # noqa: E402

_display_module = types.ModuleType("user_interface.display_process")
_display_module.DisplayProcess = BrowserDisplayProcess
sys.modules["user_interface.display_process"] = _display_module

# Each pad slot's saved sound: the repo's own surge_state/, bundled at ROOT. The Pi's
# folder doesn't exist here, and for every missing file init_surge_preset_state()
# would regenerate one with two time.sleep(0.1)s: 13 s of a frozen page. (Set before
# the modes are imported: PresetSelectionMode copies it into a class attribute.)
ROOT = "/pushpin"
import definitions  # noqa: E402
import osc_controls  # noqa: E402

definitions.SURGE_STATE_FOLDER = f"{ROOT}/surge_state"

# app.py reads these names when PyshaApp() is built
import app as app_module  # noqa: E402
import engine as engine_module  # noqa: E402
import master_bus as master_bus_module  # noqa: E402
import m2k_reverb as m2k_reverb_module  # noqa: E402


SURGE_UNAVAILABLE = "only in the Raspberry Pi version"


def _offer_mono2k(root: str) -> None:
    """Give every track a mono2k voice, and start each on it unless the user chose otherwise.

    Pushpin builds a track's mono2k voice only when m2k-jack is built (an executable
    at engine.m2k_binary()); here the page plays mono2k, so a placeholder stands in
    for the binary. Surge XT has no sound here, so track_engines.json (where
    EngineSelectionMode keeps each track's choice) puts every track on mono2k.
    """
    path = engine_module.m2k_binary()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write("#!/bin/sh\n# the page plays mono2k: m2k.wasm in an AudioWorklet\n")
    os.chmod(path, 0o755)

    from modes.engine_selection_mode import TRACK_ENGINES_FILENAME

    # Surge XT isn't in the browser: the ADD TRACK menu crosses it out and says
    # why, and every track plays mono2k (even if a saved state says otherwise)
    from modes import engine_selection_mode

    engine_selection_mode.UNAVAILABLE_ENGINES[engine_module.DEFAULT_ENGINE] = SURGE_UNAVAILABLE

    import json

    engines_path = os.path.join(root, TRACK_ENGINES_FILENAME)
    with open(os.path.join(root, "definitions", "instrument_listing.json")) as f:
        names = json.load(f)
    with open(engines_path, "w") as f:
        json.dump({name: engine_module.MONO2K_ENGINE for name in names}, f)

app_module.Scheduler = BrowserScheduler
app_module.DisplayProcess = BrowserDisplayProcess

# The settings page's restart (and software update, which git pulls and restarts) re-execs
# the Python process: in a page, a restart is a reload, and the update is whatever the site serves
from modes import settings_mode as _settings_mode  # noqa: E402


def _reload_page():
    pushpin_bridge.reload()


_settings_mode.restart_program = _reload_page
_settings_mode.run_sw_update = lambda mode: _reload_page()


def _release_name() -> str:
    """The release build.py bundled (there's no git here to ask)."""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "release.txt")) as f:
            return f.read().strip()
    except OSError:
        return ""


_settings_mode.release_name = _release_name

# Who calls time.sleep() (it blocks, or under JSPI suspends, the page): counted per caller
_real_sleep = time.sleep
sleep_calls: dict[str, int] = {}


def _counting_sleep(seconds):
    import sys as _sys

    f = _sys._getframe(1)
    where = f"{os.path.basename(f.f_code.co_filename)}:{f.f_lineno} {f.f_code.co_name}"
    sleep_calls[where] = sleep_calls.get(where, 0) + 1
    return _real_sleep(seconds)


time.sleep = _counting_sleep

pysha: app_module.PyshaApp | None = None
_tasks: list[asyncio.Task] = []
stats = {"frames": 0, "events": 0, "errors": 0, "clock_runs": 0}
recent_errors: list[str] = []  # the last few tracebacks, newest last (state() has them)


def _error(where: str) -> None:
    stats["errors"] += 1
    text = f"{where}:\n{traceback.format_exc()}"
    recent_errors.append(text)
    del recent_errors[:-20]
    print(text)


class _ErrorLog(logging.Handler):
    """logger.exception() calls (e.g. cc_client's "handler for ... failed") count as errors too."""

    def emit(self, record):
        if record.exc_info:
            stats["errors"] += 1
            recent_errors.append(f"{record.name}: {record.getMessage()}\n" + "".join(traceback.format_exception(*record.exc_info)))
            del recent_errors[:-20]


logging.getLogger().addHandler(_ErrorLog())


# ── Saved state ─────────────────────────────────────────────────────────
# On the Pi, what Pushpin writes (sequences, sound slots, presets, settings, each
# track's engine) is still there after a restart. Here the page keeps a copy in
# the browser (IndexedDB, mounted at /persist by boot.mjs): each file under
# SAVED_FILES/<its path>. restore_saved() puts it back before the app starts;
# save_changes() copies what the app has written since, and drops what it deleted.
SAVED_FILES = "/persist/files"
_saved_since: float | None = None


def _saved_roots(root: str) -> list[tuple[str, bool]]:
    """(path, whole tree?) of what Pushpin writes: its own files at the top of the
    app folder and the surge_state folder, and the user config folder."""
    return [(root, False), (definitions.SURGE_STATE_FOLDER, True), (definitions.USER_CONFIG_FOLDER, True)]


def _files(path: str, tree: bool):
    if not os.path.isdir(path):
        return
    if tree:
        for dirpath, _, names in os.walk(path):
            for name in names:
                yield os.path.join(dirpath, name)
    else:
        for name in os.listdir(path):
            full = os.path.join(path, name)
            if os.path.isfile(full):
                yield full


def restore_saved(saved: str = SAVED_FILES) -> int:
    """Put the saved files back where the app keeps them; how many."""
    import shutil

    global _saved_since
    n = 0
    for dirpath, _, names in os.walk(saved):
        for name in names:
            src = os.path.join(dirpath, name)
            dst = "/" + os.path.relpath(src, saved)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(src, dst)
            n += 1
    _saved_since = time.time()
    return n


_events_at_save = -1


def save_changes(root: str = ROOT, saved: str = SAVED_FILES, force: bool = False) -> int:
    """Copy what the app wrote since start-up (or since it was restored) into the
    saved copy, and drop saved files the app has deleted; how many changed.
    Nothing changes without input from the Push, so with none since the last
    save (and not ``force``) it does nothing: it costs the clock a few ms."""
    global _events_at_save
    if not force and stats["events"] == _events_at_save:
        return 0
    _events_at_save = stats["events"]
    import shutil

    import shutdown

    # What the Pi saves when Pushpin stops (each track's sequence, the SCALE
    # page): a page can close at any moment, so on every save
    if pysha is not None:
        shutdown.save_on_exit(pysha)
    since = _saved_since if _saved_since is not None else 0.0
    changed = 0
    for path, tree in _saved_roots(root):
        for src in _files(path, tree):
            dst = saved + src
            mirrored = os.path.exists(dst)
            if not mirrored and os.stat(src).st_mtime <= since:
                continue  # (shipped with the app, never written: not the user's)
            with open(src, "rb") as f:
                data = f.read()
            if mirrored:
                with open(dst, "rb") as f:
                    if f.read() == data:
                        continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "wb") as f:
                f.write(data)
            changed += 1
    for dirpath, _, names in os.walk(saved):
        for name in names:
            dst = os.path.join(dirpath, name)
            if not os.path.exists("/" + os.path.relpath(dst, saved)):
                os.remove(dst)
                changed += 1
    return changed


def forget_saved(saved: str = SAVED_FILES) -> None:
    import shutil

    shutil.rmtree(saved, ignore_errors=True)


class PageMasterBus(master_bus_module.MasterBus):
    """The master bus on the page: master-worklet.js runs the chain the Pi runs
    in PipeWire, so it's always there, and its knobs go to the page instead of
    to pw-cli. Its settings are kept with the app's own files (and so in the
    browser, like the rest)."""

    @property
    def available(self) -> bool:
        return True

    async def send(self, controls: dict[str, float]) -> None:
        send_to_page(controls)

    def send_all(self) -> None:
        """Every knob's value, for the page's chain to start from."""
        send_to_page({p.control: self.values[p.key] for p in master_bus_module.PARAMS})


def send_to_page(controls: dict[str, float]) -> None:
    send = getattr(pushpin_bridge, "master_params", None)
    if send is not None:
        send(controls)


def start(root: str = ROOT) -> None:
    """Build the app as app.py's __main__ does, minus engines, PipeWire and USB."""
    global pysha
    os.chdir(root)
    # init_modes() builds an ExternalInstrument for Overwitch and looks its MIDI
    # port up by name (overwitch provides it on the Pi): offer an empty one
    import mido

    mido._virtual_ports.append("Overwitch")
    _offer_mono2k(root)
    # Where it was left is kept with the app's own files, which the page saves
    session_state = app_module.SessionState
    app_module.SessionState = lambda app: session_state(app, os.path.join(root, "session.json"))
    pysha = app_module.PyshaApp()
    app_module.app = pysha  # app.py's Push handlers look it up by this name
    # The mixer's Master Comp and Master Drive pages turn the page's chain
    pysha.master_bus = PageMasterBus(state_path=os.path.join(root, "master-bus.json"))
    pysha.master_bus.send_all()
    # (Its MNM Reverb slot turns the page's mono2k. The knobs are kept with the
    # app's own files, as the master bus's)
    pysha.m2k_reverb = m2k_reverb_module.M2KReverb(
        pysha.m2k_client, state_path=os.path.join(root, "m2k-reverb.json"))

    # Each track's OSC: answered on its out port as Surge would, into the
    # dispatcher Instrument.start() would have served
    from modes import instrument as instrument_module

    for inst in pysha.instruments.values():
        if inst.osc_in_port and inst.osc_out_port:
            pythonosc.echo(inst.osc_in_port, inst.osc_out_port)
            surge = inst.voices[instrument_module.engine.DEFAULT_ENGINE]
            pythonosc._servers[int(inst.osc_out_port)] = surge.osc["dispatcher"]

    # The page owns the Push connection: as far as PushConnection can tell,
    # the Push is always there and talking
    pysha.push.last_active_sensing_received = time.time()
    pysha.on_midi_push_connection_established()

    # As app.py's main(): the track faders to the volume node (here: the page's
    # per-track gains, from OSC /vol_N on that port), and the clock to one mono2k port
    # The page can't play a port's MIDI until it knows the port's track: tell it first
    pushpin_bridge.set_routing(m2k_ports(), volume_node_port())
    pysha.set_main_volumes()
    pysha.m2k_reverb.send_all()
    # As main(): each track's devices start on their init values, so the pages show what
    # the engine plays (mono2k: the machine's whole INIT sound, through the CC client).
    # run_loop() then restores the saved sounds over it.
    for inst in pysha.instruments.values():
        inst.init_devices_sync()
    clock_port = instrument_module.mono2k_clock_port(pysha.instruments)
    if clock_port is not None:
        clock_port.send_clock = True
        pysha.global_timeline.add_output_device(clock_port)

    open_on_gate_page()

    loop = asyncio.get_event_loop()
    _tasks.append(loop.create_task(_run_loop()))
    _tasks.append(loop.create_task(_clock()))


async def _run_loop():
    original = pysha.update_push2_display

    def counted():
        original()
        stats["frames"] += 1

    pysha.update_push2_display = counted
    try:
        await pysha.run_loop()
    except Exception:
        _error("run_loop")


CLOCK_POLL_SECONDS = 0.005


async def _clock():
    while True:
        try:
            stats["clock_runs"] += pysha.global_timeline.pump()
        except Exception:
            _error("clock")
        # Not 2 ms or less: Pyodide runs those through its immediate queue (a
        # MessageChannel), so the task would re-queue itself at once, flood that queue
        # and starve everything else on the loop (frames fell to ~1 a second).
        # 5 ms goes through setTimeout; Scheduler.run_due() makes up any lateness.
        await asyncio.sleep(CLOCK_POLL_SECONDS)


def m2k_ports() -> dict[str, int]:
    """Each track's mono2k MIDI port name -> its mono2k track (0-7), for the page."""
    ports = {}
    for inst in pysha.instruments.values():
        voice = getattr(inst, "voices", {}).get(engine_module.MONO2K_ENGINE)
        if voice is not None:
            ports[voice.midi_out_device.device_name] = int(inst.definition.get("instrument_index", 0))
    return ports


def volume_node_port() -> int:
    """The port Pushpin sends its track faders to (/vol_<channel>, two channels a track)."""
    return int(pysha.volume_node_osc_address)


# ── the drawn Push's knobs ──────────────────────────────────────────────
#
# Dragging a drawn knob maps finger travel straight onto the control's range (the
# page draws that range), so while one is dragged its clicks are all full size:
# the speed acceleration a real knob gets would make the drawn range wrong.

_exact_knobs = False
_accel_factor = osc_controls.EncoderAcceleration.factor


def _factor(self, increment):
    factor = _accel_factor(self, increment)  # (keeps the knob's speed tracking current)
    return osc_controls.ACCEL_FAST if _exact_knobs else factor


osc_controls.EncoderAcceleration.factor = _factor


def exact_knobs(on: bool) -> None:
    """While a drawn knob is dragged: every click full size, no slow-turn steps."""
    global _exact_knobs
    _exact_knobs = bool(on)


# Modes that leave the 8 track encoders to the device page (any other active mode,
# a menu or the preset browser, takes them itself)
_DEVICE_ENCODER_MODES = {
    "MainControlsMode", "InstrumentSelectionMode", "OSCMode", "MelodicMode",
    "MetroSequencerMode", "RhythmicMode", "SliceNotesMode", "MuteMode",
}


def knob_info(encoder_name: str) -> dict | None:
    """What a track encoder turns right now, for the page's range guide.

    {label, fraction (0..1 of the range), clicks (full-size clicks from min to max)},
    or None where the encoder doesn't turn a device control (Tempo, Swing, a held
    step's lock, a menu).
    """
    from push2_python import constants

    p = pysha
    encoders = [getattr(constants, f"ENCODER_TRACK{i}_ENCODER") for i in range(1, 9)]
    if encoder_name not in encoders:
        return None
    mixer = getattr(p, "mixer_mode", None)
    if mixer is not None and p.active_modes and p.active_modes[-1] is mixer:
        # MIX: encoder N is track N's level on the page shown, 1% a click
        index = encoders.index(encoder_name)
        if mixer.device is not None:  # Master Comp, Master Drive, MNM Reverb: a device's knobs
            return control_info(mixer.device, index)
        level = mixer.level(index)
        if level is None:
            return None
        from modes.mixer_mode import PAGE_NAMES
        return {"label": f"Trk {index + 1} {PAGE_NAMES[mixer.page].lower()}", "fraction": level, "clicks": 100}
    if any(type(m).__name__ not in _DEVICE_ENCODER_MODES for m in p.active_modes):
        return None
    metro = p.metro_sequencer_mode
    if p.steps_held or metro.show_scale_menu or metro.disable_controls:
        return None
    try:
        device = p.osc_mode.get_current_instrument_device()
    except Exception:
        return None
    return control_info(device, encoders.index(encoder_name))


def control_info(device, index: int) -> dict | None:
    """knob_info() for the ``index``th control on a device's page."""
    try:
        control = device.get_visible_controls()[index]
    except Exception:
        return None
    label = getattr(control, "label", "") or ""
    value = getattr(control, "value", None) or 0.0
    if getattr(control, "groups", None):  # OSCControlSwitch: value is the group index
        n = len(control.groups)
        if n < 2:
            return None
        per = control.clicks_per_group or osc_controls.SCALING_FACTOR / n
        return {"label": label, "fraction": value / (n - 1), "clicks": per * (n - 1)}
    if getattr(control, "items", None):  # OSCControlMenu: value is the item index
        n = len(control.items)
        if n < 2:
            return None
        per = 1 / control.step if control.step else osc_controls.SCALING_FACTOR / n
        return {"label": label, "fraction": value / (n - 1), "clicks": per * (n - 1)}
    lo, hi = getattr(control, "min", None), getattr(control, "max", None)
    if lo is None or hi is None or hi <= lo:
        return None  # (a spacer)
    span = hi - lo
    if getattr(control, "quantized", False):
        unit = control.step if control.step is not None else span / osc_controls.SCALING_FACTOR
    else:
        unit = osc_controls.normal_click(lo, hi)
    return {"label": label, "fraction": min(max((value - lo) / span, 0.0), 1.0), "clicks": span / unit}


def open_on_gate_page() -> None:
    """The demo opens on the sequencer's gate layer, as if Note, then 1/16, were pressed.

    (The Pi opens on the keyboard; here the first thing a visitor sees is the sequence.)
    """
    from push2_python import constants

    if not pysha.is_mode_active(pysha.metro_sequencer_mode):
        pysha.set_metro_sequencer_mode()
    for action in ("on_button_pressed", "on_button_released"):
        event(action, constants.BUTTON_1_16)


def push_connected() -> None:
    """The page reached a Push (or a new one): send it the palette and every light again."""
    pysha.push.pads.reset_current_pads_state()
    pysha.push.last_active_sensing_received = time.time()
    pysha.on_midi_push_connection_established()
    pysha.pads_need_update = pysha.buttons_need_update = True


def event(action: str, *args) -> None:
    """A Push event from the page, as push2_python would deliver it."""
    try:
        from pyodide.ffi import jsnull
    except ImportError:  # (an older Pyodide: null is None already)
        jsnull = None
    # As push2_python: pad_ij is a tuple (a JS array arrives as a proxy), no pad is None
    args = tuple(a.to_py() if hasattr(a, "to_py") else a for a in args)
    args = tuple(tuple(a) if isinstance(a, list) else None if a is jsnull else a for a in args)
    stats["events"] += 1
    try:
        pysha.push.trigger_action(action, *args)
    except Exception:
        _error(f"{action}{args}")


def state() -> dict:
    """What the page shows next to the drawn Push."""
    p = pysha
    if p is None:
        return {}
    return {
        **stats,
        "modes": [type(m).__name__ for m in p.active_modes],
        "instrument": p.osc_mode.get_current_instrument_short_name_helper(),
        "playing": bool(p.global_timeline.running),
        "tempo": round(p.global_timeline.tempo, 1),
        "fps": p.actual_frame_rate,
        "sleeps": dict(sleep_calls),
        "recent_errors": list(recent_errors),
    }
