"""The scrolling 5-row list the mod matrix draws its columns with (issue 207)."""
from unittest.mock import MagicMock

import pytest

import definitions
import user_interface.display_utils as display_utils
from modes.mod_matrix_device import ModMatrixDevice
from user_interface.display_utils import draw_scroll_list, scroll_list_labels


def test_labels_around_the_selection():
    items = ["a", "b", "c", "d", "e", "f"]
    assert scroll_list_labels(items, 2, str.upper) == ["A", "B", "C", "D", "E"]


@pytest.mark.parametrize("idx, labels", [
    (0, [" ", " ", "A", "B", "C"]),
    (5, ["D", "E", "F", " ", " "]),
    (9, [" "] * 5),
])
def test_the_ends_are_blank(idx, labels):
    assert scroll_list_labels(list("abcdef"), idx, str.upper) == labels


def test_no_items_or_none_are_blank():
    assert scroll_list_labels([], 0, str) == [" "] * 5
    assert scroll_list_labels(None, 0, str) == [" "] * 5


def test_a_label_that_fails_or_is_empty_is_blank(caplog):
    def label(item):
        if item == "bad":
            raise KeyError(item)
        return item
    assert scroll_list_labels(["x", "", "bad", "y", "z"], 2, label) == ["x", " ", " ", "y", "z"]
    assert "no label for item 2" in caplog.text


@pytest.fixture
def shown(monkeypatch):
    calls = []
    monkeypatch.setattr(display_utils, "show_text",
                        lambda ctx, col, y, text, height=20, font_color=None, **k: calls.append((col, y, text, height, font_color)))
    return calls


def test_the_rows_stack_with_the_selection_taller_and_coloured(shown):
    draw_scroll_list(None, 3, ["a", "b", "c", "d", "e"], "green", top=30, selected_height=25)
    W = definitions.WHITE
    assert shown == [(3, 30, "a", 15, W), (3, 45, "b", 15, W), (3, 60, "c", 25, "green"),
                     (3, 85, "d", 15, W), (3, 100, "e", 15, W)]


@pytest.fixture
def matrix():
    m = ModMatrixDevice.__new__(ModMatrixDevice)
    m.get_color_helper = lambda: "green"
    m.get_mod_src_label = lambda source: f"src {source}"
    m.get_mod_dest_label = lambda dest: f"dst {dest}"
    return m


MAPPINGS = [("lfo1", "/cutoff", 0.25), ("env2", "/res", -0.5), ("mw", "/pitch", 1.0)]


@pytest.mark.parametrize("method, items, texts, top, tall", [
    ("draw_src_column", [{"label": "LFO"}, {"label": "Env"}], [" ", " ", "LFO", "Env", " "], 30, 25),
    ("draw_mod_src", MAPPINGS, [" ", " ", "src lfo1", "src env2", "src mw"], 50, 18),
    ("draw_mod_dest", MAPPINGS, [" ", " ", "dst /cutoff", "dst /res", "dst /pitch"], 50, 18),
    ("draw_mod_depth", MAPPINGS, [" ", " ", "0.25", "-0.5", "1.0"], 50, 18),
])
def test_the_mod_matrix_columns(matrix, shown, method, items, texts, top, tall):
    getattr(matrix, method)(None, 5, items, 0)
    assert [text for _, _, text, _, _ in shown] == texts
    assert shown[0][1] == top and shown[2][3] == tall and shown[2][4] == "green"


def test_a_device_column_shows_control_labels(matrix, shown):
    controls = [MagicMock(label=f"C{i}") for i in range(4)]
    matrix.draw_dest_column(None, 2, controls, 3)
    assert [text for _, _, text, _, _ in shown] == ["C1", "C2", "C3", " ", " "]


def test_a_source_past_the_end_draws_blank_rows(matrix, shown):
    # (the old code raised IndexError here)
    matrix.draw_src_column(None, 0, [{"label": "LFO"}], 3)
    assert [text for _, _, text, _, _ in shown] == [" "] * 5
