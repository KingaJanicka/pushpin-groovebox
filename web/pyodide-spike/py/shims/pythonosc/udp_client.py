from __future__ import annotations

from . import _echo, _values, deliver


class SimpleUDPClient:
    def __init__(self, address, port, allow_broadcast=False, family=None):
        self.address = address
        self.port = int(port)

    def send_message(self, address, value):
        import pushpin_bridge

        args = tuple(value) if isinstance(value, (list, tuple)) else (value,)
        pushpin_bridge.osc_send(self.port, address, list(args))
        out = _echo.get(self.port)
        if out is None:
            return
        values = _values[self.port]
        if address.startswith("/q/"):
            asked = address[2:]
            if asked in values:
                deliver(out, asked, *values[asked])
        elif args != (None,):
            values[address] = args
            deliver(out, address, *args)
