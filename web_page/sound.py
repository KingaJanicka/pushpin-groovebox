"""The web page's sound editor: a track's device pages, as the Push shows them,
and setting a control on them.

It edits what the track plays now, as the encoders do: the sound in the slot
the track is on, saved into that slot the way the Push's edits are. A control
is named by its path, [device, page, position] and, inside a switch or a
group, the position in what it shows; with its label, so a page that changed
in between (another sound, another switch group) is noticed.
"""
from __future__ import annotations

import logging
import math
from typing import Any

import definitions
from osc_controls import (
    ControlSpacer, OSCControl, OSCControlMacro, OSCControlMenu, OSCControlSwitch, OSCGroup, OSCSpacerAddress,
)

log = logging.getLogger(__name__)


def refused(text: str) -> definitions.ActionRefused:
    return definitions.ActionRefused(text)


def devices(app: Any, track: str) -> list[Any]:
    """The track's device pages: the first instrument page's, then the second's."""
    instrument = app.instruments[track]
    seen, out = set(), []
    for device in list(instrument.current_devices) + list(getattr(instrument, "devices_modulation", []) or []):
        if id(device) not in seen:
            seen.add(id(device))
            out.append(device)
    return out


def _children(control: Any) -> list[Any]:
    if isinstance(control, OSCControlSwitch):
        group = control.get_active_group()
        return list(group.controls) if group is not None else []
    if isinstance(control, OSCGroup):
        return list(control.controls)
    return []


def describe_control(control: Any, path: list[int]) -> dict[str, Any] | None:
    """What the page draws for a control, or None for a spacer."""
    if isinstance(control, (ControlSpacer, OSCSpacerAddress)) or control is None:
        return None
    base = {"path": path, "label": control.label or ""}
    if isinstance(control, OSCControlSwitch):
        return {**base, "kind": "switch", "title": getattr(control, "menu_label", None) or "",
                "items": [g.label for g in control.groups], "index": int(control.value),
                "children": _describe_list(_children(control), path)}
    if isinstance(control, OSCGroup):
        return {**base, "kind": "group", "children": _describe_list(_children(control), path)}
    if isinstance(control, OSCControlMenu):
        index = math.floor(control.value) if control.value is not None else 0
        return {**base, "kind": "menu", "title": getattr(control, "menu_label", None) or "",
                "items": [item.label for item in control.items], "index": index}
    if isinstance(control, OSCControlMacro):
        return {**base, "kind": "range", "min": 0.0, "max": 1.0, "value": float(control.value),
                "step": 0.001, "text": f"{round(control.value * 100)}%"}
    if isinstance(control, OSCControl):
        if control.quantized:
            step = control.step or (control.max - control.min) / 127
        else:
            step = (control.max - control.min) / 1000
        try:
            text = control.display_text(control.value)
        except Exception:
            text = str(round(control.value, 2))
        return {**base, "kind": "range", "min": control.min, "max": control.max,
                "value": float(control.value), "step": step, "text": text}
    return None


def _describe_list(controls: list[Any], path: list[int]) -> list[dict[str, Any]]:
    out = []
    for i, control in enumerate(controls):
        described = describe_control(control, path + [i])
        if described is not None:
            out.append(described)
    return out


def describe(app: Any, track: str, refresh: bool = False) -> dict[str, Any]:
    """The track's device pages. ``refresh``: ask the synth for every value
    first (they come back a moment later: the page asks again)."""
    if track not in app.instruments:
        raise refused("No such track")
    presets = app.preset_selection_mode
    out = []
    for d, device in enumerate(devices(app, track)):
        pages = getattr(device, "pages", None)
        entry = {"label": device.label, "editable": pages is not None, "pages": []}
        if pages is not None:
            if refresh:
                try:
                    device.query_all()
                except Exception:
                    log.warning("could not ask %s for its values", device.label, exc_info=True)
            entry["pages"] = [_describe_list(list(page), [d, p]) for p, page in enumerate(pages)]
        out.append(entry)
    slot = presets.current_slot(track)
    return {"track": track, "slot": slot, "sound": presets.slot_label(track, slot),
            "engine": "mono2k" if presets.slot_kind(track) == "mono2k" else "Surge", "devices": out}


def find(app: Any, track: str, path: Any) -> Any:
    if (not isinstance(path, list) or len(path) < 3 or any(type(i) is not int or i < 0 for i in path)):
        raise refused("No such control")
    try:
        device = devices(app, track)[path[0]]
        control = list(device.pages[path[1]])[path[2]]
        for i in path[3:]:
            control = _children(control)[i]
    except (IndexError, AttributeError, TypeError) as e:
        raise refused("That page changed: here it is again") from e
    return control


def set_control(app: Any, track: str, path: Any, label: Any, value: Any) -> str:
    if track not in app.instruments:
        raise refused("No such track")
    control = find(app, track, path)
    if not hasattr(control, "set_to") or (control.label or "") != label:
        raise refused("That page changed: here it is again")
    if isinstance(control, (OSCControlMenu, OSCControlSwitch)):
        if type(value) is not int:
            raise refused("No such choice")
    elif not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        raise refused("No such value")
    control.set_to(value)          # (the Push's display draws it from the control)
    return f"{control.label or 'Control'} set"
