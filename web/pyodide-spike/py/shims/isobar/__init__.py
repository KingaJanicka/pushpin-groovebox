"""isobar for the browser: the parts Pushpin still imports.

Pushpin's own sequencer/scheduler.py keeps time now; isobar is only used to
name and open MIDI ports (MidiOutputDevice over mido, the stand-in here) and by
the older SequencerMode/sequencer.py, which init_modes() doesn't create. Its
Timeline is kept as a placeholder that never runs.
"""

from __future__ import annotations

from . import io  # noqa: F401
from .io.midi import MidiInputDevice, MidiOutputDevice, get_midi_input_names, get_midi_output_names  # noqa: F401
from .timelines.track import Track


class DummyOutputDevice:
    def note_on(self, *a, **k):
        pass

    def note_off(self, *a, **k):
        pass

    def control(self, *a, **k):
        pass

    def tick(self):
        pass


class Timeline:
    """Placeholder: schedules nothing that ever plays (only old, unused modes make one)."""

    def __init__(self, tempo=120, output_device=None, **_kw):
        self.tempo = tempo
        self.output_device = output_device or DummyOutputDevice()
        self.tracks: list[Track] = []
        self.current_time = 0.0

    def schedule(self, event, count=None, output_device=None, **_kw):
        track = Track(self, event)
        self.tracks.append(track)
        return track

    def unschedule(self, track):
        if track in self.tracks:
            self.tracks.remove(track)

    def background(self):
        pass

    def stop(self):
        pass

    def reset(self):
        pass

    def clear(self):
        self.tracks = []

    def add_output_device(self, device):
        pass


class PSeq:
    def __init__(self, sequence, repeats=None):
        self.sequence = list(sequence)


class PCurrentTime:
    @staticmethod
    def get_beats(_owner=None):
        return 0.0
