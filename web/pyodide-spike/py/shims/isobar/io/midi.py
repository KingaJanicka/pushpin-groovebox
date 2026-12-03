"""isobar.io.midi for the browser: port names and output devices over mido (the stand-in)."""

from __future__ import annotations

import mido


def get_midi_input_names():
    return mido.get_input_names()


def get_midi_output_names():
    return mido.get_output_names()


class MidiOutputDevice:
    def __init__(self, device_name=None, send_clock=False, virtual=False):
        self.device_name = device_name
        self.send_clock = send_clock
        self.midi = mido.open_output(device_name, virtual=virtual)

    def note_on(self, note=60, velocity=64, channel=0):
        self.midi.send(mido.Message("note_on", note=int(note), velocity=int(velocity), channel=int(channel)))

    def note_off(self, note=60, channel=0):
        self.midi.send(mido.Message("note_off", note=int(note), velocity=0, channel=int(channel)))

    def control(self, control=0, value=0, channel=0):
        self.midi.send(mido.Message("control_change", control=int(control), value=int(value), channel=int(channel)))

    def program_change(self, program=0, channel=0):
        self.midi.send(mido.Message("program_change", program=int(program), channel=int(channel)))

    def pitch_bend(self, pitch=0, channel=0):
        self.midi.send(mido.Message("pitchwheel", pitch=int(pitch), channel=int(channel)))

    def all_notes_off(self):
        for channel in range(16):
            self.control(123, 0, channel)

    # MIDI clock, start and stop: only on a port asked to send clock (Pushpin's
    # Scheduler calls these on the devices it was given)
    def tick(self):
        if self.send_clock:
            self.midi.send(mido.Message("clock"))

    def start(self):
        if self.send_clock:
            self.midi.send(mido.Message("start"))

    def stop(self):
        if self.send_clock:
            self.midi.send(mido.Message("stop"))


class MidiInputDevice:
    def __init__(self, device_name=None, *_a, **_k):
        self.device_name = device_name
        self.clock_target = None

    def close(self):
        pass
