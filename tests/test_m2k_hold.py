"""m2k-jack takes pushpin's note-off as MONO2K's own sequencer's gate end, not a key let go: AMP's HOLD and
DECAY play out their time after it, however short the note. HOLD INF still ends with the note-off, and
all notes off still cuts the note.

Renders through the built binary (engines/m2k/build.sh); skipped without it.
"""
import math
import os
import struct
import subprocess
import wave

import pytest

BINARY = os.path.join(os.path.dirname(__file__), "..", "engines", "m2k", "build", "m2k-jack")
pytestmark = pytest.mark.skipif(not os.access(BINARY, os.X_OK), reason="m2k-jack isn't built")

NOTE = 60


def render(tmp_path, lines: list[str]) -> tuple[int, list[int]]:
    (tmp_path / "s.txt").write_text("\n".join(lines) + "\n")
    out = tmp_path / "r.wav"
    subprocess.run([BINARY, "--render", str(out), "--seconds", "1.0", "--script", str(tmp_path / "s.txt")],
                   check=True, capture_output=True)
    w = wave.open(str(out))
    rate, n = w.getframerate(), w.getnframes()
    d = struct.unpack(f"<{2 * n}h", w.readframes(n))
    return rate, [d[2 * i] + d[2 * i + 1] for i in range(n)]


def rms(rendered, start: float, length: float = 0.02) -> float:
    rate, x = rendered
    seg = x[int(start * rate):int((start + length) * rate)]
    return math.sqrt(sum(v * v for v in seg) / len(seg))


def sound(track: int, hold: int, decay: int = 127) -> list[str]:
    """GND-SIN, ATK 0, the given HOLD and DEC, a short REL. HOLD is v / 32 of a beat (120 BPM: 64 is 1 s)."""
    cc = 176 + track
    return [f"0 {cc} 14 0", f"0.01 {cc} 56 0", f"0.01 {cc} 57 {hold}", f"0.01 {cc} 58 {decay}",
            f"0.01 {cc} 59 10"]


def short_note(track: int, off: float = 0.15) -> list[str]:
    return [f"0.1 {144 + track} {NOTE} 100", f"{off} {128 + track} {NOTE} 0"]


@pytest.mark.parametrize("track", [0, 1])           # track 1 is the core's keys' track, on a path of its own
def test_hold_plays_out_past_a_short_note(tmp_path, track):
    # HOLD 32: half a second at 120 BPM, from 0.1 to about 0.6; the note-off at 0.15
    rendered = render(tmp_path, sound(track, hold=32) + short_note(track))
    sounding = rms(rendered, 0.12)
    assert rms(rendered, 0.4) == pytest.approx(sounding, rel=0.1)    # still held, past the note-off
    assert rms(rendered, 0.8) < 0.01 * sounding                      # then ends (DECAY 127 with the gate shut)


def test_decay_plays_out_past_a_short_note(tmp_path):
    rendered = render(tmp_path, sound(0, hold=0, decay=90) + short_note(0, off=0.12))
    released = render(tmp_path, sound(0, hold=0, decay=90) + short_note(0, off=0.12) + ["0.12 176 123 0"])
    assert rms(rendered, 0.25) > 10 * rms(released, 0.25)            # decaying, not cut to REL


def test_hold_inf_still_ends_with_the_note_off(tmp_path):
    rendered = render(tmp_path, sound(0, hold=127) + short_note(0, off=0.4))
    sounding = rms(rendered, 0.3)
    assert rms(rendered, 0.6) < 0.01 * sounding


def test_all_notes_off_still_cuts_the_hold(tmp_path):
    rendered = render(tmp_path, sound(0, hold=32) + short_note(0) + ["0.2 176 123 0"])
    assert rms(rendered, 0.4) < 0.01 * rms(rendered, 0.12)
