"""Which of the Push's buttons are lit while a menu has them to itself.

A menu such as the Wi-Fi one handles every button, so only those it can use right
now should be lit. The modes under it keep setting their own lights, though, some
of them at any moment (a held step, a device's locks). ``ButtonLights`` stands
between the modes and the Push: while a menu is up it remembers what they set
without sending it, and shows that again when the menu closes.
"""
from __future__ import annotations

from typing import Any, Iterable

import definitions


class ButtonLights:
    def __init__(self, buttons: Any) -> None:
        self._names = list(buttons.available_names)
        self._send = buttons.set_button_color
        self._modes: dict[str, tuple[tuple[Any, ...], dict[str, Any]]] = {}    # what the modes last set
        self._menu: dict[str, Any] | None = None                              # what's shown for a menu
        buttons.set_button_color = self._set

    def _set(self, name: str, *args: Any, **kwargs: Any) -> None:
        self._modes[name] = (args, kwargs)
        if self._menu is None:
            self._send(name, *args, **kwargs)

    def _modes_light(self, name: str) -> tuple[tuple[Any, ...], dict[str, Any]]:
        return self._modes.get(name, ((definitions.BLACK,), {}))

    def show_only(self, colors: dict[str, str], keep: Iterable[str] = ()) -> None:
        """Light just these buttons, and those in ``keep`` as their modes have them.
        Cheap to call every frame: only what changed is sent."""
        if self._menu is None:
            self._menu = {}
        for name in self._names:
            light = self._modes_light(name) if name in keep else ((colors.get(name, definitions.BLACK),), {})
            if self._menu.get(name) != light:
                self._menu[name] = light
                self._send(name, *light[0], **light[1])

    def show_all(self) -> None:
        """The menu is closed: the modes' own lights again."""
        if self._menu is None:
            return
        self._menu = None
        for name in self._names:
            args, kwargs = self._modes_light(name)
            self._send(name, *args, **kwargs)

    def forget_shown(self) -> None:
        """The Push was plugged in again: whatever it showed is gone."""
        if self._menu is not None:
            self._menu = {}
