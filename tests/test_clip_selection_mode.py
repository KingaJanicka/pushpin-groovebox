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


def test_play_button_toggles_transport(clip, app):
    clip.on_button_pressed(push2_python.constants.BUTTON_PLAY)
    app.metro_sequencer_mode.toggle_playback.assert_called_once()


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


def test_left_and_right_do_nothing_here_and_stay_dark(clip, app):
    for button in (push2_python.constants.BUTTON_LEFT, push2_python.constants.BUTTON_RIGHT):
        assert clip.on_button_pressed(button) is True
    clip.update_buttons()
    lit = {c.args[0]: c.args[1] for c in app.push.buttons.set_button_color.call_args_list}
    assert lit[push2_python.constants.BUTTON_LEFT] == lit[push2_python.constants.BUTTON_RIGHT] == "black"
