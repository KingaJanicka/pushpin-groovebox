"""The printable cheat sheet (tools/cheatsheet/cheatsheet.html, rendered to
docs/cheatsheet.pdf and .png by tools/cheatsheet/build.sh).

Every control it points at must be a real Push 2 control, and its layer boxes
must follow the sequencer's layer buttons, in order, in their colours.
"""
from __future__ import annotations

import re
from pathlib import Path

import definitions
from definitions import TRACK_NAMES_METRO
from modes.metro_sequencer_mode import TRACK_COLORS, track_button_names
from tests.test_manual_data import push2_controls

ROOT = Path(__file__).resolve().parent.parent
PAGE = (ROOT / "tools" / "cheatsheet" / "cheatsheet.html").read_text()


def block(name: str) -> str:
    return re.search(rf"const {name} = \[(.*?)\n  \];", PAGE, re.S).group(1)


def label_controls() -> set[str]:
    ids = set()
    for ids_src in re.findall(r"^\s*\[(\[[^\]]*\]|range\([^)]*\)),", block("LABELS"), re.M):
        ranged = re.match(r'range\("(\w+)", (\d+)\)', ids_src)
        if ranged:
            ids |= {f"{ranged.group(1)}{i}" for i in range(1, int(ranged.group(2)) + 1)}
        else:
            ids |= set(re.findall(r'"(\w+)"', ids_src))
    return ids


def layers() -> list[tuple[str, str, str]]:
    return re.findall(r'^\s*\["(\w+)", "([^"]+)", "(#[0-9a-f]{6})"', block("LAYERS"), re.M)


def test_the_labels_point_at_real_controls():
    ids = label_controls()
    assert len(ids) > 30
    assert sorted(ids - push2_controls()) == []


def test_the_layer_boxes_follow_the_layer_buttons():
    # push2_python names them "1/32t"; the drawing's ids are "1_32t"
    assert [button for button, _, _ in layers()] == [name.replace("/", "_") for name in track_button_names]


def test_the_layer_boxes_are_in_the_layer_colours():
    for (button, _, colour), track in zip(layers(), TRACK_NAMES_METRO):
        r, g, b = definitions.get_color_rgb(TRACK_COLORS[track])
        assert colour == f"#{r:02x}{g:02x}{b:02x}", button


def test_the_sheet_says_which_version_it_is_for():
    assert re.search(r"Cheat sheet · v\d+\.\d+", PAGE)
