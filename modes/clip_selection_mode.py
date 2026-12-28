import definitions
import push2_python
import json
import os
import logging
import time

log = logging.getLogger("clip_selection_mode")
from controllers import push2_constants
from sequencer.sequencer_metro import clip_filename
from user_interface.display_utils import show_text
from utilities.atomic_json import write_json_atomic

# log.setLevel(level=logging.DEBUG)


# Holding a clip's pad this long (seconds) shows the clip names and what the
# upper buttons do to the held clip
PAD_LONG_PRESS_SECONDS = 0.5
HELD_CLIP_BUTTONS = {
    push2_python.constants.BUTTON_UPPER_ROW_3: (2, "Rename"),
    push2_python.constants.BUTTON_UPPER_ROW_4: (3, "Copy"),
    push2_python.constants.BUTTON_UPPER_ROW_5: (4, "Paste"),
    push2_python.constants.BUTTON_UPPER_ROW_6: (5, "Swap With Copy"),
}


def has_locks(text):
    """Whether a clip (its file's text, or None) has any parameter lock."""
    if text is None:
        return False
    state = json.loads(text)
    return (any(value is not None for step in state["locks"] for device in step for value in device)
            or any(page["locks"] for page in state.get("more_pages", ())))


def without_locks(text):
    state = json.loads(text)
    state["locks"] = [[[None] * len(device) for device in step] for step in state["locks"]]
    for page in state.get("more_pages", ()):
        page["locks"] = []
    return json.dumps(state)


class ClipSelectionMode(definitions.PyshaMode):

    xor_group = "pads"

    clips = []
    last_pad_in_column_pressed = {}
    # track -> its 8 clips' names (None: not named). Not in the clips' own
    # files, so an empty clip can have one. The updater keeps seq_*.json.
    clip_names = {}
    clip_names_filename = "seq_clip_names.json"
    # What Copy took: {"track", "clip", "engine", "name", "text"}. Paste uses the
    # clip as it was copied; Swap With Copy the place it's from.
    clipboard = None
    # What DELETE removed, for DELETE again: (track, clip) -> the same, until
    # something else is put in the clip
    deleted_clips = {}
    # The clip whose pad is held, (track, clip), since when, and whether for
    # long enough to show the buttons
    held_clip = None
    _pad_down_at = None
    held_long = False

    def initialize(self, settings=None):
        self.clips = [[False] * 8 for _ in range(8)]
        for idx, instrument_short_name in enumerate(
            self.get_all_distinct_instrument_short_names_helper()
        ):
            self.last_pad_in_column_pressed[instrument_short_name] = (0, idx)
        self.deleted_clips = {}
        self.load_clip_names()

    # -------------------------------------------------------------- clip names

    def load_clip_names(self):
        self.clip_names = {}
        try:
            with open(self.clip_names_filename) as f:
                saved = json.load(f)
        except FileNotFoundError:
            return
        except (OSError, ValueError) as e:
            log.warning("could not read %s: %s", self.clip_names_filename, e)
            return
        if isinstance(saved, dict):
            self.clip_names = {
                track: [name if isinstance(name, str) else None for name in (names + [None] * 8)[:8]]
                for track, names in saved.items() if isinstance(names, list)
            }

    def clip_name(self, track, clip):
        names = self.clip_names.get(track)
        return names[clip] if names else None

    def set_clip_name(self, track, clip, name):
        """Name a clip (None: no name) and save the names."""
        if self.clip_name(track, clip) == name:
            return
        self.clip_names.setdefault(track, [None] * 8)[clip] = name
        try:
            write_json_atomic(self.clip_names_filename, self.clip_names, indent=1)
        except (OSError, TypeError, ValueError) as e:
            log.warning("could not save %s: %s", self.clip_names_filename, e)

    def clip_label(self, track, column, clip):
        """What the display shows for a clip."""
        return self.clip_name(track, clip) or (f"Clip {clip + 1}" if self.clips[clip][column] else "-")

    # --------------------------------------------- rename, copy, paste and swap

    def sequencer(self, track):
        return self.app.metro_sequencer_mode.instrument_sequencers[track]

    def engine_name(self, track):
        return getattr(self.app.instruments.get(track), "active_engine_name", None)

    def read_clip(self, track, clip):
        """A clip as it is now: the one its track is on is saved first."""
        sequencer = self.sequencer(track)
        if self.last_pad_in_column_pressed[track][0] == clip:
            sequencer.save_state(clip=clip)
        return sequencer.read_clip(clip)

    def replace_clip(self, track, clip, text, name):
        """Write a clip, and play it if its track is on it."""
        self.deleted_clips.pop((track, clip), None)
        sequencer = self.sequencer(track)
        sequencer.write_clip(clip, text)
        self.set_clip_name(track, clip, name)
        if self.last_pad_in_column_pressed[track][0] == clip:
            sequencer.load_state(clip=clip)

    def rename_clip(self):
        """Upper button 3: name the held clip on the Push."""
        track, clip = self.held_clip
        current = self.clip_name(track, clip)
        # The editor gets the pad's release, so the hold ends here
        self.forget_held_clip()

        def rename(new_name):
            self.set_clip_name(track, clip, new_name)
            self.app.add_display_notification(f"Renamed to {new_name}")

        self.app.rename_mode.start(
            f"Rename {track} clip {clip + 1}" + (f": {current}" if current else ""),
            current or f"Clip {clip + 1}",
            rename,
            cancel_button=push2_python.constants.BUTTON_UPPER_ROW_3,
        )

    def copy_clip(self):
        """Upper button 4: copy the held clip as it is now."""
        track, clip = self.held_clip
        self.clipboard = self.clip_as_copied(track, clip)
        return f"Copied {track} clip {clip + 1}"

    def clip_as_copied(self, track, clip):
        return {
            "track": track, "clip": clip, "engine": self.engine_name(track),
            "name": self.clip_name(track, clip), "text": self.read_clip(track, clip),
        }

    def paste_clip(self):
        """Upper button 5: the copied clip into the held one."""
        if self.clipboard is None:
            return "Nothing copied yet"
        return self.paste_into(self.clipboard, *self.held_clip)

    def paste_into(self, copied, track, clip):
        """A copied clip (clip_as_copied) into this one. On another synth its
        parameter locks would turn unrelated controls, so they stay behind (as
        they do when a track changes engine)."""
        text, note = copied["text"], ""
        if copied["engine"] != self.engine_name(track) and has_locks(text):
            text, note = without_locks(text), " without its locks (another synth)"
        self.replace_clip(track, clip, text, copied["name"])
        return f"Pasted into {track} clip {clip + 1}{note}"

    def swap_with_copy(self):
        """Upper button 6: exchange the held clip with the one that was copied."""
        if self.clipboard is None:
            return "Nothing copied yet"
        try:
            return self.swap_clips(self.held_clip, (self.clipboard["track"], self.clipboard["clip"]))
        except definitions.ActionRefused as e:
            return str(e)

    def swap_problem(self, a, b):
        """Why two clips can't be swapped, or None."""
        if a == b:
            return "This is the copied clip"
        if self.engine_name(a[0]) != self.engine_name(b[0]) and any(
                has_locks(self.read_clip(*place)) for place in (a, b)):
            return "Can't swap locks between different synths"
        return None

    def swap_clips(self, a, b):
        """Exchange two clips and their names (a and b: (track, clip))."""
        problem = self.swap_problem(a, b)
        if problem:
            raise definitions.ActionRefused(problem)
        texts = [self.read_clip(*a), self.read_clip(*b)]
        names = [self.clip_name(*a), self.clip_name(*b)]
        self.replace_clip(*a, texts[1], names[1])
        self.replace_clip(*b, texts[0], names[0])
        return f"Swapped {a[0]} clip {a[1] + 1} with {b[0]} clip {b[1] + 1}"

    def select_clip(self, track, clip):
        """Put the track on the clip, as its pad does."""
        column = self.last_pad_in_column_pressed[track][1]
        if self.last_pad_in_column_pressed[track][0] != clip:
            self.switch_clip(track, (clip, column))
        self.refresh_pads()
        return f"{track} plays clip {clip + 1}"

    def refresh_pads(self):
        """The clip grid, if it's on the pads; else whatever is."""
        self.list_clips()
        if self.app.is_mode_active(self):
            self.update_pads()
        else:
            self.app.pads_need_update = True

    def delete_clip(self, track, clip):
        """DELETE: empty a clip and drop its name. On a clip that's still
        empty since, DELETE brings back what was in it."""
        text, name = self.read_clip(track, clip), self.clip_name(track, clip)
        removed = self.deleted_clips.get((track, clip))
        if text is None and removed is not None:
            text = removed["text"]
            if removed["engine"] != self.engine_name(track) and has_locks(text):
                text = without_locks(text)           # (changing engine drops a track's locks)
            self.replace_clip(track, clip, text, removed["name"])
            return f"Restored {track} clip {clip + 1}"
        if text is None and name is None:
            return f"{track} clip {clip + 1} is already empty"
        self.sequencer(track).delete_state(clip=clip)
        self.set_clip_name(track, clip, None)
        self.deleted_clips[(track, clip)] = {"text": text, "name": name, "engine": self.engine_name(track)}
        return f"Deleted {track} clip {clip + 1}. DELETE again to undo"

    def forget_held_clip(self):
        self.held_clip = None
        self._pad_down_at = None
        self.held_long = False

    def check_for_delayed_actions(self, now=None):
        """A clip's pad held long enough shows the names and the buttons."""
        if self.held_clip is None or self.held_long:
            return
        now = time.monotonic() if now is None else now
        self.held_long = now - self._pad_down_at >= PAD_LONG_PRESS_SECONDS

    def update_display(self, ctx, w, h):
        if not self.held_long or self.held_clip is None:
            return
        # Over the device page, down to the tracks' names
        ctx.set_source_rgb(0, 0, 0)
        ctx.rectangle(0, 0, w, h - 20)
        ctx.fill()
        for column, label in HELD_CLIP_BUTTONS.values():
            show_text(ctx, column, 0, label, height=15, font_color=definitions.WHITE)
        names = self.get_all_distinct_instrument_short_names_helper()
        for column, track in enumerate(list(names)[:8]):
            color = self.app.instrument_selection_mode.instruments_info[column]["color"]
            for clip in range(8):
                held = self.held_clip == (track, clip)
                current = self.last_pad_in_column_pressed[track][0] == clip
                show_text(
                    ctx, column, 19 + 15 * clip, self.clip_label(track, column, clip), height=15,
                    font_color=definitions.BLACK if held else definitions.WHITE if current else color,
                    background_color=definitions.YELLOW if held else None,
                )

    def new_instrument_selected(self):
        self.app.pads_need_update = True
        self.app.buttons_need_update = True

    def should_be_enabled(self):
        return True

    def list_clips(self):
        """Which clips have a saved file: clips[clip][column]. Asks for each
        track's own clip files instead of parsing every seq_metro_*.json name,
        where one unexpected file (a clip past 7, a name with "_") raised and
        hid every clip after it."""
        self.clips = [[False] * 8 for _ in range(8)]
        names = self.get_all_distinct_instrument_short_names_helper()
        for column, instrument_short_name in enumerate(list(names)[:8]):
            for clip in range(8):
                self.clips[clip][column] = os.path.exists(clip_filename(instrument_short_name, clip))

    def activate(self):
        # Every track's sequence into its clip first, so the grid shows it
        self.app.metro_sequencer_mode.save_sequences()
        self.list_clips()
        self.update_pads()

        self.push.buttons.set_button_color(
            push2_constants.BUTTON_DELETE, definitions.WHITE
        )

    def deactivate(self):
        self.forget_held_clip()
        self.app.push.pads.set_all_pads_to_color(color=definitions.BLACK)
        self.push.buttons.set_button_color(
            push2_constants.BUTTON_DELETE, definitions.BLACK
        )
        self.push.buttons.set_button_color(
            push2_python.constants.BUTTON_LEFT, definitions.BLACK
        )
        self.push.buttons.set_button_color(
            push2_python.constants.BUTTON_RIGHT, definitions.BLACK
        )
        self.app.buttons_need_update = True
        self.app.pads_need_update = True
        # self.save_all_presets_to_state()
        for instrument_shortname, instrument in self.app.instruments.items():
            try:
                instrument.update_current_devices()
            except Exception:
                log.exception("could not refresh %s's devices", instrument_shortname)

    def update_buttons(self):
        # Deletes the current (or held) clip
        self.push.buttons.set_button_color(push2_constants.BUTTON_DELETE, definitions.WHITE)
        # One page of clips: nothing to page through
        self.push.buttons.set_button_color(push2_python.constants.BUTTON_LEFT, definitions.BLACK)
        self.push.buttons.set_button_color(push2_python.constants.BUTTON_RIGHT, definitions.BLACK)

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
                base_color = instrument_info["color"]
                if self.clips[i][j] == True:
                    cell_color = f"{base_color}_darker1"
                elif self.clips[i][j] == False:
                    cell_color = definitions.BLACK
                
                if (
                    i == self.last_pad_in_column_pressed[instrument_short_name][0]
                    and j == self.last_pad_in_column_pressed[instrument_short_name][1]
                ):
                    cell_color = base_color

                row_colors.append(cell_color)
            color_matrix.append(row_colors)
        self.push.pads.set_pads_color(color_matrix)

    def switch_clip(self, track, pad_ij):
        """Put the track on the clip of pad ``pad_ij``."""
        sequencer = self.sequencer(track)
        # A recording goes into the clip it was played in
        self.app.live_record.clip_leaving(track)
        # Keep the clip being left: switching used to drop its unsaved edits
        sequencer.save_state(clip=self.last_pad_in_column_pressed[track][0])
        self.last_pad_in_column_pressed[track] = pad_ij
        self.list_clips()
        sequencer.load_state(clip=pad_ij[0])

    def load_matching_clip(self, track, pad_ij):
        """SHIFT + a preset slot (the Presets page): the track's clip of the same number."""
        if self.last_pad_in_column_pressed[track] != pad_ij:
            self.switch_clip(track, pad_ij)

    def on_pad_pressed(self, pad_n, pad_ij, velocity):
        selected_pad_instrument_shortname = None
        for idx, instrument_short_name in enumerate(
            self.get_all_distinct_instrument_short_names_helper()
        ):
            if idx == pad_ij[1]:
                selected_pad_instrument_shortname = instrument_short_name

        self.switch_clip(selected_pad_instrument_shortname, pad_ij)
        self.update_pads()
        if self.app.shift_held:
            # SHIFT + clip: the track's preset slot of the same number too
            self.app.shift_combo_used = True
            self.app.preset_selection_mode.load_matching_preset(selected_pad_instrument_shortname, pad_ij)
            self.app.add_display_notification(f"Clip and preset {pad_ij[0] + 1}")

        self.held_clip = (selected_pad_instrument_shortname, pad_ij[0])
        self._pad_down_at = time.monotonic()
        self.held_long = False

        return True  # Prevent other modes to get this event

    def on_pad_released(self, pad_n, pad_ij, velocity):
        # (with two pads held, the one pressed last is the held clip)
        names = list(self.get_all_distinct_instrument_short_names_helper())
        if self.held_clip is not None and self.held_clip == (names[pad_ij[1]], pad_ij[0]):
            self.forget_held_clip()
        return True  # Prevent other modes to get this event

    def on_button_pressed(self, button_name):
        if button_name in (push2_python.constants.BUTTON_LEFT, push2_python.constants.BUTTON_RIGHT):
            return True  # (one page of clips: nothing to page through)

        elif button_name in HELD_CLIP_BUTTONS and self.held_long and self.held_clip is not None:
            # Only while their labels show; otherwise they're the device page's
            if button_name == push2_python.constants.BUTTON_UPPER_ROW_3:
                self.rename_clip()
                return True
            action = {
                push2_python.constants.BUTTON_UPPER_ROW_4: self.copy_clip,
                push2_python.constants.BUTTON_UPPER_ROW_5: self.paste_clip,
                push2_python.constants.BUTTON_UPPER_ROW_6: self.swap_with_copy,
            }[button_name]
            try:
                message = action()
            except (OSError, ValueError, KeyError, TypeError) as e:     # (a disk or file problem)
                log.warning("%s failed: %s", HELD_CLIP_BUTTONS[button_name][1], e)
                message = f"{HELD_CLIP_BUTTONS[button_name][1]} failed"
            self.list_clips()
            self.update_pads()
            self.app.add_display_notification(message)
            return True

        elif button_name == push2_python.constants.BUTTON_PLAY:
            self.app.metro_sequencer_mode.toggle_playback()

        elif button_name == push2_python.constants.BUTTON_DELETE:
            # The clip whose pad is held, on any track; else the selected track's
            track = self.app.instrument_selection_mode.get_current_instrument_short_name()
            clip = self.last_pad_in_column_pressed[track][0]
            if self.held_clip is not None:
                track, clip = self.held_clip
            try:
                message = self.delete_clip(track, clip)
            except (OSError, ValueError, KeyError, TypeError) as e:
                log.warning("could not delete %s clip %s: %s", track, clip, e)
                message = "Delete failed"
            self.list_clips()
            self.app.pads_need_update = True
            self.app.add_display_notification(message)
            return True
