from __future__ import annotations

import fnmatch
from typing import Any, Callable


class Handler:
    """python-osc's Handler: cc_client.py calls handlers_for_address() itself and reads these."""

    def __init__(self, _callback: Callable, _args: Any, _needs_reply_address: bool = False):
        self.callback = _callback
        self.args = _args
        self.needs_reply_address = _needs_reply_address


class Dispatcher:
    def __init__(self):
        self._map: dict[str, list[Handler]] = {}
        self._default: Handler | None = None

    def map(self, address, handler, *args, needs_reply_address=False):
        self._map.setdefault(address, []).append(Handler(handler, list(args), needs_reply_address))

    def unmap(self, address, handler, *args, needs_reply_address=False):
        self._map[address] = [h for h in self._map.get(address, []) if h.callback is not handler]

    def set_default_handler(self, handler, needs_reply_address=False):
        self._default = Handler(handler, [], needs_reply_address)

    def handlers_for_address(self, address):
        out = []
        for pattern, handlers in self._map.items():
            if pattern == address or (any(c in pattern for c in "*?[") and fnmatch.fnmatchcase(address, pattern)):
                out += handlers
        if not out and self._default is not None:
            out = [self._default]
        return out

    def call_handlers_for_packet(self, address, *osc_args):
        for h in self.handlers_for_address(address):
            if h.args:
                h.callback(address, h.args, *osc_args)
            else:
                h.callback(address, *osc_args)
