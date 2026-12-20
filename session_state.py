"""Where you left off, for the next start (#253): the clip and preset slot each
track is on, its volumes and mutes, and the master volume.

Saved a moment after something changes, not only on exit: Pushpin is usually
switched off at the wall. Kept outside the checkout, beside the master bus's
knobs, so an update leaves it alone.
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any

from definitions import TRACK_NAMES_METRO
from master_bus import state_dir
from utilities.atomic_json import write_json_atomic

logger = logging.getLogger(__name__)

AUTOSAVE_SECONDS = 2.0
SLOTS = 8


def _position(value: Any) -> float | None:
    """A saved fader position, or None if it isn't one (0..1)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
        return None
    return float(value)


class SessionState:
    def __init__(self, app: Any, path: str | None = None) -> None:
        self.app = app
        self.path = path or os.path.join(state_dir(), "session.json")
        self._saved: dict[str, Any] | None = None
        self._autosave_at = 0.0

    # ---------------------------------------------------------------- saving

    def snapshot(self) -> dict[str, Any]:
        app = self.app
        tracks = list(app.instruments)
        return {
            "clips": self._slots(app.clip_selection_mode, tracks),
            "presets": self._slots(app.preset_selection_mode, tracks),
            "track_volumes": {name: app.volumes[idx * 2] for idx, name in enumerate(tracks)},
            # Only those that were turned: the others play at their sound's own level
            "synth_volumes": {
                name: instrument.instrument_global_volume for name, instrument in app.instruments.items()
                if instrument.global_volume_turned
            },
            "master_volume": app.master_volume,
            "mutes": {
                name: muted for name in tracks
                if (muted := [layer for layer, active in app.mute_mode.tracks_active.get(name, {}).items()
                              if not active])
            },
        }

    @staticmethod
    def _slots(mode: Any, tracks: list[str]) -> dict[str, int]:
        pressed = mode.last_pad_in_column_pressed
        return {name: int(pressed[name][0]) for name in tracks if name in pressed}

    def save(self) -> None:
        """Keep the state as it is now, if it isn't what's saved."""
        state = self.snapshot()
        if state == self._saved:
            return
        # (also if it can't be written: one warning a change, not one every time)
        self._saved = state
        try:
            write_json_atomic(self.path, state, indent=1)
        except (OSError, TypeError, ValueError) as e:
            logger.warning("could not save %s: %s", self.path, e)

    def autosave(self, now: float | None = None) -> None:
        """save(), at most every AUTOSAVE_SECONDS."""
        now = time.monotonic() if now is None else now
        if now - self._autosave_at < AUTOSAVE_SECONDS:
            return
        self._autosave_at = now
        self.save()

    # ------------------------------------------------------------- restoring

    def load(self) -> dict[str, Any]:
        try:
            with open(self.path) as f:
                state = json.load(f)
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            logger.warning("could not read %s, starting on the defaults: %s", self.path, e)
            return {}
        return state if isinstance(state, dict) else {}

    def restore(self) -> None:
        """Put back what was saved, before the clips and sounds are loaded. What's
        missing, or makes no sense, stays on its default."""
        state, app = self.load(), self.app
        tracks = list(app.instruments)

        def saved(key: str) -> dict[str, Any]:
            return state[key] if isinstance(state.get(key), dict) else {}

        for key, mode in (("clips", app.clip_selection_mode), ("presets", app.preset_selection_mode)):
            for column, name in enumerate(tracks):
                slot = saved(key).get(name)
                if type(slot) is int and 0 <= slot < SLOTS:
                    mode.last_pad_in_column_pressed[name] = (slot, column)

        volumes = list(app.volumes)
        for idx, name in enumerate(tracks):
            position = _position(saved("track_volumes").get(name))
            if position is not None:
                volumes[idx * 2] = volumes[idx * 2 + 1] = position
            position = _position(saved("synth_volumes").get(name))
            if position is not None:
                app.instruments[name].set_global_volume(position)
            muted = saved("mutes").get(name)
            if isinstance(muted, list) and name in app.mute_mode.tracks_active:
                for layer in TRACK_NAMES_METRO:
                    app.mute_mode.tracks_active[name][layer] = layer not in muted
        app.volumes = volumes                # (main() sends them once the volume node is up)
        position = _position(state.get("master_volume"))
        if position is not None:
            app.master_volume = position
        self._saved = state
