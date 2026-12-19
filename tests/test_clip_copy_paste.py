"""The clip page's held-clip buttons: Rename, Copy, Paste and Swap With Copy
(upper buttons 3-6), on real sequencers and clip files."""
import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import push2_python.constants as B
import pytest

import modes.clip_selection_mode as csm
import sequencer.sequencer_metro as sequencer_metro
import updater
from modes.clip_selection_mode import ClipSelectionMode
from modes.rename_mode import RenameMode
from tests.test_seq_state_saving import in_tmp_dir, make_seq  # noqa: F401  (autouse fixture)

RENAME, COPY, PASTE, SWAP = (getattr(B, f"BUTTON_UPPER_ROW_{n}") for n in (3, 4, 5, 6))
TRACKS = [f"INST{n}" for n in range(1, 9)]


REAL_INIT_STATE = Path(__file__).resolve().parent.parent / sequencer_metro.INIT_STATE_FILENAME


@pytest.fixture
def clips(app, in_tmp_dir):  # noqa: F811
    shutil.copy(REAL_INIT_STATE, in_tmp_dir)                  # the app's own empty clip
    sequencer_metro._init_state_cache.clear()
    ism = app.instrument_selection_mode
    ism.get_all_distinct_instrument_short_names.return_value = TRACKS
    ism.instruments_info = [{"instrument_short_name": t, "color": "cyan"} for t in TRACKS]
    ism.get_current_instrument_short_name.return_value = "INST1"
    app.instruments = {t: SimpleNamespace(active_engine_name="surge-xt-cli") for t in TRACKS}
    app.metro_sequencer_mode.instrument_sequencers = {t: make_seq(app, t) for t in TRACKS}
    app.active_modes = []
    app.is_mode_active = lambda m: m in app.active_modes
    app.rename_mode = RenameMode(app, settings=None)
    ClipSelectionMode.last_pad_in_column_pressed = {}
    return ClipSelectionMode(app, settings=None)


def hold(mode, clip, column=0):
    mode.on_pad_pressed(None, (clip, column), 100)
    mode.check_for_delayed_actions(now=mode._pad_down_at + 1)


def release(mode, clip, column=0):
    mode.on_pad_released(None, (clip, column), 0)


def seq(mode, track="INST1"):
    return mode.app.metro_sequencer_mode.instrument_sequencers[track]


def octave(mode, clip, track="INST1"):
    """The clip file's first octave; None when the clip has no file."""
    text = seq(mode, track).read_clip(clip)
    return None if text is None else json.loads(text)["octave"][0]


def said(mode):
    return mode.app.add_display_notification.call_args.args[0]


def copy(mode, clip, value=None, column=0):
    hold(mode, clip, column)
    if value is not None:
        seq(mode, TRACKS[column]).octave[0] = value
    assert mode.on_button_pressed(COPY) is True
    release(mode, clip, column)


@pytest.mark.parametrize("button", [RENAME, COPY, PASTE, SWAP])
def test_the_buttons_are_the_device_pages_unless_a_pad_is_held_long(clips, button):
    assert not clips.on_button_pressed(button)
    clips.on_pad_pressed(None, (1, 0), 100)                   # a tap so far
    assert not clips.on_button_pressed(button)
    hold(clips, 1)
    release(clips, 1)
    assert not clips.on_button_pressed(button)


def test_copy_takes_unsaved_edits_and_paste_plays_them(clips):
    copy(clips, 0, 3)
    seq(clips).octave[0] = 5                                  # after the copy
    hold(clips, 2, column=1)
    assert clips.on_button_pressed(PASTE) is True
    assert seq(clips, "INST2").octave[0] == octave(clips, 2, "INST2") == 3
    assert clips.clips[2][1] is True                          # (its pad lights)
    seq(clips, "INST2").octave[0] = 6                         # a pasted clip is its own
    assert seq(clips).octave[0] == 5


def test_an_edit_undone_after_a_paste_is_still_saved(clips):
    """save_state skips text it last wrote; a paste changes the file under it."""
    copy(clips, 0, 3)
    hold(clips, 1)
    seq(clips).octave[0] = 4
    seq(clips).save_state(clip=1)
    clips.on_button_pressed(PASTE)
    seq(clips).octave[0] = 4
    seq(clips).save_state(clip=1)
    assert octave(clips, 1) == 4


def test_pasting_an_empty_clip_empties_the_held_one(clips):
    copy(clips, 0)
    hold(clips, 1)
    seq(clips).octave[0] = 2
    seq(clips).save_state(clip=1)
    assert octave(clips, 1) == 2
    clips.on_button_pressed(PASTE)
    assert octave(clips, 1) is None
    assert seq(clips).get_state() == sequencer_metro.init_state()
    assert clips.clips[1][0] is False


def test_swap_moves_both_clips_and_names_and_back(clips):
    copy(clips, 0, 1, column=1)                               # INST2 stays on it
    clips.set_clip_name("INST2", 0, "Verse")
    hold(clips, 5)
    seq(clips).octave[0] = 2
    clips.on_button_pressed(SWAP)
    assert (seq(clips).octave[0], seq(clips, "INST2").octave[0]) == (1, 2)
    assert (octave(clips, 5), octave(clips, 0, "INST2")) == (1, 2)
    assert (clips.clip_name("INST1", 5), clips.clip_name("INST2", 0)) == ("Verse", None)
    clips.on_button_pressed(SWAP)
    assert (octave(clips, 5), octave(clips, 0, "INST2")) == (2, 1)
    assert clips.clip_name("INST2", 0) == "Verse"


def test_locks_stay_behind_on_another_synth(clips):
    clips.app.instruments["INST2"].active_engine_name = "mono2k"
    hold(clips, 0)
    seq(clips).locks[0][0][0] = 0.5
    clips.on_button_pressed(COPY)
    release(clips, 0)
    hold(clips, 1)
    clips.on_button_pressed(PASTE)
    assert seq(clips).locks[0][0][0] == 0.5                   # the same synth keeps them
    release(clips, 1)
    hold(clips, 0, column=1)
    seq(clips, "INST2").octave[0] = 2
    clips.on_button_pressed(SWAP)
    assert "Can't swap" in said(clips)
    assert seq(clips, "INST2").octave[0] == 2 and octave(clips, 0) != 2
    clips.on_button_pressed(PASTE)
    assert not csm.has_locks(seq(clips, "INST2").read_clip(0))
    assert "without its locks" in said(clips)


def test_what_cant_be_done_says_why(clips):
    hold(clips, 0)
    for button in (PASTE, SWAP):
        clips.on_button_pressed(button)
        assert said(clips) == "Nothing copied yet"
    clips.on_button_pressed(COPY)
    clips.on_button_pressed(SWAP)
    assert said(clips) == "This is the copied clip"


def test_rename_names_the_held_clip_and_survives_a_restart(clips):
    hold(clips, 3, column=1)
    assert clips.on_button_pressed(RENAME) is True
    editor = clips.app.rename_mode
    assert editor.editor.text == "Clip 4"
    assert clips.held_clip is None                            # (the editor gets the release)
    editor.editor.chars = list("Chorus")
    editor.on_button_pressed(B.BUTTON_SELECT)
    assert editor.editor is None
    assert clips.clip_name("INST2", 3) == "Chorus"
    assert ClipSelectionMode(clips.app, settings=None).clip_name("INST2", 3) == "Chorus"
    assert updater.is_user_file(clips.clip_names_filename)    # an update keeps the names


def test_paste_brings_the_name_and_delete_drops_it(clips):
    clips.set_clip_name("INST1", 0, "Intro")
    copy(clips, 0, 3)
    hold(clips, 1)
    clips.on_button_pressed(PASTE)
    assert clips.clip_name("INST1", 1) == "Intro"
    clips.on_button_pressed(B.BUTTON_DELETE)
    assert clips.clip_name("INST1", 1) is None
    assert clips.clip_name("INST1", 0) == "Intro"


def test_an_unreadable_names_file_means_no_names(clips, in_tmp_dir):  # noqa: F811
    for text in ("{", "[]", '{"INST1": 3, "INST2": ["a", 5]}'):
        (in_tmp_dir / clips.clip_names_filename).write_text(text)
        clips.load_clip_names()
        assert clips.clip_name("INST1", 0) is None
    assert [clips.clip_name("INST2", n) for n in range(8)] == ["a"] + [None] * 7


def test_the_display_shows_names_and_buttons_only_while_held(clips, mocker):
    show_text = mocker.patch.object(csm, "show_text")
    clips.update_display(MagicMock(), 960, 160)
    show_text.assert_not_called()
    clips.set_clip_name("INST1", 0, "Intro")
    hold(clips, 0)
    clips.update_display(MagicMock(), 960, 160)
    shown = {(c.args[1], c.args[2]): c.args[3] for c in show_text.call_args_list}
    assert [shown[(column, 0)] for column in range(2, 6)] == ["Rename", "Copy", "Paste", "Swap With Copy"]
    assert shown[(0, 19)] == "Intro" and shown[(0, 34)] == "-"


def test_with_two_pads_held_the_last_one_counts(clips):
    hold(clips, 0)
    hold(clips, 1)
    release(clips, 0)
    assert clips.held_clip == ("INST1", 1)
    clips.deactivate()
    assert clips.held_clip is None and not clips.held_long


def test_delete_takes_the_held_clip_not_the_selected_tracks(clips):
    """INST1 is selected; INST2's clip is the one under the finger."""
    for track in ("INST1", "INST2"):
        seq(clips, track).octave[0] = 2
        seq(clips, track).save_state(clip=0)
    hold(clips, 0, column=1)
    assert clips.on_button_pressed(B.BUTTON_DELETE) is True
    assert octave(clips, 0, "INST2") is None and octave(clips, 0) == 2
    assert "Deleted INST2 clip 1" in said(clips)
    release(clips, 0, column=1)
    clips.on_button_pressed(B.BUTTON_DELETE)                  # no pad held: the selected track's
    assert octave(clips, 0) is None


def test_delete_is_lit_on_the_clip_page_only(clips):
    def light():
        return [c.args[1] for c in clips.push.buttons.set_button_color.call_args_list
                if c.args[0] == B.BUTTON_DELETE][-1]
    clips.activate()
    assert light() == "white"
    clips.update_buttons()
    assert light() == "white"
    clips.deactivate()
    assert light() == "black"


def test_delete_again_brings_the_clip_back(clips):
    seq(clips).octave[0] = 2                                  # (not saved yet)
    clips.set_clip_name("INST1", 0, "Intro")
    for _ in range(2):
        clips.on_button_pressed(B.BUTTON_DELETE)
        assert octave(clips, 0) is None and clips.clip_name("INST1", 0) is None
        assert "DELETE again to undo" in said(clips)
        clips.on_button_pressed(B.BUTTON_DELETE)
        assert seq(clips).octave[0] == octave(clips, 0) == 2
        assert clips.clip_name("INST1", 0) == "Intro" and clips.clips[0][0] is True


def test_delete_after_a_new_pattern_deletes_that_one(clips):
    seq(clips).octave[0] = 2
    clips.on_button_pressed(B.BUTTON_DELETE)
    seq(clips).octave[0] = 3
    clips.on_button_pressed(B.BUTTON_DELETE)
    assert octave(clips, 0) is None
    clips.on_button_pressed(B.BUTTON_DELETE)
    assert octave(clips, 0) == 3


def test_delete_undo_works_after_visiting_another_clip(clips):
    seq(clips).octave[0] = 2
    clips.on_button_pressed(B.BUTTON_DELETE)
    for clip in (4, 0):
        hold(clips, clip)
        release(clips, clip)
    clips.on_button_pressed(B.BUTTON_DELETE)
    assert seq(clips).octave[0] == 2


def test_delete_on_an_empty_clip_says_so(clips):
    clips.on_button_pressed(B.BUTTON_DELETE)
    assert "already empty" in said(clips)
    assert clips.deleted_clips == {}


def test_undo_on_another_engine_leaves_the_locks_out(clips):
    seq(clips).locks[0][0][0] = 0.5
    seq(clips).octave[0] = 2
    clips.on_button_pressed(B.BUTTON_DELETE)
    clips.app.instruments["INST1"].active_engine_name = "mono2k"
    clips.on_button_pressed(B.BUTTON_DELETE)
    assert octave(clips, 0) == 2 and not csm.has_locks(seq(clips).read_clip(0))
