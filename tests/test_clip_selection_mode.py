"""Tests for ClipSelectionMode - clip grid paging and clip listing.

initialize() globs patch folders and may write presets.json, so it is patched
out; the pure paging/grid methods are exercised with minimal local state.
"""

import pytest
import push2_python.constants

from modes.clip_selection_mode import ClipSelectionMode


@pytest.fixture
def clip(app, mocker):
    mocker.patch.object(ClipSelectionMode, "initialize")
    mode = ClipSelectionMode(app, settings=None)
    mode.current_page = 0
    mode.state = [0] * 8
    return mode


def test_should_be_enabled(clip):
    assert clip.should_be_enabled() is True


def test_list_clips_builds_8x8_boolean_grid(clip):
    # Globs the working dir for saved clips; assert only on the grid shape and
    # cell type so the test doesn't depend on stray seq_metro_*.json files.
    clip.list_clips()
    assert len(clip.clips) == 8
    assert all(len(row) == 8 for row in clip.clips)
    assert all(isinstance(cell, bool) for row in clip.clips for cell in row)


def test_num_pages_and_navigation(clip, app):
    assert clip.get_num_pages() == 2
    clip.current_page = 0
    clip.next_page()
    assert clip.current_page == 1
    clip.prev_page()
    assert clip.current_page == 0


def test_pad_ij_to_bank_and_preset_num(clip):
    clip.current_page = 0
    assert clip.pad_ij_to_bank_and_preset_num((2, 3)) == (19, 0)


def test_has_prev_next_pages(clip):
    clip.current_page = 0
    assert clip.has_prev_next_pages() == (False, True)


def test_right_button_navigates(clip):
    clip.current_page = 0
    assert clip.on_button_pressed(push2_python.constants.BUTTON_RIGHT) is True
    assert clip.current_page == 1


def test_play_button_toggles_transport(clip, app):
    app.metro_sequencer_mode.sequencer_is_playing = False
    clip.on_button_pressed(push2_python.constants.BUTTON_PLAY)
    app.metro_sequencer_mode.start_timeline.assert_called_once()
    assert app.metro_sequencer_mode.sequencer_is_playing is True


# --- issue 194: which clips exist ------------------------------------------------

@pytest.fixture
def clip_files(clip, app, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    names = [f"Pushpin {n}" for n in range(8)]
    app.instrument_selection_mode.get_all_distinct_instrument_short_names.return_value = names
    return clip, tmp_path


def test_saved_clips_show_in_their_track_and_row(clip_files):
    clip, folder = clip_files
    (folder / "seq_metro_Pushpin 2_5.json").write_text("{}")
    (folder / "seq_metro_Pushpin 0_0.json").write_text("{}")
    clip.list_clips()
    found = [(i, j) for i in range(8) for j in range(8) if clip.clips[i][j]]
    assert found == [(0, 0), (5, 2)]


def test_unexpected_files_dont_hide_the_clips(clip_files):
    clip, folder = clip_files
    for stray in ("seq_metro_Pushpin 1_9.json", "seq_metro_x_backup.json",
                  "seq_metro_My_Track_1.json", "seq_metro_Pushpin 3_.json"):
        (folder / stray).write_text("{}")
    for column in range(8):                            # every track has clip 3
        (folder / f"seq_metro_Pushpin {column}_3.json").write_text("{}")
    clip.list_clips()
    assert [(i, j) for i in range(8) for j in range(8) if clip.clips[i][j]] == [(3, j) for j in range(8)]


def test_the_clip_page_and_the_sequencer_agree_on_file_names():
    from sequencer.sequencer_metro import SequencerMetro, clip_filename
    seq = SequencerMetro.__new__(SequencerMetro)
    seq.name = "Pushpin 4"
    assert seq.get_state_filename(clip=6) == clip_filename("Pushpin 4", 6)
