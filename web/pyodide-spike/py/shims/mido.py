"""mido for the browser: Message, and ports that go nowhere (yet).

Pushpin builds mido Messages for the synths and lists/opens MIDI ports for
external gear. With no synth in this spike, outgoing messages are only
counted and handed to pushpin_bridge.synth_midi (the page logs them).
Virtual ports opened through isobar show up in the port lists, as rtmidi's do.
"""

from __future__ import annotations

_virtual_ports: list[str] = []

_SPEC = {
    # type: (status nibble, fields)
    "note_off": (0x80, ("note", "velocity")),
    "note_on": (0x90, ("note", "velocity")),
    "polytouch": (0xA0, ("note", "value")),
    "control_change": (0xB0, ("control", "value")),
    "program_change": (0xC0, ("program",)),
    "aftertouch": (0xD0, ("value",)),
    "pitchwheel": (0xE0, ("pitch",)),
}
_BY_STATUS = {s: t for t, (s, _) in _SPEC.items()}
_SYSTEM = {0xF8: "clock", 0xFA: "start", 0xFB: "continue", 0xFC: "stop", 0xFE: "active_sensing"}


class Message:
    def __init__(self, type, **kw):
        self.type = type
        self.channel = kw.pop("channel", 0)
        self.time = kw.pop("time", 0)
        if type in _SPEC:
            for f in _SPEC[type][1]:
                setattr(self, f, kw.pop(f, 0))
        if type == "sysex":
            self.data = tuple(kw.pop("data", ()))
        for k, v in kw.items():
            setattr(self, k, v)

    def bytes(self):
        if self.type in _SPEC:
            status, fields = _SPEC[self.type]
            if self.type == "pitchwheel":
                v = self.pitch + 8192
                return [status | self.channel, v & 0x7F, v >> 7]
            return [status | self.channel] + [int(getattr(self, f)) for f in fields]
        if self.type == "sysex":
            return [0xF0, *self.data, 0xF7]
        for status, name in _SYSTEM.items():
            if name == self.type:
                return [status]
        raise ValueError(f"can't encode {self.type}")

    @classmethod
    def from_bytes(cls, data):
        data = list(data)
        status = data[0]
        if status == 0xF0:
            return cls("sysex", data=data[1:-1])
        if status in _SYSTEM:
            return cls(_SYSTEM[status])
        t = _BY_STATUS[status & 0xF0]
        fields = _SPEC[t][1]
        if t == "pitchwheel":
            return cls(t, channel=status & 0x0F, pitch=(data[1] | (data[2] << 7)) - 8192)
        return cls(t, channel=status & 0x0F, **dict(zip(fields, data[1:])))

    def copy(self, **overrides):
        m = Message.__new__(Message)
        m.__dict__.update(self.__dict__)
        m.__dict__.update(overrides)
        return m

    def __repr__(self):
        fields = " ".join(f"{k}={v}" for k, v in self.__dict__.items() if k != "type")
        return f"<message {self.type} {fields}>"


class _Port:
    def __init__(self, name, virtual=False):
        self.name = name
        self.closed = False
        self.callback = None
        if virtual and name not in _virtual_ports:
            _virtual_ports.append(name)

    def send(self, msg):
        import pushpin_bridge

        pushpin_bridge.synth_midi(self.name, msg.bytes())

    def close(self):
        self.closed = True

    def iter_pending(self):
        return iter(())


def get_input_names():
    return list(_virtual_ports)


def get_output_names():
    return list(_virtual_ports)


def open_input(name=None, virtual=False, callback=None, **_kw):
    port = _Port(name or "input", virtual)
    port.callback = callback
    return port


def open_output(name=None, virtual=False, **_kw):
    return _Port(name or "output", virtual)
