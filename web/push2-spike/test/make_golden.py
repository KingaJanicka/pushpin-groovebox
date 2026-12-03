"""Writes golden-frame.sha256: push2_python's own framing of test_pattern().

Run with the pushpin virtualenv (it has push2_python):
    python web/push2-spike/test/make_golden.py
frame.test.mjs encodes the same pattern in JS and checks it hashes the same.
"""
import hashlib
import os

import numpy
from push2_python.display import Push2Display
from push2_python.constants import FRAME_FORMAT_BGR565

W, H = 960, 160


def test_pattern():
    """RGB bytes per pixel; must match testPattern() in frame.test.mjs."""
    x = numpy.arange(W)[:, None]
    y = numpy.arange(H)[None, :]
    r = (x * 7 + y * 3) % 256
    g = (x * 3 + y * 11 + 17) % 256
    b = (x ^ y) % 256
    return r, g, b


def to_bgr565(r, g, b):
    # push2_python's layout: [b4..b0 g5..g0 r4..r0], red in the low bits
    return ((r >> 3) | ((g >> 2) << 5) | ((b >> 3) << 11)).astype(numpy.uint16)


class _NoPush:
    simulator_controller = None


display = Push2Display(_NoPush())
frame = display.prepare_frame(to_bgr565(*test_pattern()), input_format=FRAME_FORMAT_BGR565)
digest = hashlib.sha256(frame).hexdigest()
out = os.path.join(os.path.dirname(__file__), "golden-frame.sha256")
with open(out, "w") as f:
    f.write(f"{digest}  {len(frame)}\n")
print(digest, len(frame))
