"""What the web page shows of the set, and what it can do to it: everything the
Push does to clips and preset slots (play, rename, copy, swap, delete), and
swapping a sound together with its clip between two places.

A place is [track name, number 0-7]. Each action returns what was done, in
words, or raises definitions.ActionRefused.
"""
from __future__ import annotations

from typing import Any

import definitions
from modes.clip_selection_mode import has_locks
from modes.rename_mode import CHARSET, MAX_LENGTH

SLOTS = 8


def tracks(app: Any) -> list[str]:
    return list(app.instruments)


def color(name: str | None) -> str:
    rgb = getattr(definitions, f"{(name or 'white').upper()}_RGB", definitions.WHITE_RGB)
    return "#%02x%02x%02x" % tuple(rgb)


def state(app: Any) -> dict[str, Any]:
    """The tracks, each with its 8 clips and 8 preset slots, as the page draws them."""
    clips, presets = app.clip_selection_mode, app.preset_selection_mode
    # Every track's sequence into its clip first, as opening the Clips page does
    app.metro_sequencer_mode.save_sequences()
    clips.list_clips()
    info = {i.get("instrument_short_name"): i for i in app.instrument_selection_mode.instruments_info}
    out = []
    for column, track in enumerate(tracks(app)[:8]):
        kind = presets.slot_kind(track)
        out.append({
            "name": track,
            "color": color(info.get(track, {}).get("color")),
            "engine": "mono2k" if kind == "mono2k" else "Surge",
            "clip": clips.last_pad_in_column_pressed[track][0],
            "slot": presets.current_slot(track),
            "clips": [{
                "name": clips.clip_name(track, n),
                "full": bool(clips.clips[n][column]),
                "restorable": (track, n) in clips.deleted_clips and not clips.clips[n][column],
            } for n in range(SLOTS)],
            "slots": [{
                "label": presets.slot_label(track, n),
                "empty": presets.slot_is_empty(track, n),
                "renamable": presets.rename_target(track, n) is not None,
                "kind": kind,
            } for n in range(SLOTS)],
        })
    return {
        "tracks": out,
        "playing": bool(getattr(app.metro_sequencer_mode, "sequencer_is_playing", False)),
        "name_length": MAX_LENGTH,
        "name_characters": CHARSET,
    }


# ------------------------------------------------------------------ checking

def place(app: Any, value: Any) -> tuple[str, int]:
    if (not isinstance(value, (list, tuple)) or len(value) != 2 or value[0] not in tracks(app)
            or type(value[1]) is not int or not 0 <= value[1] < SLOTS):
        raise definitions.ActionRefused("No such track or number")
    return value[0], value[1]


def name(value: Any, allow_empty: bool) -> str:
    if not isinstance(value, str):
        raise definitions.ActionRefused("A name has to be text")
    value = value.strip()
    if not value and not allow_empty:
        raise definitions.ActionRefused("The name is empty")
    if len(value) > MAX_LENGTH:
        raise definitions.ActionRefused(f"Names are at most {MAX_LENGTH} characters")
    if any(c not in CHARSET for c in value):
        raise definitions.ActionRefused("Names can have letters, digits, spaces and - + _ . # & ( )")
    return value


# ------------------------------------------------------------------- actions

async def run(app: Any, request: Any) -> str:
    if not isinstance(request, dict) or request.get("action") not in ACTIONS:
        raise definitions.ActionRefused("No such action")
    message = await ACTIONS[request["action"]](app, request)
    if request["action"] not in SAY_THEMSELVES:
        app.add_display_notification(message)
    return message


async def play_clip(app, r):
    return app.clip_selection_mode.select_clip(*place(app, r.get("place")))


async def rename_clip(app, r):
    track, clip = place(app, r.get("place"))
    new = name(r.get("name"), allow_empty=True) or None
    app.clip_selection_mode.set_clip_name(track, clip, new)
    return f"Renamed {track} clip {clip + 1}" if new else f"{track} clip {clip + 1} has no name now"


async def delete_clip(app, r):
    """As DELETE: empties the clip; on a clip deleted and still empty, brings it back."""
    mode = app.clip_selection_mode
    track, clip = place(app, r.get("place"))
    try:
        message = mode.delete_clip(track, clip).replace("DELETE again", "Delete again")
    finally:
        mode.refresh_pads()
    return message


async def copy_clip(app, r):
    mode = app.clip_selection_mode
    source, target = place(app, r.get("from")), place(app, r.get("to"))
    if source == target:
        raise definitions.ActionRefused("That's the same clip")
    message = mode.paste_into(mode.clip_as_copied(*source), *target)
    mode.refresh_pads()
    return message


async def swap_clips(app, r):
    mode = app.clip_selection_mode
    a, b = place(app, r.get("a")), place(app, r.get("b"))
    if a == b:
        raise definitions.ActionRefused("That's the same clip")
    message = mode.swap_clips(a, b)
    mode.refresh_pads()
    return message


async def play_sound(app, r):
    return app.preset_selection_mode.select_slot(*place(app, r.get("place")))


async def rename_sound(app, r):
    track, slot = place(app, r.get("place"))
    return app.preset_selection_mode.rename_slot_preset(track, slot, name(r.get("name"), allow_empty=False))


async def reset_sound(app, r):
    return app.preset_selection_mode.reset_slot_at(*place(app, r.get("place")))


async def copy_sound(app, r):
    return await app.preset_selection_mode.copy_slot_to(place(app, r.get("from")), place(app, r.get("to")))


async def swap_sounds(app, r):
    return await app.preset_selection_mode.swap_slots(place(app, r.get("a")), place(app, r.get("b")))


async def swap_sound_and_clip(app, r):
    """Two places trade their sound and their clip. Checked first, so that
    neither moves unless both can."""
    clips, presets = app.clip_selection_mode, app.preset_selection_mode
    a, b = place(app, r.get("a")), place(app, r.get("b"))
    if a == b:
        raise definitions.ActionRefused("That's the same place")
    problem = presets._places_problem((a, b))
    if problem is None and clips.engine_name(a[0]) != clips.engine_name(b[0]) and any(
            has_locks(clips.read_clip(*p)) for p in (a, b)):
        problem = "Can't swap locks between different synths"
    if problem:
        raise definitions.ActionRefused(problem)
    clips.swap_clips(a, b)
    try:
        await presets.swap_slots(a, b)
    except definitions.ActionRefused:
        clips.swap_clips(a, b)          # (back: the clips don't go without their sounds)
        raise
    finally:
        clips.refresh_pads()
    message = f"Swapped {a[0]} {a[1] + 1} with {b[0]} {b[1] + 1}: sounds and clips"
    app.add_display_notification(message)
    return message


ACTIONS = {
    "play_clip": play_clip, "rename_clip": rename_clip, "delete_clip": delete_clip,
    "copy_clip": copy_clip, "swap_clips": swap_clips,
    "play_sound": play_sound, "rename_sound": rename_sound, "reset_sound": reset_sound,
    "copy_sound": copy_sound, "swap_sounds": swap_sounds,
    "swap_sound_and_clip": swap_sound_and_clip,
}
# (these show what they did on the Push already)
SAY_THEMSELVES = {"rename_sound", "reset_sound", "copy_sound", "swap_sounds", "swap_sound_and_clip"}
