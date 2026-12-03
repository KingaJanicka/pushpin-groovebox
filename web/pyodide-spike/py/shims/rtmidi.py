"""rtmidi for the browser: nothing to open."""
API_UNSPECIFIED = 0


class MidiIn:
    def get_ports(self):
        return []


class MidiOut(MidiIn):
    pass
