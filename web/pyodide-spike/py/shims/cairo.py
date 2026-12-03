"""cairo for the browser: just enough for RecordingContext's font shadow.

Pushpin draws into user_interface/recording_context.RecordingContext, which
records the calls and only asks a 1x1 cairo context for text_extents(). Here
that context measures text with the page's canvas (pushpin_bridge.measure_text),
the same canvas the recorded calls are replayed on, so positions computed from
the measurements land where the text is drawn.
"""

from __future__ import annotations

from collections import namedtuple

FONT_SLANT_NORMAL, FONT_SLANT_ITALIC, FONT_SLANT_OBLIQUE = 0, 1, 2
FONT_WEIGHT_NORMAL, FONT_WEIGHT_BOLD = 0, 1
FORMAT_INVALID, FORMAT_ARGB32, FORMAT_RGB24, FORMAT_A8, FORMAT_A1, FORMAT_RGB16_565 = -1, 0, 1, 2, 3, 4

TextExtents = namedtuple("TextExtents", "x_bearing y_bearing width height x_advance y_advance")


def css_font(family: str, slant: int, weight: int, size: float) -> str:
    """The CSS font for a cairo toy font face, as the page's replay uses it."""
    style = "italic " if slant else ""
    bold = "bold " if weight else ""
    return f"{style}{bold}{size}px {family}, sans-serif"


class ImageSurface:
    def __init__(self, fmt, width, height):
        self.format, self.width, self.height = fmt, width, height


class Context:
    def __init__(self, surface):
        self.surface = surface
        self._font = ["sans-serif", 0, 0, 10.0]
        self._stack: list[list] = []

    def save(self):
        self._stack.append(list(self._font))

    def restore(self):
        if self._stack:
            self._font = self._stack.pop()

    def select_font_face(self, family, slant=FONT_SLANT_NORMAL, weight=FONT_WEIGHT_NORMAL):
        self._font[0:3] = [family, int(slant), int(weight)]

    def set_font_size(self, size):
        self._font[3] = float(size)

    def text_extents(self, text):
        import pushpin_bridge

        width, ascent, descent = pushpin_bridge.measure_text(css_font(*self._font), str(text))
        return TextExtents(0.0, -float(ascent), float(width), float(ascent + descent), float(width), 0.0)

    def __getattr__(self, name):
        # Drawing on the shadow context does nothing (RecordingContext doesn't)
        return lambda *a, **k: None
