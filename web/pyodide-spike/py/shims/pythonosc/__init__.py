"""python-osc for the browser: in-page OSC between Pushpin and stand-in synths.

There is no UDP in a browser. A SimpleUDPClient's messages go to
``pushpin_bridge.osc_send`` (the page logs them), and, for a port the host has
paired with an ``echo(in_port, out_port)``, they are answered the way Surge XT
answers: every change, and every ``/q<address>`` query for a value it has been
sent, comes back to the out port's Dispatcher. That keeps Pushpin's device pages
showing the values you set, with no synth running.
"""

from __future__ import annotations

_servers: dict[int, "dispatcher.Dispatcher"] = {}  # out port -> dispatcher
_echo: dict[int, int] = {}  # client (in) port -> reply (out) port
_values: dict[int, dict[str, tuple]] = {}  # in port -> address -> last args


def echo(in_port: int, out_port: int) -> None:
    """Answer messages sent to in_port on out_port, as a Surge XT would."""
    _echo[int(in_port)] = int(out_port)
    _values.setdefault(int(in_port), {})


def deliver(port: int, address: str, *args) -> bool:
    d = _servers.get(int(port))
    if d is None:
        return False
    d.call_handlers_for_packet(address, *args)
    return True


from . import dispatcher, osc_server, udp_client  # noqa: E402,F401
