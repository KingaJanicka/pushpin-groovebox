from __future__ import annotations

import definitions
import push2_python
import os
import json
import traceback
from glob import glob
from user_interface.display_utils import show_text
from pathlib import Path
import logging
import time
import asyncio
import m2k_state
import audio_in_state
import engine
import shutil
from utilities.atomic_json import write_json_atomic
from controllers import push2_constants
log = logging.getLogger("preset_selection_mode")

# mono2k tracks' current slots are saved this often (seconds) when they changed,
# so a power cut loses at most that much of a sound's edits
M2K_AUTOSAVE_SECONDS = 5.0
# Holding a slot's pad this long (seconds) opens the browser, as SELECT + pad does
PAD_LONG_PRESS_SECONDS = 0.5
# How long Surge is given to load a patch before it is saved or queried
SURGE_LOAD_SECONDS = 0.1
# ... and a browsed preset, before it is saved into its slot
SURGE_BROWSED_LOAD_SECONDS = 0.5
# Swapping slots waits for Surge to write their live sounds: looks this often,
# and gives up (changing nothing) after this long (seconds)
SURGE_SAVE_POLL_SECONDS = 0.05
SURGE_SAVE_TIMEOUT_SECONDS = 2.0
# Where Copy has Surge save the copied sound (in surge_state_folder, no .fxp)
SURGE_CLIPBOARD = "_clipboard"

# log.setLevel(level=logging.DEBUG)


class PresetSelectionMode(definitions.PyshaMode):

    xor_group = "pads"

    presets = {}
    presets_filename = "presets.json"
    last_pad_in_column_pressed = {}
    current_page = 0
    patches = {}
    state: list[float | int] = [0] * 8
    patches_dicts = []
    current_address = None
    select_button_held = False
    browser_active = False
    # A pad held without SELECT opens the browser after PAD_LONG_PRESS_SECONDS.
    # Opened that way, releasing the pad loads a sound only once an encoder has
    # moved the browser: it opens on the slot's own preset, and just holding and
    # letting go must not reload that over the slot's edits.
    _pad_down_at = None
    _opened_by_long_press = False
    _browsed = False
    # What Copy took: {"kind": "surge" | "mono2k", "track", "slot", "name", and
    # the sound: "audio_in" (the patch itself is SURGE_CLIPBOARD) or "sound"}.
    # Paste uses the sound as it was copied; Swap With Copy the slot it's from.
    clipboard = None
    # A paste or swap is changing the held slot: it refreshes the devices itself
    _slot_replaced = False
    # (a swap or a reset is waiting for Surge)
    _swapping = False
    # What DELETE took out of slots, for DELETE again: (kind, track, slot) ->
    # {"name", and "sound" | "patch", "audio_in"}. Dropped when the page closes.
    reset_slots = {}
    # mono2k: each track's slot names (browser ids), its sound catalogue, and
    # what was last saved for each track (to autosave only changes)
    m2k_presets = {}
    m2k_presets_filename = "m2k_presets.json"
    m2k_sounds = None
    m2k_state_folder = definitions.M2K_STATE_FOLDER
    # Surge slots' state patches, and their Audio In routing sidecars
    surge_state_folder = definitions.SURGE_STATE_FOLDER
    _m2k_saved = {}
    _m2k_autosave_at = 0.0

    def initialize(self, settings=None):
        for idx, instrument_short_name in enumerate(
            self.get_all_distinct_instrument_short_names_helper()
        ):
            self.presets[instrument_short_name] = [
                f"{definitions.FACTORY_PATCHES_FOLDER}/Templates/Init Saw"
            ] * 8
            self.last_pad_in_column_pressed[instrument_short_name] = (0, idx)

        try:
            self.patches["Factory"] = self.create_dict_from_paths(
                glob(
                    f"**/*.fxp",
                    recursive=True,
                    root_dir=definitions.FACTORY_PATCHES_FOLDER,
                )
            )
            log.info('%s', definitions.FACTORY_PATCHES_FOLDER)
            self.patches["Third Party"] = self.create_dict_from_paths(
                glob(
                    f"**/*.fxp",
                    recursive=True,
                    root_dir=definitions.THIRD_PARTY_PATCHES_FOLDER,
                )
            )

            self.patches["User"] = self.create_dict_from_paths(
                glob(
                    f"**/*.fxp",
                    recursive=True,
                    root_dir=definitions.USER_PATCHES_FOLDER,
                )
            )
        except Exception as e:
            log.warning('Exception in preset mode init %s', e)
        self.load_presets()

        self.m2k_sounds = m2k_state.M2KSounds.load(user_folder=definitions.M2K_USER_PRESETS_FOLDER)
        self.m2k_presets = {
            name: [None] * 8 for name in self.get_all_distinct_instrument_short_names_helper()
        }
        self._m2k_saved = {}
        self.load_m2k_presets()

    # ------------------------------------------------------------------ mono2k

    def load_m2k_presets(self):
        try:
            with open(self.m2k_presets_filename) as f:
                saved = json.load(f)
        except (OSError, ValueError):
            return
        for name, slots in saved.items():
            if name in self.m2k_presets and isinstance(slots, list):
                self.m2k_presets[name] = (list(slots) + [None] * 8)[:8]

    def save_m2k_presets(self):
        try:
            write_json_atomic(self.m2k_presets_filename, self.m2k_presets, indent=1)
        except (OSError, TypeError, ValueError) as e:
            log.warning("could not save %s: %s", self.m2k_presets_filename, e)

    def m2k_instrument(self, instrument_short_name):
        """The instrument if it's playing mono2k (and the sounds are known), else None."""
        if self.m2k_sounds is None:
            return None
        instrument = self.app.instruments.get(instrument_short_name, None)
        if instrument is None or getattr(instrument, "active_engine_name", None) != "mono2k":
            return None
        return instrument

    def m2k_slot_path(self, instrument_short_name, slot):
        return os.path.join(self.m2k_state_folder, f"{instrument_short_name}_{slot}.json")

    def current_slot(self, instrument_short_name):
        return self.last_pad_in_column_pressed[instrument_short_name][0]

    def save_m2k_slot(self, instrument, slot=None):
        """Save what the track's mono2k voice plays into its slot (default: the current one)."""
        if self.m2k_sounds is None:
            return
        slot = self.current_slot(instrument.name) if slot is None else slot
        sound = m2k_state.capture(instrument.osc["client"], self.m2k_sounds, self.unlocked_values(instrument.name))
        if sound is None:
            return
        try:
            self.m2k_sounds.write(self.m2k_slot_path(instrument.name, slot), sound)
            self._m2k_saved[instrument.name] = (slot, sound.params, sound.machine)
        except OSError as e:
            log.warning("could not save %s slot %s: %s", instrument.name, slot, e)

    def unlocked_values(self, instrument_short_name):
        """address -> value for the track's p-locks playing now: what each
        locked control goes back to after its step (the sound's own value)."""
        try:
            sequencer = self.app.metro_sequencer_mode.instrument_sequencers[instrument_short_name]
            resets = list(sequencer.controls_to_reset)
        except (AttributeError, KeyError, TypeError):
            return {}
        from sequencer.sequencer_metro import lock_message      # (it imports the modes)
        values = {}
        for control, unlocked in resets:
            if getattr(control, "name", None) == "Switch" or unlocked is None:
                continue
            address, value = lock_message(control, unlocked)
            if address is not None and value is not None:
                values[address] = float(value)
        return values

    def load_m2k_slot(self, instrument, slot):
        """Play the track's slot on its mono2k voice: the saved sound, or for an
        empty slot its machine's INIT (the definition's m2k_machine, else the first)."""
        if self.m2k_sounds is None:
            return
        sound = self.m2k_sounds.read(self.m2k_slot_path(instrument.name, slot))
        if sound is None:
            machine = getattr(instrument, "definition", {}).get("m2k_machine", 0) or 0
            sound = self.m2k_sounds.machine_sound(int(machine))
        m2k_state.apply(sound, instrument.osc["client"], self.m2k_sounds)
        self._m2k_saved[instrument.name] = (slot, sound.params, sound.machine)

    def restore_m2k_slot(self, instrument):
        """The track's current slot's saved sound, if it has one, on its mono2k voice."""
        if self.m2k_instrument(instrument.name) is None:
            return
        slot = self.current_slot(instrument.name)
        if os.path.isfile(self.m2k_slot_path(instrument.name, slot)):
            self.load_m2k_slot(instrument, slot)

    def restore_m2k_slots(self):
        """At startup: each track playing mono2k gets its current slot's saved sound."""
        for name in self.app.instruments:
            self.restore_m2k_slot(self.app.instruments[name])

    def autosave_m2k(self, now=None, force=False):
        """Save each mono2k track's current slot when its sound changed (at most
        every M2K_AUTOSAVE_SECONDS, unless ``force``: on exit)."""
        now = time.monotonic() if now is None else now
        if not force and now - self._m2k_autosave_at < M2K_AUTOSAVE_SECONDS:
            return
        self._m2k_autosave_at = now
        for name in self.app.instruments:
            instrument = self.m2k_instrument(name)
            if instrument is None:
                continue
            sound = m2k_state.capture(instrument.osc["client"], self.m2k_sounds, self.unlocked_values(name))
            if sound is None:
                continue
            if self._m2k_saved.get(name) != (self.current_slot(name), sound.params, sound.machine):
                self.save_m2k_slot(instrument)

    # --------------------------------------------------------------- renaming

    def rename_target(self, instrument_short_name, slot=None):
        """The slot's preset (default: the current slot's), if it's a user preset
        that can be renamed: ("mono2k", name) or ("surge", path without .fxp); else None."""
        slot = self.current_slot(instrument_short_name) if slot is None else slot
        if self.m2k_instrument(instrument_short_name) is not None:
            sound_id = self.m2k_presets.get(instrument_short_name, [None] * 8)[slot]
            if sound_id and sound_id.startswith(m2k_state.USER + "/") and sound_id.split("/", 1)[1] in self.m2k_sounds.user_files():
                return ("mono2k", sound_id.split("/", 1)[1])
            return None
        path = self.presets.get(instrument_short_name, [None] * 8)[slot]
        if path and path.startswith(definitions.USER_PATCHES_FOLDER + "/") and os.path.isfile(path + ".fxp"):
            return ("surge", path)
        return None

    @staticmethod
    def _name_problem(name):
        if not name or name in (".", "..") or "/" in name or "\\" in name:
            return "That name can't be used"
        return None

    def rename_preset(self, instrument_short_name, new_name, slot=None):
        """Rename the slot's user preset (default: the current slot's) to
        ``new_name``, and every slot that uses it. Returns None when done, or why not."""
        new_name = new_name.strip()
        problem = self._name_problem(new_name)
        if problem:
            return problem
        target = self.rename_target(instrument_short_name, slot)
        if target is None:
            return "This slot's preset isn't a user preset"
        kind, old = target
        if kind == "mono2k":
            if new_name == old:
                return None
            files = self.m2k_sounds.user_files()
            if new_name in files:
                return "That name is taken"
            new_path = os.path.join(self.m2k_sounds.user_folder, f"{new_name}.json")
            sound = self.m2k_sounds.read(files[old])
            if sound is None:
                return "The preset couldn't be read"
            sound.name = new_name
            self.m2k_sounds.write(new_path, sound)
            os.remove(files[old])
            old_id, new_id = f"{m2k_state.USER}/{old}", f"{m2k_state.USER}/{new_name}"
            for slots in self.m2k_presets.values():
                for i, sound_id in enumerate(slots):
                    if sound_id == old_id:
                        slots[i] = new_id
            self.save_m2k_presets()
        else:
            new_path = os.path.join(os.path.dirname(old), new_name)
            if new_path == old:
                return None
            if os.path.exists(new_path + ".fxp"):
                return "That name is taken"
            os.rename(old + ".fxp", new_path + ".fxp")
            for slots in self.presets.values():
                for i, path in enumerate(slots):
                    if path == old:
                        slots[i] = new_path
            self.save_presets()
            old_id, new_id = old, new_path
            self.patches["User"] = self.create_dict_from_paths(
                glob("**/*.fxp", recursive=True, root_dir=definitions.USER_PATCHES_FOLDER)
            )
        if self.clipboard and (self.clipboard["kind"], self.clipboard["name"]) == (kind, old_id):
            self.clipboard["name"] = new_id
        self.set_knob_postions()
        self.app.add_display_notification(f"Renamed to {new_name}")
        return None

    def start_rename(self):
        """Upper button 3: rename the current slot's user preset on the Push."""
        name = self.get_current_instrument_short_name_helper()
        target = self.rename_target(name)
        if target is None:
            hint = "Save to New first" if self.m2k_instrument(name) is not None else "only Surge user patches"
            self.app.add_display_notification(f"Only user presets can be renamed ({hint})")
            return
        kind, old = target
        current = old if kind == "mono2k" else os.path.basename(old)
        slot = self.current_slot(name) + 1
        if self.app.steps_held:
            # The editor gets the pad's release (and SELECT's), so the hold ends
            # here: the browser stayed open, with the pad held for good
            if not self._slot_replaced:
                self._refresh_devices_after_hold()
            self.app.steps_held.clear()
            self._forget_hold()
        self.select_button_held = False
        self.app.rename_mode.start(
            f"Rename {name} slot {slot}: {current}",
            current,
            lambda new_name: self.rename_preset(name, new_name),
            cancel_button=push2_python.constants.BUTTON_UPPER_ROW_3,
        )

    # ------------------------------------------------- copy, paste and swap

    def slot_kind(self, instrument_short_name):
        """Which of a track's slots are in use: "mono2k" or "surge"."""
        return "mono2k" if self.m2k_instrument(instrument_short_name) is not None else "surge"

    def slot_names(self, kind, instrument_short_name):
        """The track's 8 slot names (sound ids or patch paths) of that kind."""
        table = self.m2k_presets if kind == "mono2k" else self.presets
        return table.setdefault(instrument_short_name, [None] * 8)

    def save_slot_names(self, kind):
        self.save_m2k_presets() if kind == "mono2k" else self.save_presets()

    def surge_slot_path(self, instrument_short_name, slot):
        """The slot's state patch, without .fxp (as Surge takes it)."""
        return f"{self.surge_state_folder}/{instrument_short_name}_{slot}"

    def _keep_slot_on_release(self):
        """Letting go of the pad mustn't load the browser's sound over the slot
        (SELECT + pad does, even unbrowsed), unless an encoder turns after this."""
        self._opened_by_long_press = True
        self._browsed = False

    def copy_slot(self):
        """Upper button 4: copy the held slot's sound, as it plays now. It's
        saved into its slot too, so a swap later moves that same sound."""
        name = self.get_current_instrument_short_name_helper()
        slot = self.current_slot(name)
        kind = self.slot_kind(name)
        copied = {"kind": kind, "track": name, "slot": slot, "name": self.slot_names(kind, name)[slot]}
        self._keep_slot_on_release()
        if kind == "mono2k":
            self.save_m2k_slot(self.m2k_instrument(name), slot)
            copied["sound"] = self.m2k_sounds.read(self.m2k_slot_path(name, slot))
            if copied["sound"] is None:
                self.app.add_display_notification("Couldn't copy this slot")
                return
        else:
            clipboard_path = f"{self.surge_state_folder}/{SURGE_CLIPBOARD}"
            try:
                # So an earlier copy can't be pasted if Surge doesn't save this one
                if os.path.isfile(clipboard_path + ".fxp"):
                    os.remove(clipboard_path + ".fxp")
            except OSError as e:
                log.warning("could not clear the copied patch: %s", e)
                self.app.add_display_notification("Couldn't copy this slot")
                return
            self.send_osc("/patch/save", clipboard_path, instrument_shortname=name)
            self.send_osc("/patch/save", self.surge_slot_path(name, slot), instrument_shortname=name)
            self.save_audio_in(name, slot)
            copied["audio_in"] = audio_in_state.load(self.audio_in_path(name, slot))
        self.clipboard = copied
        self.app.add_display_notification(f"Copied {name} slot {slot + 1}")

    def _clipboard_problem(self, kind):
        """Why the copied slot can't go into a slot of this kind, or None."""
        if self.clipboard is None:
            return "Nothing copied yet"
        if self.clipboard["kind"] != kind:
            return "Can't mix Surge and mono2k slots"
        if self._swapping:
            return "Still working on the last one"
        return None

    def paste_slot(self):
        """Upper button 5: the copied sound into the held slot."""
        name = self.get_current_instrument_short_name_helper()
        slot = self.current_slot(name)
        kind = self.slot_kind(name)
        self._keep_slot_on_release()
        problem = self._clipboard_problem(kind)
        if problem:
            self.app.add_display_notification(problem)
            return
        try:
            if kind == "mono2k":
                self.m2k_sounds.write(self.m2k_slot_path(name, slot), self.clipboard["sound"])
            else:
                self._write_surge_slot(
                    name, slot, self._read_patch(f"{self.surge_state_folder}/{SURGE_CLIPBOARD}"),
                    self.clipboard["audio_in"])
        except OSError as e:
            log.warning("could not paste into %s slot %s: %s", name, slot, e)
            self.app.add_display_notification("Couldn't paste the copied sound")
            return
        self._slot_files_replaced(kind, name, slot, self.clipboard["name"])
        self.app.add_display_notification(f"Pasted into {name} slot {slot + 1}")

    def reset_slot(self):
        """DELETE: the current slot back to its default sound: Init Saw on
        Surge (with nothing routed into Audio In), the machine's INIT on mono2k.
        DELETE again brings the sound back, until the presets are closed (the
        reset sound can't be edited before that, so undoing loses nothing)."""
        name = self.get_current_instrument_short_name_helper()
        slot = self.current_slot(name)
        kind = self.slot_kind(name)
        self._keep_slot_on_release()
        if self._swapping:
            self.app.add_display_notification("Still working on the last one")
            return
        removed = self.reset_slots.get((kind, name, slot))
        default = None if kind == "mono2k" else self.DEFAULT_PRESET
        try:
            if removed is not None and self.slot_names(kind, name)[slot] == default:
                self._undo_reset(kind, name, slot, removed)
            elif kind == "mono2k":
                self.save_m2k_slot(self.m2k_instrument(name), slot)
                path = self.m2k_slot_path(name, slot)
                removed = {"name": self.slot_names(kind, name)[slot], "sound": self.m2k_sounds.read(path)}
                if os.path.isfile(path):
                    os.remove(path)
                self._slot_files_replaced(kind, name, slot, default)
                self._slot_was_reset(kind, name, slot, removed)
            else:
                # Surge has to write the live sound first, to undo to: wait off the button handler
                self._swapping = True
                self._slot_replaced = bool(self.app.steps_held)
                self.app.queue.append(self._reset_surge_slot(name, slot))
        except OSError as e:
            log.warning("could not reset %s slot %s: %s", name, slot, e)
            self.app.add_display_notification("Couldn't reset this slot")

    async def _reset_surge_slot(self, name, slot):
        try:
            playing = [(name, slot)] if self.current_slot(name) == slot else []
            if not await self._save_surge_slots(playing):
                self.app.add_display_notification("Couldn't reset: Surge didn't save the sound")
                self.app.queue.append(self._refresh_after_replacing([name]))
                return
            removed = {
                "name": self.slot_names("surge", name)[slot],
                "patch": self._read_patch(self.surge_slot_path(name, slot)),
                "audio_in": audio_in_state.load(self.audio_in_path(name, slot)),
            }
            self._write_surge_slot(name, slot, self._read_patch(self.DEFAULT_PRESET), None)
            self._slot_files_replaced("surge", name, slot, self.DEFAULT_PRESET)
            self._slot_was_reset("surge", name, slot, removed)
        except OSError as e:
            log.warning("could not reset %s slot %s: %s", name, slot, e)
            self.app.add_display_notification("Couldn't reset this slot")
            self.app.queue.append(self._refresh_after_replacing([name]))
        finally:
            self._swapping = False

    def _slot_was_reset(self, kind, name, slot, removed):
        undo = ""
        if self.app.is_mode_active(self):             # (else the presets closed while Surge saved)
            self.reset_slots[(kind, name, slot)] = removed
            undo = ". DELETE again to undo"
        self.app.add_display_notification(f"Reset {name} slot {slot + 1}{undo}")

    def _undo_reset(self, kind, name, slot, removed):
        if kind == "surge":
            self._write_surge_slot(name, slot, removed["patch"], removed["audio_in"])
        elif removed["sound"] is not None:
            self.m2k_sounds.write(self.m2k_slot_path(name, slot), removed["sound"])
        self._slot_files_replaced(kind, name, slot, removed["name"])
        self.app.add_display_notification(f"Restored {name} slot {slot + 1}")

    @staticmethod
    def _read_patch(path):
        with open(path + ".fxp", "rb") as f:
            return f.read()

    def _write_surge_slot(self, instrument_short_name, slot, patch, audio_in):
        """The slot's files: ``patch`` (an .fxp's bytes) and this Audio In routing."""
        path = self.surge_slot_path(instrument_short_name, slot) + ".fxp"
        with open(path + ".tmp", "wb") as f:
            f.write(patch)
        os.replace(path + ".tmp", path)
        self._write_audio_in(instrument_short_name, slot, audio_in)

    def _slot_files_replaced(self, kind, instrument_short_name, slot, preset):
        """The current slot's files are new: name it after ``preset`` and play it."""
        self.reset_slots.pop((kind, instrument_short_name, slot), None)
        self.slot_names(kind, instrument_short_name)[slot] = preset
        self.save_slot_names(kind)
        self._play_replaced_slot(kind, instrument_short_name, slot)
        if kind == "surge":
            # (with no pad held there's no release to keep from refreshing too)
            self._slot_replaced = bool(self.app.steps_held)
            self.app.queue.append(self._refresh_after_replacing([instrument_short_name]))
        self.set_knob_postions()
        self.refresh_pads()

    def refresh_pads(self):
        """The slot grid, if it's on the pads; else whatever is (the web page
        changes slots while the Push shows another page)."""
        if self.app.is_mode_active(self):
            self.update_pads()
        else:
            self.app.pads_need_update = True

    def swap_with_copy(self):
        """Upper button 6: exchange the held slot with the slot that was copied."""
        name = self.get_current_instrument_short_name_helper()
        held = (name, self.current_slot(name))
        kind = self.slot_kind(name)
        self._keep_slot_on_release()
        problem = self._clipboard_problem(kind)
        if problem is None and held == (self.clipboard["track"], self.clipboard["slot"]):
            problem = "This is the copied slot"
        if problem:
            self.app.add_display_notification(problem)
            return
        copied = (self.clipboard["track"], self.clipboard["slot"])
        if kind == "mono2k":
            self._swap_m2k_slots(held, copied)
        else:
            # Surge has to write the live sounds first: wait off the button handler
            self._swapping = True
            self._slot_replaced = True
            self.app.queue.append(self._swap_surge_slots(held, copied))

    def _swap_m2k_slots(self, held, copied):
        for name, slot in (held, copied):
            instrument = self.m2k_instrument(name)
            if instrument is not None and self.current_slot(name) == slot:
                self.save_m2k_slot(instrument, slot)
        sounds = [self.m2k_sounds.read(self.m2k_slot_path(*place)) for place in (held, copied)]
        if None in sounds:
            self.app.add_display_notification("Couldn't swap the slots")
            return False
        try:
            self.m2k_sounds.write(self.m2k_slot_path(*held), sounds[1])
            self.m2k_sounds.write(self.m2k_slot_path(*copied), sounds[0])
        except OSError as e:
            log.warning("could not swap %s and %s: %s", held, copied, e)
            self.app.add_display_notification("Couldn't swap the slots")
            return False
        self._finish_swap("mono2k", held, copied)
        return True

    async def _swap_surge_slots(self, held, copied):
        """Save the two slots' live sounds (a slot its track isn't on has only
        its file), exchange their files, then play them where they're on.
        Whether it worked."""
        swapped = False
        try:
            playing = [place for place in (held, copied) if self.current_slot(place[0]) == place[1]]
            saved = await self._save_surge_slots(playing)
            if not saved or not all(os.path.isfile(self.surge_slot_path(*p) + ".fxp") for p in (held, copied)):
                self.app.add_display_notification("Couldn't swap: Surge didn't save the sound")
            else:
                routing = [audio_in_state.load(self.audio_in_path(*place)) for place in (held, copied)]
                self._exchange_files(self.surge_slot_path(*held) + ".fxp", self.surge_slot_path(*copied) + ".fxp")
                self._write_audio_in(*held, routing[1])
                self._write_audio_in(*copied, routing[0])
                self._finish_swap("surge", held, copied)
                swapped = True
        except OSError as e:
            log.warning("could not swap %s and %s: %s", held, copied, e)
            self.app.add_display_notification("Couldn't swap the slots")
        finally:
            self._swapping = False
        await self._refresh_after_replacing(dict.fromkeys((held[0], copied[0])))
        return swapped

    async def _save_surge_slots(self, places):
        """Have Surge save what it plays into these slots, and wait until the
        files are written. False if one isn't in time."""
        def stamp(place):
            try:
                stat = os.stat(self.surge_slot_path(*place) + ".fxp")
                return (stat.st_mtime_ns, stat.st_size)
            except OSError:
                return None

        before = {place: stamp(place) for place in places}
        for place in places:
            self.send_osc("/patch/save", self.surge_slot_path(*place), instrument_shortname=place[0])
            self.save_audio_in(*place)
        last = before
        for _ in range(int(SURGE_SAVE_TIMEOUT_SECONDS / SURGE_SAVE_POLL_SECONDS)):
            await asyncio.sleep(SURGE_SAVE_POLL_SECONDS)
            now = {place: stamp(place) for place in places}
            # Changed, and then the same twice: written, and not still being written
            if now == last and all(now[p] is not None and now[p] != before[p] for p in places):
                return True
            last = now
        return not places

    @staticmethod
    def _exchange_files(a, b):
        os.replace(a, a + ".tmp")
        try:
            os.replace(b, a)
        except OSError:
            os.replace(a + ".tmp", a)
            raise
        os.replace(a + ".tmp", b)

    def _write_audio_in(self, instrument_short_name, slot, data):
        """The slot's Audio In sidecar: ``data``, or none of it (nothing routed)."""
        path = self.audio_in_path(instrument_short_name, slot)
        if data is not None:
            write_json_atomic(path, data, indent=1)
        elif os.path.isfile(path):
            os.remove(path)

    def _finish_swap(self, kind, held, copied):
        names_held, names_copied = self.slot_names(kind, held[0]), self.slot_names(kind, copied[0])
        names_held[held[1]], names_copied[copied[1]] = names_copied[copied[1]], names_held[held[1]]
        self.save_slot_names(kind)
        for place in (held, copied):
            self.reset_slots.pop((kind, *place), None)
            self._play_replaced_slot(kind, *place)
        self.set_knob_postions()
        self.refresh_pads()
        self.app.add_display_notification(
            f"Swapped {held[0]} slot {held[1] + 1} with {copied[0]} slot {copied[1] + 1}")

    def _play_replaced_slot(self, kind, instrument_short_name, slot):
        """Load a slot whose files changed, if it's the one its track is on."""
        if self.current_slot(instrument_short_name) != slot:
            return
        if kind == "mono2k":
            instrument = self.m2k_instrument(instrument_short_name)
            if instrument is not None:
                self.load_m2k_slot(instrument, slot)
            return
        self.send_osc("/patch/load", self.surge_slot_path(instrument_short_name, slot),
                      instrument_shortname=instrument_short_name)
        self.restore_audio_in(instrument_short_name, slot)

    async def _refresh_after_replacing(self, instrument_short_names):
        await asyncio.sleep(SURGE_BROWSED_LOAD_SECONDS)
        for name in instrument_short_names:
            await self._refresh_devices_after_preset_load(name)

    # --------------------------------- by track and slot (the web page)
    # The Push's buttons work on the held slot and what was copied; these name
    # both places. Each returns what was done, in words (also shown on the
    # Push), or raises definitions.ActionRefused.

    def _places_problem(self, places):
        if len({self.slot_kind(track) for track, _ in places}) > 1:
            return "Can't mix Surge and mono2k slots"
        if self._swapping:
            return "Still working on the last one"
        return None

    def _done(self, text):
        self.app.add_display_notification(text)
        return text

    def select_slot(self, track, slot):
        """Put the track on the slot and play it, as its pad does."""
        self.load_matching_preset(track, (slot, self.last_pad_in_column_pressed[track][1]))
        self.refresh_pads()
        return f"{track} plays slot {slot + 1}"

    async def copy_slot_to(self, source, target):
        """The source slot's sound, as it plays now, into the target slot."""
        problem = "That's the same slot" if source == target else self._places_problem((source, target))
        if problem:
            raise definitions.ActionRefused(problem)
        kind = self.slot_kind(source[0])
        name = self.slot_names(kind, source[0])[source[1]]
        playing = self.current_slot(source[0]) == source[1]
        self._swapping = True
        try:
            if kind == "mono2k":
                if playing:
                    self.save_m2k_slot(self.m2k_instrument(source[0]), source[1])
                sound = self.m2k_sounds.read(self.m2k_slot_path(*source))
                path = self.m2k_slot_path(*target)
                if sound is not None:
                    self.m2k_sounds.write(path, sound)
                elif os.path.isfile(path):        # (an empty slot: its machine's INIT)
                    os.remove(path)
            else:
                if not await self._save_surge_slots([source] if playing else []):
                    raise definitions.ActionRefused("Couldn't copy: Surge didn't save the sound")
                self._write_surge_slot(*target, self._read_patch(self.surge_slot_path(*source)),
                                       audio_in_state.load(self.audio_in_path(*source)))
            self._slot_files_replaced(kind, *target, name)
        except OSError as e:
            log.warning("could not copy %s to %s: %s", source, target, e)
            raise definitions.ActionRefused("Couldn't copy the sound") from e
        finally:
            self._swapping = False
        return self._done(f"Copied {source[0]} slot {source[1] + 1} to {target[0]} slot {target[1] + 1}")

    async def swap_slots(self, a, b):
        """Exchange two slots' sounds and names."""
        problem = "That's the same slot" if a == b else self._places_problem((a, b))
        if problem:
            raise definitions.ActionRefused(problem)
        if self.slot_kind(a[0]) == "mono2k":
            swapped = self._swap_m2k_slots(a, b)
        else:
            self._swapping = True
            self._slot_replaced = bool(self.app.steps_held)
            swapped = await self._swap_surge_slots(a, b)
        if not swapped:
            raise definitions.ActionRefused("Couldn't swap the slots")
        return f"Swapped {a[0]} slot {a[1] + 1} with {b[0]} slot {b[1] + 1}"

    def reset_slot_at(self, track, slot):
        """The slot back to its default sound, as DELETE does (without the undo:
        the page asks first)."""
        if self._swapping:
            raise definitions.ActionRefused("Still working on the last one")
        kind = self.slot_kind(track)
        try:
            if kind == "mono2k":
                path = self.m2k_slot_path(track, slot)
                if os.path.isfile(path):
                    os.remove(path)
                self._slot_files_replaced(kind, track, slot, None)
            else:
                self._write_surge_slot(track, slot, self._read_patch(self.DEFAULT_PRESET), None)
                self._slot_files_replaced(kind, track, slot, self.DEFAULT_PRESET)
        except OSError as e:
            log.warning("could not reset %s slot %s: %s", track, slot, e)
            raise definitions.ActionRefused("Couldn't reset this slot") from e
        return self._done(f"Reset {track} slot {slot + 1}")

    def rename_slot_preset(self, track, slot, new_name):
        """Rename the slot's user preset (and every slot using it)."""
        if self.rename_target(track, slot) is None:
            raise definitions.ActionRefused("Only user presets can be renamed")
        problem = self.rename_preset(track, new_name, slot)
        if problem:
            raise definitions.ActionRefused(problem)
        return f"Renamed to {new_name.strip()}"

    def browser_tree(self):
        """The preset browser's tree for the current track's engine."""
        if self.m2k_instrument(self.get_current_instrument_short_name_helper()) is not None:
            return self.m2k_sounds.tree()
        return self.patches

    def slot_label(self, instrument_short_name, index):
        """What the slot grid shows for a slot."""
        if self.m2k_instrument(instrument_short_name) is not None:
            sound_id = self.m2k_presets.get(instrument_short_name, [None] * 8)[index]
            return sound_id.split("/")[-1] if sound_id else "-"
        return self._resolve_preset(self.presets[instrument_short_name][index]).split("/")[-1]


    DEFAULT_PRESET = f"{definitions.FACTORY_PATCHES_FOLDER}/Templates/Init Saw"

    def _resolve_preset(self, path):
        """Return path if non-empty, otherwise the Init Saw fallback."""
        return path if path else self.DEFAULT_PRESET

    async def init_surge_preset_state(self):
        """Make the state patch of every Surge slot that has none: load the
        slot's preset, then save it as the slot's state. Surge needs a moment
        between the two; that wait is awaited, so the Push keeps drawing (with
        every slot missing it took 12.8 s before the first frame)."""
        for instrument in self.app.instruments:
            for index in range(8):
                preset_path = f"{definitions.SURGE_STATE_FOLDER}/{instrument}_{index}"
                if os.path.isfile(f"{preset_path}.fxp"):
                    continue
                log.info("making the missing state patch %s", preset_path)
                self.send_osc("/patch/load", self._resolve_preset(self.presets[instrument][index]), instrument_shortname=instrument)
                await asyncio.sleep(SURGE_LOAD_SECONDS)
                self.send_osc("/patch/save", preset_path, instrument_shortname=instrument)
                await asyncio.sleep(SURGE_LOAD_SECONDS)
            

    # ------------------------------------------------------- Audio In routing

    def surge_engine(self, instrument_short_name):
        """The track's Surge engine (whichever engine is playing), or None."""
        instrument = self.app.instruments.get(instrument_short_name, None)
        voices = getattr(instrument, "voices", None)
        if not isinstance(voices, dict) or engine.DEFAULT_ENGINE not in voices:
            return None
        return voices[engine.DEFAULT_ENGINE].engine

    def audio_in_path(self, instrument_short_name, slot):
        return audio_in_state.sidecar_path(self.surge_state_folder, instrument_short_name, slot)

    def save_audio_in(self, instrument_short_name, slot=None):
        """Save the track's Audio In routing with its Surge slot (default: the current one)."""
        eng = self.surge_engine(instrument_short_name)
        if eng is None:
            return
        if slot is None:
            slot = self.current_slot(instrument_short_name)
        audio_in_state.save(self.audio_in_path(instrument_short_name, slot), eng)

    def restore_audio_in(self, instrument_short_name, slot=None):
        """Route the track's duplex node as its Surge slot was saved (default:
        the current slot). No sidecar: the slot has nothing routed."""
        eng = self.surge_engine(instrument_short_name)
        if eng is None:
            return
        if slot is None:
            slot = self.current_slot(instrument_short_name)
        data = audio_in_state.load(self.audio_in_path(instrument_short_name, slot))
        audio_in_state.restore(self.app, eng, data)

    def save_pad_to_state(self):
        
        # This saves to the surge_state folder
        # Making sure we don't overwrite the actual synth patches
        
        # TODO: I think this should be saving corectly now
        instrument_shortname = (
            self.app.instrument_selection_mode.get_current_instrument_short_name()
        )
        instrument_index = self.app.instrument_selection_mode.get_current_instrument_info()["instrument_index"]
        preset_index = self.last_pad_in_column_pressed[instrument_shortname][0]
        preset_name = f"{instrument_shortname}_{preset_index}"            
        preset_path = f"{self.surge_state_folder}/{preset_name}"
        # print(preset_path)
        try:
            # An explicit path: with none, Surge overwrites the patch it last
            # loaded, which may be a factory/user patch rather than the slot's state
            self.send_osc("/patch/save", preset_path, instrument_shortname=instrument_shortname)
            self.save_audio_in(instrument_shortname, preset_index)
        except Exception as e:
            log.warning('error in save_pad_to_state %s', e)

    def save_all_presets_to_state(self):
        # print("saving presets")
        for name in self.app.instruments:
            instrument = self.m2k_instrument(name)
            if instrument is not None:
                self.save_m2k_slot(instrument)
        for idx, instrument_shortname in enumerate(self.app.instruments):
            preset_index = self.last_pad_in_column_pressed[instrument_shortname][0]
            preset_name = f"{instrument_shortname}_{preset_index}"            
            preset_path = f"{self.surge_state_folder}/{preset_name}"
            # print(preset_path)
            self.send_osc("/patch/save", preset_path, instrument_shortname=instrument_shortname)
            self.save_audio_in(instrument_shortname, preset_index)
            # time.sleep(1)
            
        # self.app.osc_mode.save_state()
        # print("saved presets to state")

    async def load_init_state(self, instrument_shortname):
        """At startup: the Surge state of the slot the track is on, at its volume."""
        preset_name = f"{instrument_shortname}_{self.current_slot(instrument_shortname)}"
        preset_path = f"{definitions.SURGE_STATE_FOLDER}/{preset_name}"
        instrument = self.app.instruments[instrument_shortname]
        self.send_osc("/patch/load", preset_path, instrument_shortname=instrument_shortname)
        # print("loading preset", preset_path)
        await asyncio.sleep(0.5)
        instrument.sync_global_volume()
        if not getattr(instrument, "plays_surge", True):
            # The patch went to the track's Surge; the pages showing are another
            # engine's, and re-selecting them would reset its sound
            return
        instrument.query_slots()
        await asyncio.sleep(0.5)
        instrument.update_current_devices()
        await asyncio.sleep(0.5)
        # instrument.query_all_controls()
        for device in instrument.current_devices:
            await device.select()
            device.query_all()
        # Turns out we don't need those statements but leaving them in here just
        # in case this pattern is needed later 
        # if instrument.current_devices[0].label == "Audio In":
        #     print(instrument.name)

        # elif instrument.current_devices[1].label == "Audio In":
        #     print(instrument.name)

        
        
    def create_dict_from_paths(self, arr):
        d = dict()
        for path in arr:
            parent = d
            for part in path.split("/"):
                filename_arr = part.split(".")
                filename = filename_arr[0]
                if part not in parent:
                    if part.endswith(".fxp"):
                        parent[filename] = path
                    else:
                        parent[filename] = dict()
                parent = parent[filename]

        return d

    def load_presets(self):
        """Each track's saved slots, over the defaults set in initialize(). A
        track missing from the file keeps its defaults. A file that can't be
        read is kept as <name>.bad and never overwritten with the defaults:
        that used to throw away every slot after a power cut mid-save."""
        if not os.path.exists(self.presets_filename):
            return
        try:
            with open(self.presets_filename) as f:
                saved = json.load(f)
        except (OSError, ValueError) as e:
            log.warning("could not read %s, using the default slots: %s", self.presets_filename, e)
            self._keep_unreadable_presets()
            return
        if not isinstance(saved, dict):
            log.warning("%s isn't a track -> slots table, using the default slots", self.presets_filename)
            self._keep_unreadable_presets()
            return
        for name, slots in saved.items():
            if isinstance(slots, list):
                self.presets[name] = list(slots) + [None] * (8 - len(slots))

    def _keep_unreadable_presets(self):
        try:
            shutil.copyfile(self.presets_filename, self.presets_filename + ".bad")
        except OSError as e:
            log.warning("could not keep a copy of %s: %s", self.presets_filename, e)

    def save_presets(self):
        try:
            write_json_atomic(self.presets_filename, self.presets)
        except (OSError, TypeError, ValueError) as e:
            log.warning("could not save %s: %s", self.presets_filename, e)
    
    def new_instrument_selected(self):
        self.current_page = 0
        # self.save_all_presets_to_state()
        self.app.pads_need_update = True
        self.app.buttons_need_update = True

    def should_be_enabled(self):
        return True

    def get_current_page(self):
        # Returns the current page of presets being displayed in the pad grid
        # page 0 = bank 0, presets 0-63
        # page 1 = bank 0, presets 64-127
        # page 2 = bank 1, presets 0-63
        # page 3 = bank 1, presets 64-127
        # ...
        # The number of total available pages depends on the synth.
        return self.current_page

    def get_num_banks(self):
        # Returns the number of available banks of the selected instrument
        return self.app.instrument_selection_mode.get_current_instrument_info()[
            "n_banks"
        ]

    def get_bank_names(self):
        # Returns list of bank names
        return self.app.instrument_selection_mode.get_current_instrument_info()[
            "bank_names"
        ]

    def get_num_pages(self):
        # Returns the number of available preset pages per instrument (2 per bank)
        return self.get_num_banks() * 2

    def next_page(self):
        if self.current_page < self.get_num_pages() - 1:
            self.current_page += 1
        else:
            self.current_page = self.get_num_pages() - 1
        self.app.pads_need_update = True
        self.app.buttons_need_update = True
        self.notify_status_in_display()

    def prev_page(self):
        if self.current_page > 0:
            self.current_page -= 1
        else:
            self.current_page = 0
        self.app.pads_need_update = True
        self.app.buttons_need_update = True
        self.notify_status_in_display()

    def has_prev_next_pages(self):
        has_next = False
        has_prev = False
        if self.get_current_page() < self.get_num_pages() - 1:
            has_next = True
        if self.get_current_page() > 0:
            has_prev = True
        return (has_prev, has_next)

    def pad_ij_to_bank_and_preset_num(self, pad_ij):
        preset_num = (self.get_current_page() % 2) * 64 + pad_ij[0] * 8 + pad_ij[1]
        bank_num = self.get_current_page() // 2
        return (preset_num, bank_num)



    def notify_status_in_display(self):
        bank_number = self.get_current_page() // 2 + 1
        bank_names = self.get_bank_names()
        if bank_names is not None:
            bank_name = bank_names[bank_number - 1]
        else:
            bank_name = bank_number
        self.app.add_display_notification(
            "Preset: bank {0}, presets {1}".format(
                bank_name, "1-64" if self.get_current_page() % 2 == 0 else "65-128"
            )
        )

    def activate(self):
        self.reset_slots = {}
        self.update_pads()
        self.notify_status_in_display()
        self.set_knob_postions()
        


    def deactivate(self):
        # A pad or SELECT still down is released on the next page, not here: left
        # held, knobs there wrote p-locks and the next tap here reloaded a slot
        refresh_held_track = bool(self.app.steps_held) and not self._slot_replaced
        self.app.steps_held = []
        self._forget_hold()
        self.select_button_held = False
        self.app.push.pads.set_all_pads_to_color(color=definitions.BLACK)
        self.push.buttons.set_button_color(
            push2_python.constants.BUTTON_LEFT, definitions.BLACK
        )
        self.push.buttons.set_button_color(
            push2_python.constants.BUTTON_RIGHT, definitions.BLACK
        )
        self.push.buttons.set_button_color(
            push2_python.constants.BUTTON_SELECT, definitions.BLACK
        )
        self.push.buttons.set_button_color(
            push2_python.constants.BUTTON_DELETE, definitions.BLACK
        )
        self.app.buttons_need_update = True
        self.app.pads_need_update = True
        self.reset_slots = {}
        self.save_all_presets_to_state()
        for instrument_shortname, instrument in self.app.instruments.items():
            try:
                instrument.update_current_devices()
            except Exception:
                log.exception("could not refresh %s's devices", instrument_shortname)
        if refresh_held_track:
            # As letting go of the pad here would have
            try:
                self._refresh_devices_after_hold()
            except Exception:
                log.exception("could not refresh the held slot's devices")

    def update_buttons(self):
        show_prev, show_next = self.has_prev_next_pages()
        if show_prev:
            self.push.buttons.set_button_color(
                push2_python.constants.BUTTON_LEFT, definitions.WHITE
            )
        else:
            self.push.buttons.set_button_color(
                push2_python.constants.BUTTON_LEFT, definitions.BLACK
            )
        if show_next:
            self.push.buttons.set_button_color(
                push2_python.constants.BUTTON_RIGHT, definitions.WHITE
            )
        else:
            self.push.buttons.set_button_color(
                push2_python.constants.BUTTON_RIGHT, definitions.BLACK
            )
        self.push.buttons.set_button_color(
            push2_python.constants.BUTTON_SELECT, definitions.WHITE
        )
        # Resets the current slot
        self.push.buttons.set_button_color(
            push2_python.constants.BUTTON_DELETE, definitions.WHITE
        )
        # Dim, not off: Shift + Master is the master volume here too
        self.push.buttons.set_button_color(
            push2_python.constants.BUTTON_SHIFT, definitions.OFF_BTN_COLOR
        )

    def update_pads(self):
        instrument_short_name = (
            self.app.instrument_selection_mode.get_current_instrument_short_name()
        )
        color_matrix = []
        for i in range(0, 8):
            row_colors = []
            for j in range(0, 8):
                instrument_info = self.app.instrument_selection_mode.instruments_info[j]
                instrument_short_name = instrument_info["instrument_short_name"]
                cell_color = instrument_info["color"]

                if (
                    i == self.last_pad_in_column_pressed[instrument_short_name][0]
                    and j == self.last_pad_in_column_pressed[instrument_short_name][1]
                ):
                    # The slot the track is on, empty or not (a mono2k slot is
                    # until a preset is put in it, so tapping them showed nothing)
                    cell_color = definitions.WHITE
                elif self.slot_is_empty(instrument_short_name, i):
                    cell_color = f"{cell_color}_darker1"  # An empty slot: a darker version of the track's colour
                row_colors.append(cell_color)
            color_matrix.append(row_colors)
        self.push.pads.set_pads_color(color_matrix)

    def slot_is_empty(self, instrument_short_name, slot):
        """Whether the track's slot (pad row) has no preset of its own."""
        if self.m2k_instrument(instrument_short_name) is not None:
            slots = self.m2k_presets.get(instrument_short_name) or []
        else:
            slots = self.presets.get(instrument_short_name) or []
        return slot >= len(slots) or not slots[slot]

    def switch_slot(self, instrument_short_name, pad_ij):
        """Put the track on the slot of pad ``pad_ij`` and load its sound."""
        m2k_instrument = self.m2k_instrument(instrument_short_name)
        if m2k_instrument is not None:
            # Keep the edits of the slot being left, then play the new one
            self.save_m2k_slot(m2k_instrument, self.current_slot(instrument_short_name))
        self.last_pad_in_column_pressed[instrument_short_name] = pad_ij
        if m2k_instrument is not None:
            self.load_m2k_slot(m2k_instrument, pad_ij[0])
        preset_path = f"{self.surge_state_folder}/{instrument_short_name}_{pad_ij[0]}"
        log.debug(f"Loading {preset_path}")
        self.send_osc("/patch/load", preset_path, instrument_shortname=instrument_short_name)
        # A duplex node that's up stays up if the new patch is Audio In too:
        # route it as the new slot was saved (starting a node restores itself)
        self.restore_audio_in(instrument_short_name, pad_ij[0])

    async def _sync_volume_after_load(self, instrument_short_name):
        """Surge's patch brought its own volume."""
        await asyncio.sleep(SURGE_BROWSED_LOAD_SECONDS)
        self.app.instruments[instrument_short_name].sync_global_volume()

    def load_matching_preset(self, instrument_short_name, pad_ij):
        """SHIFT + a clip (the Clips page): the track's slot of the same number."""
        if self.last_pad_in_column_pressed[instrument_short_name] == pad_ij:
            return
        self.switch_slot(instrument_short_name, pad_ij)
        for device in self.app.instruments[instrument_short_name].current_devices:
            if device.label == "Mod Matrix":
                device.controls[7] = 0          # (as on_pad_pressed: no row out of range)
        self.app.queue.append(self._refresh_after_matching(instrument_short_name, pad_ij))

    async def _refresh_after_matching(self, instrument_short_name, pad_ij):
        """The track's pages, once Surge has loaded the slot's patch."""
        await asyncio.sleep(SURGE_BROWSED_LOAD_SECONDS)
        if self.last_pad_in_column_pressed[instrument_short_name] == pad_ij:     # (not on another since)
            await self._refresh_devices_after_preset_load(instrument_short_name)

    def on_pad_pressed(self, pad_n, pad_ij, velocity):
        if pad_ij[1] != self.app.instrument_selection_mode.selected_instrument:
            self.app.instrument_selection_mode.select_instrument(pad_ij[1])

        instrument_short_name = (
            self.app.instrument_selection_mode.get_current_instrument_short_name()
        )
        if self.last_pad_in_column_pressed[instrument_short_name] != pad_ij:
            self.switch_slot(instrument_short_name, pad_ij)
            self.set_knob_postions()
            self.app.queue.append(self._sync_volume_after_load(instrument_short_name))
        if self.app.shift_held:
            # SHIFT + slot: the track's clip of the same number too
            self.app.shift_combo_used = True
            self.app.clip_selection_mode.load_matching_clip(instrument_short_name, pad_ij)
            self.app.add_display_notification(f"Clip and preset {pad_ij[0] + 1}")

        idx_j = pad_ij[1]
        self.update_pads()
        self.app.steps_held.append(idx_j)

        if self.select_button_held:
            self.browser_active = True
            self._opened_by_long_press = False
            self._pad_down_at = None
            # On this slot's sound: on the slot its track was already on, the knobs
            # still pointed at another track's (or engine's), which letting go loaded
            self.set_knob_postions()
        else:
            self._pad_down_at = time.monotonic()

        # Resets the last knob position on the mod matrix
        # to avoid indexing OOB when switching presets
        instrument = self.app.osc_mode.get_current_instrument()
        devices = self.app.osc_mode.get_current_instrument_devices()
        for device in devices:
            if device.label == "Mod Matrix":
                device.controls[7] = 0

        return True  # Prevent other modes to get this event

    def check_for_delayed_actions(self, now=None):
        """A slot's pad held long enough opens the browser."""
        if self._pad_down_at is None or self.browser_active or not self.app.steps_held:
            return
        now = time.monotonic() if now is None else now
        if now - self._pad_down_at >= PAD_LONG_PRESS_SECONDS:
            self._pad_down_at = None
            self.browser_active = True
            self._opened_by_long_press = True
            self._browsed = False
            self.set_knob_postions()

    def browser_choice_wanted(self):
        """Whether releasing the pad should load the browsed sound into the slot."""
        if not (self.browser_active and self.current_address):
            return False
        return self._browsed or not self._opened_by_long_press

    def set_pad_preset_slot(self, pad_ij):
        """Load the browsed preset into the selected slot on long press.

        Returns True when a new preset was actually loaded, False otherwise.
        """
        for idx, instrument_shortname in enumerate(self.app.instruments):
            if idx == pad_ij[1]:
                preset_number = self.last_pad_in_column_pressed[instrument_shortname][0]
                if self.browser_choice_wanted():
                    self.reset_slots.pop((self.slot_kind(instrument_shortname), instrument_shortname, preset_number), None)

                m2k_instrument = self.m2k_instrument(instrument_shortname)
                if m2k_instrument is not None:
                    if not self.browser_choice_wanted():
                        return False
                    sound = self.m2k_sounds.resolve(self.current_address)
                    if sound is None:
                        return False
                    m2k_state.apply(sound, m2k_instrument.osc["client"], self.m2k_sounds)
                    self.save_m2k_slot(m2k_instrument, preset_number)
                    self.m2k_presets[instrument_shortname][preset_number] = self.current_address
                    self.save_m2k_presets()
                    return True

                if self.browser_choice_wanted():
                    # Record the new source path in presets.json so the display name updates
                    address = self.current_address
                    self.presets[instrument_shortname][preset_number] = address
                    self.save_presets()
                    # Loading takes Surge a while: wait for it off the pad handler
                    self.app.queue.append(
                        self._load_browsed_surge_preset(instrument_shortname, preset_number, address)
                    )
                    return True
        return False

    async def _load_browsed_surge_preset(self, instrument_shortname, preset_number, address):
        """Load the browsed preset into Surge, save it as the slot's state, then
        refresh the track's devices (its slot types may have changed)."""
        self.send_osc("/patch/load", address, instrument_shortname=instrument_shortname)
        await asyncio.sleep(SURGE_BROWSED_LOAD_SECONDS)
        # Overwrite the surge_state slot for this pad with the new preset
        preset_path = f"{self.surge_state_folder}/{instrument_shortname}_{preset_number}"
        log.debug(f"Saving new preset to state: {preset_path}")
        self.send_osc("/patch/save", preset_path, instrument_shortname=instrument_shortname)
        self.save_audio_in(instrument_shortname, preset_number)
        await asyncio.sleep(SURGE_BROWSED_LOAD_SECONDS)
        await self._refresh_devices_after_preset_load(instrument_shortname)

    async def _refresh_devices_after_preset_load(self, instrument_shortname):
        """Re-query slot types and re-select devices after a new preset is loaded.

        Surge replies to /q messages asynchronously, so we must sleep between
        query_slots() and update_current_devices() to let the OSC replies arrive.
        """
        instrument = self.app.instruments[instrument_shortname]
        instrument.sync_global_volume()
        if not getattr(instrument, "plays_surge", True):
            return  # the preset is Surge's; another engine's pages are showing
        instrument.query_slots()
        await asyncio.sleep(0.5)
        instrument.update_current_devices()
        await asyncio.sleep(0.5)
        for device in instrument.current_devices:
            await device.select()
            device.query_all()

    def _refresh_devices_after_hold(self):
        """The track's pages, for the slot its pad press loaded."""
        instrument = self.app.osc_mode.get_current_instrument()
        instrument.query_slots()
        instrument.query_all_controls()
        instrument.update_current_devices()
        if getattr(instrument, "plays_surge", True):
            # (re-sending a mono2k machine's init would reset its sound to INIT)
            instrument.init_devices_sync()

    def _forget_hold(self):
        self.browser_active = False
        self._pad_down_at = None
        self._opened_by_long_press = False
        self._browsed = False
        self._slot_replaced = False

    def on_pad_released(self, pad_n, pad_ij, velocity):
        preset_loaded = False
        try:
            preset_loaded = self.set_pad_preset_slot(pad_ij)
        except Exception as e:
            log.warning('exception in set_pad_preset %s', e)

        if preset_loaded or self._slot_replaced:
            # A Surge preset's load task (or a paste's, or a swap's) refreshes the
            # devices once Surge has loaded it: doing it now would send the old
            # patch's slot types to the new one. A mono2k sound needs no refresh
            # (its pages are its own)
            pass
        else:
            self._refresh_devices_after_hold()

        self.update_pads()
        idx_j = pad_ij[1]
        if idx_j in self.app.steps_held:            # (a mode switch clears it)
            self.app.steps_held.remove(idx_j)
        self._forget_hold()

        return True  # Prevent other modes to get this event

    def nested_draw(
        self,
        ctx,
        current,
        level,
        max_height,
        item_height=20,
        padding_top=5,
        instrument_selector_height=20,
    ):
        
        for idx, entry in enumerate(current.items()):
            key, val = entry
            bg_color = (
                definitions.YELLOW
                if int(self.state[level]) == idx
                else definitions.GREEN
            )
            text_color = (
                definitions.BLACK
                if int(self.state[level]) == idx
                else definitions.WHITE
            )

            if isinstance(val, str) and idx - 2 <= self.state[level] <= idx + 2:
                show_text(
                    ctx,
                    level,
                    item_height * (idx - int(self.state[level])) + padding_top + 70,
                    Path(val).stem,
                    height=item_height,
                    font_color=text_color,
                    background_color=bg_color,
                    font_size_percentage=1,
                    center_vertically=True,
                    center_horizontally=True,
                    rectangle_padding=1,
                )
            elif isinstance(val, dict) and idx - 2 <= self.state[level] <= idx + 2:
                show_text(
                    ctx,
                    level,
                    item_height * (idx - int(self.state[level])) + padding_top + 70,
                    key,
                    height=item_height,
                    font_color=text_color,
                    background_color=bg_color,
                    font_size_percentage=1,
                    center_vertically=True,
                    center_horizontally=True,
                    rectangle_padding=1,
                )
                if int(self.state[level]) == idx:
                    self.nested_draw(ctx, val, level=level + 1, max_height=max_height)

    def get_preset_path(self, preset):
        chosen_folder = None
        if 0 <= self.state[0] < 1:
            chosen_folder = definitions.FACTORY_PATCHES_FOLDER
        elif 1 <= self.state[0] < 2:
            chosen_folder = definitions.THIRD_PARTY_PATCHES_FOLDER
        elif 2 <= self.state[0] < 3:
            chosen_folder = definitions.USER_PATCHES_FOLDER
        return (chosen_folder or "") + "/" + preset

    def update_display(self, ctx, w, h):
        if self.browser_active and len(self.app.steps_held) != 0:
            self.nested_draw(ctx, self.browser_tree(), level=0, max_height=h)
            show_text(
                ctx,
                0,
                15,
                "Save to Current",
                height=15,
                font_color=definitions.WHITE,
            )
            show_text(
                ctx,
                1,
                15,
                "Save to New",
                height=15,
                font_color=definitions.WHITE,
            )
            show_text(
                ctx,
                2,
                15,
                "Rename",
                height=15,
                font_color=definitions.WHITE,
            )
            for column, label in ((3, "Copy"), (4, "Paste"), (5, "Swap With Copy")):
                show_text(ctx, column, 15, label, height=15, font_color=definitions.WHITE)
            show_text(
                ctx,
                6,
                15,
                "Set All to Current",
                height=15,
                font_color=definitions.WHITE,
            )
            show_text(
                ctx,
                7,
                15,
                "Save All to New",
                height=15,
                font_color=definitions.WHITE,
            )
        else:
            for instrument_idx, instrument in enumerate(self.app.instruments):
                for index in range(8):
                    preset_name = [self.slot_label(instrument, index)]
                    
                    instrument_info = self.app.instrument_selection_mode.instruments_info[instrument_idx]
                    instrument_short_name = instrument_info["instrument_short_name"]
                    font_color = instrument_info["color"]
                    
                    if (
                        index == self.last_pad_in_column_pressed[instrument_short_name][0]
                        and instrument_idx == self.last_pad_in_column_pressed[instrument_short_name][1]
                    ):
                        font_color = definitions.WHITE
                    show_text(
                        ctx,
                        instrument_idx,
                        15 + 15*index,
                        f"{preset_name[-1]}",
                        height=15,
                        font_color=font_color,
                    )
                    
            
    def set_knob_postions(self):
        """Point the browser's knobs at the current slot's preset, and select it."""
        self._point_knobs_at_slot()
        self.current_address = self.selected_address()

    def selected_address(self):
        """The preset the browser's knobs point at, walking the tree down the
        selected entry of each level: a mono2k sound id, or a Surge patch path
        without .fxp. None when the selection ends on a folder.

        Worked out when the knobs move, not while drawing: the address used to
        be set by update_display, so a button or pad release right after a
        turn used the address from before it (and none with the display off)."""
        browsing_m2k = self.m2k_instrument(self.get_current_instrument_short_name_helper()) is not None
        level = self.browser_tree()
        for depth in range(len(self.state)):
            if not isinstance(level, dict):
                return None
            entries = list(level.values())
            idx = int(self.state[depth])
            if not 0 <= idx < len(entries):
                return None
            entry = entries[idx]
            if isinstance(entry, str):
                return entry if browsing_m2k else os.path.splitext(self.get_preset_path(entry))[0]
            level = entry
        return None

    def _point_knobs_at_slot(self):
        instrument_short_name = (
            self.app.instrument_selection_mode.get_current_instrument_short_name()
        )
        if self.m2k_instrument(instrument_short_name) is not None:
            # Open the browser on the slot's sound: walk its id down the tree
            sound_id = self.m2k_presets[instrument_short_name][self.current_slot(instrument_short_name)]
            for idx in range(len(self.state)):
                self.state[idx] = 0
            level = self.m2k_sounds.tree()
            for idx, piece in enumerate((sound_id or "").split("/")):
                if not isinstance(level, dict) or piece not in level or idx >= len(self.state):
                    break
                self.state[idx] = list(level).index(piece)
                level = level[piece]
            return
        preset_number = self.last_pad_in_column_pressed[instrument_short_name][0]
        preset_address = self._resolve_preset(self.presets[instrument_short_name][preset_number])

        address_array = (
            preset_address.replace(definitions.FACTORY_PATCHES_FOLDER, "")
            .replace(definitions.THIRD_PARTY_PATCHES_FOLDER, "")
            .replace(definitions.USER_PATCHES_FOLDER, "")[1:]
            .split("/")
        )
        # address_array[-1] = address_array[-1] + ".fxp"
        level = None

        try:
            if definitions.FACTORY_PATCHES_FOLDER in preset_address:
                self.state[0] = 0
                level = self.patches["Factory"]
            elif definitions.THIRD_PARTY_PATCHES_FOLDER in preset_address:
                self.state[0] = 1
                level = self.patches["Third Party"]
            elif definitions.USER_PATCHES_FOLDER in preset_address:
                self.state[0] = 2
                level = self.patches["User"]

            for idx, piece in enumerate(address_array):
                if level is None:
                    break
                self.state[idx + 1] = list(level).index(piece)
                level = level[piece]  # who knows what this line does? But it works!
        except Exception as e:
            log.exception(f"ERROR in preset_selection_mode set_knob_positions() at {preset_address}")

    def on_button_pressed(self, button_name):
        if button_name == push2_python.constants.BUTTON_SELECT:
            self.select_button_held = True
            return True

        elif button_name in [
            push2_python.constants.BUTTON_LEFT,
            push2_python.constants.BUTTON_RIGHT,
        ]:
            show_prev, show_next = self.has_prev_next_pages()
            if button_name == push2_python.constants.BUTTON_LEFT and show_prev:
                self.prev_page()
            elif button_name == push2_python.constants.BUTTON_RIGHT and show_next:
                self.next_page()
            return True
        
        elif button_name == push2_python.constants.BUTTON_UPPER_ROW_1 and self.m2k_instrument(
            self.get_current_instrument_short_name_helper()
        ) is not None:
            # "Save to Current": the track's sound into its slot
            instrument = self.m2k_instrument(self.get_current_instrument_short_name_helper())
            self.save_m2k_slot(instrument)
            self.app.add_display_notification(f"{instrument.name}: saved to slot {self.current_slot(instrument.name) + 1}")
            return True

        elif button_name == push2_python.constants.BUTTON_UPPER_ROW_2 and self.m2k_instrument(
            self.get_current_instrument_short_name_helper()
        ) is not None:
            # "Save to New": the track's sound as a new user preset, and its slot named after it
            instrument = self.m2k_instrument(self.get_current_instrument_short_name_helper())
            sound = m2k_state.capture(instrument.osc["client"], self.m2k_sounds)
            if sound is not None and self.m2k_sounds.user_folder:
                sound_id = self.m2k_sounds.save_user(sound)
                slot = self.current_slot(instrument.name)
                self.m2k_presets[instrument.name][slot] = sound_id
                self.save_m2k_presets()
                self.save_m2k_slot(instrument, slot)
                self.app.add_display_notification(f"Saved {sound_id.split('/')[-1]}")
            return True

        elif button_name == push2_python.constants.BUTTON_UPPER_ROW_1:
            # "Save to Current": the track's sound saved as the slot's state,
            # named after the browsed preset when the browser is open
            instrument_short_name = (
                self.app.instrument_selection_mode.get_current_instrument_short_name()
            )
            self.name_slot_after_browsed_preset(instrument_short_name)
            if len(self.app.steps_held) != 0:
                self.save_pad_to_state()
            return True
            
            
        elif button_name == push2_python.constants.BUTTON_UPPER_ROW_3:
            self.start_rename()
            return True

        elif button_name in (
            push2_python.constants.BUTTON_UPPER_ROW_4,
            push2_python.constants.BUTTON_UPPER_ROW_5,
            push2_python.constants.BUTTON_UPPER_ROW_6,
        ) and self.browser_active and len(self.app.steps_held) != 0:
            # Copy, Paste, Swap With Copy: only while their labels show (a pad is held)
            if button_name == push2_python.constants.BUTTON_UPPER_ROW_4:
                self.copy_slot()
            elif button_name == push2_python.constants.BUTTON_UPPER_ROW_5:
                self.paste_slot()
            else:
                self.swap_with_copy()
            return True

        elif button_name == push2_python.constants.BUTTON_UPPER_ROW_7 and self.m2k_instrument(
            self.get_current_instrument_short_name_helper()
        ) is not None:
            # Name the slot after the browsed sound (mono2k's own list, not Surge's)
            instrument_short_name = self.get_current_instrument_short_name_helper()
            if self.current_address:
                self.m2k_presets[instrument_short_name][self.current_slot(instrument_short_name)] = self.current_address
                self.save_m2k_presets()
            return True

        elif button_name == push2_python.constants.BUTTON_UPPER_ROW_7:
            self.name_slot_after_browsed_preset(
                self.app.instrument_selection_mode.get_current_instrument_short_name()
            )
            return True
        
        elif button_name == push2_python.constants.BUTTON_DELETE:
            self.reset_slot()
            return True

        elif button_name == push2_python.constants.BUTTON_PLAY:
            self.app.metro_sequencer_mode.toggle_playback()
            return True

    def name_slot_after_browsed_preset(self, instrument_short_name):
        """Give the track's current Surge slot the browsed preset's name, and
        save presets.json. Only while the browser is open on a preset:
        current_address otherwise still holds whatever was browsed last (or
        None), and the slot was renamed after that."""
        if not (self.browser_active and self.current_address):
            return False
        self.presets[instrument_short_name][self.current_slot(instrument_short_name)] = self.current_address
        self.save_presets()
        return True

    def on_button_released(self, button_name):
        if button_name == push2_python.constants.BUTTON_SELECT:
            self.select_button_held = False
            return True

    # The track encoders stop here: the sequencer under this page took a held
    # slot's pad for a held step, and wrote or cleared that step's p-locks
    def on_encoder_touched(self, encoder_name):
        return True if encoder_name in push2_constants.TRACK_ENCODERS else None

    def on_encoder_released(self, encoder_name):
        return True if encoder_name in push2_constants.TRACK_ENCODERS else None

    def on_encoder_rotated(self, encoder_name, increment):
        if self.browser_active:
            self._browsed = True
        try:
            encoder_idx = push2_constants.TRACK_ENCODERS.index(encoder_name)

            current_dict = self.browser_tree()
            for level in range(encoder_idx):
                for idx, entry in enumerate(current_dict.values()):
                    if int(self.state[level]) == idx:
                        if isinstance(entry, dict):
                            current_dict = entry

            if (
                0
                <= self.state[encoder_idx] + increment * 0.1
                < len(current_dict.keys())
            ):
                if int(self.state[encoder_idx] + increment * 0.1) != int(
                    self.state[encoder_idx]
                ):
                    # A new entry here: every deeper level starts at its top
                    for idx in range(encoder_idx + 1, len(self.state)):
                        self.state[idx] = 0

                self.state[encoder_idx] += increment * 0.1
                self.current_address = self.selected_address()
            return True

        except ValueError:
            return None  # Encoder not in list

    def send_osc(self, *args, instrument_shortname=None):
        instrument = self.app.instruments.get(
            instrument_shortname or self.app.osc_mode.get_current_instrument_short_name_helper(), None
        )
        # print(instrument_shortname, instrument)
        if instrument:
            return instrument.send_message(*args)

    def get_instrument_color_helper(self, i):
        return self.app.instrument_selection_mode.get_instrument_color(i)