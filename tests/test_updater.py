"""SW UPDATE (updater.py), on real git repositories: "github" has the releases,
"pi" is a clone of one of them, as the image makes it."""
import asyncio
import json
import os
import subprocess
from unittest.mock import MagicMock

import pytest

import updater
from modes import settings_mode
from updater import MAX_STARTS, UpdateButton, UpdateError, version_key


def sh(root, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                          cwd=root, check=True, capture_output=True, text=True).stdout


def write(root, files):
    for path, text in files.items():
        full = os.path.join(root, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(text)


def read(root, path):
    with open(os.path.join(root, path)) as f:
        return f.read()


def release(github, tag, files=(), delete=()):
    write(github, dict(files))
    for path in delete:
        os.remove(os.path.join(github, path))
    sh(github, "add", "-A", "-f")
    sh(github, "commit", "-q", "-m", tag, "--allow-empty")
    sh(github, "tag", tag)


@pytest.fixture
def github(tmp_path):
    root = str(tmp_path / "github")
    os.makedirs(root)
    sh(root, "init", "-q")
    release(root, "v1.0.0-rc9", {
        "app.py": "old app", "requirements.txt": "mido", ".gitignore": "surge_state/\nbuild/\n",
        "seq_metro_A B_0.json": "shipped clip", "seq_metro_A B_1.json": "shipped clip 1",
        "scale_menu_metro.json": "shipped scale", "surge_state/A_0.fxp": "shipped sound",
        "engines/m2k/m2k_jack.c": "old engine",
    })
    return root


@pytest.fixture
def pi(github, tmp_path, monkeypatch):
    monkeypatch.setenv(updater.WORK_DIR_ENV, str(tmp_path / "work"))
    root = str(tmp_path / "pi")
    subprocess.run(["git", "clone", "-q", "--branch", "v1.0.0-rc9", github, root],
                   check=True, capture_output=True)
    return root


def prepare(pi, tag="v1.0.0-rc10", **kwargs):
    kwargs.setdefault("install", MagicMock())
    kwargs.setdefault("build", MagicMock())
    return updater.prepare(tag, root=pi, **kwargs)


def gh(tag, image=True, **kwargs):
    return {"tag_name": tag, "draft": False, "prerelease": "-" in tag,
            "assets": [{"name": f"pushpin_{tag}.img.xz"}] if image else [], **kwargs}


# --------------------------------------------------------- finding the release

def test_versions_sort_as_releases_do():
    tags = ["v0.0.1-prealpha.2", "v0.0.1-prealpha.10", "v1.0.0-rc2", "v1.0.0-rc9", "v1.0.0-rc10", "v1.0.0", "v1.0.1"]
    assert sorted(reversed(tags), key=version_key) == tags
    assert version_key("2ff2475") is None


def test_newest_release_is_offered():
    releases = [gh("v1.0.0-rc8"), gh("v1.0.0-rc10"), gh("v1.0.0-rc11"), gh("2ff2475")]
    assert updater.newest_release(releases, "v1.0.0-rc9") == "v1.0.0-rc11"
    assert updater.newest_release(releases, "v1.0.0-rc11") is None


def test_a_release_without_an_image_or_a_draft_is_not_offered():
    releases = [gh("v1.0.0-rc10", image=False), gh("v1.0.0-rc11", draft=True)]
    assert updater.newest_release(releases, "v1.0.0-rc9") is None


def test_a_stable_release_is_not_updated_to_a_prerelease():
    releases = [gh("v1.1.0-rc1"), gh("v1.0.1")]
    assert updater.newest_release(releases, "v1.0.0") == "v1.0.1"
    assert updater.newest_release(releases, "v1.0.0-rc9") == "v1.1.0-rc1"


def test_version_name(pi, tmp_path):
    assert updater.version_name(pi) == "v1.0.0-rc9"            # on a release: its tag
    sh(pi, "commit", "-q", "--allow-empty", "-m", "one")
    sh(pi, "commit", "-q", "--allow-empty", "-m", "two")
    assert updater.version_name(pi) == "v1.0.0-rc9 +2"         # a development copy
    assert updater.version_name(str(tmp_path)) == "unknown"    # not a checkout


def test_current_tag(pi):
    assert updater.current_tag(pi) == "v1.0.0-rc9"
    sh(pi, "checkout", "-q", "-b", "work")
    assert updater.current_tag(pi) is None
    with pytest.raises(UpdateError, match="development copy"):
        updater.find_update(pi)


def test_no_internet_says_so(pi, monkeypatch):
    sh(pi, "remote", "set-url", "origin", "https://github.com/a/b")
    urls = []

    def urlopen(url, timeout):
        urls.append(url)
        raise updater.urllib.error.URLError("no route")

    monkeypatch.setattr(updater.urllib.request, "urlopen", urlopen)
    with pytest.raises(UpdateError, match="connected to the internet"):
        updater.find_update(pi)
    assert urls == ["https://api.github.com/repos/a/b/releases?per_page=50"]


# ----------------------------------------------------------- people's own files

def test_update_replaces_the_app_and_keeps_peoples_work(github, pi):
    release(github, "v1.0.0-rc10", {
        "app.py": "new app", "seq_metro_A B_0.json": "new shipped clip", "surge_state/A_0.fxp": "new sound",
        "scale_menu_metro.json": "new scale", "seq_metro_A B_1.json": "new clip 1", "seq_metro_A B_7.json": "new clip 7",
    })
    write(pi, {"seq_metro_A B_0.json": "MY CLIP", "surge_state/A_0.fxp": "MY SOUND",     # over shipped files
               "seq_metro_A B_7.json": "MY CLIP 7",                                       # the new release has one too
               "surge_state/A_5.fxp": "MY SOUND 5", "settings.json": "MINE"})              # only here
    os.remove(os.path.join(pi, "seq_metro_A B_1.json"))                                    # a clip I deleted

    prepare(pi).switch()

    assert updater.current_tag(pi) == "v1.0.0-rc10"
    assert read(pi, "app.py") == "new app"
    assert read(pi, "seq_metro_A B_0.json") == "MY CLIP"
    assert read(pi, "surge_state/A_0.fxp") == "MY SOUND"
    assert read(pi, "seq_metro_A B_7.json") == "MY CLIP 7"
    assert read(pi, "surge_state/A_5.fxp") == "MY SOUND 5"
    assert read(pi, "settings.json") == "MINE"
    assert not os.path.exists(os.path.join(pi, "seq_metro_A B_1.json"))
    assert read(pi, "scale_menu_metro.json") == "new scale"      # never touched: the new default


def test_my_clip_stays_when_the_new_release_drops_it(github, pi):
    release(github, "v1.0.0-rc10", delete=["seq_metro_A B_0.json"])
    write(pi, {"seq_metro_A B_0.json": "MY CLIP"})
    prepare(pi).switch()
    assert read(pi, "seq_metro_A B_0.json") == "MY CLIP"


def test_two_updates_in_a_row_keep_the_work(github, pi):
    release(github, "v1.0.0-rc10", {"app.py": "10"})
    release(github, "v1.0.0-rc11", {"app.py": "11"})
    write(pi, {"seq_metro_A B_0.json": "MY CLIP"})
    for tag in ("v1.0.0-rc10", "v1.0.0-rc11"):
        prepare(pi, tag).switch()
        updater.mark_started()
    assert (read(pi, "app.py"), read(pi, "seq_metro_A B_0.json")) == ("11", "MY CLIP")


def test_changed_code_is_not_overwritten(github, pi):
    release(github, "v1.0.0-rc10", {"app.py": "new app"})
    write(pi, {"app.py": "my hack"})
    with pytest.raises(UpdateError, match="app.py was changed on this Pi"):
        prepare(pi)
    assert read(pi, "app.py") == "my hack"
    assert updater.current_tag(pi) == "v1.0.0-rc9"


def test_every_file_the_app_saves_in_the_checkout_is_known():
    from modes.engine_selection_mode import TRACK_ENGINES_FILENAME
    from modes.metro_sequencer_mode import MetroSequencerMode
    from modes.osc_mode import OSCMode
    from modes.preset_selection_mode import PresetSelectionMode
    for name in (TRACK_ENGINES_FILENAME, MetroSequencerMode.scale_menu_filename, OSCMode.osc_mode_filename,
                 PresetSelectionMode.presets_filename, PresetSelectionMode.m2k_presets_filename,
                 "trig_edit.json",  # (no longer written; older Pis may still have one)
                 "settings.json", "seq_metro_Pushpin 0_0.json",
                 "surge_state/Pushpin 0_0.fxp", "surge_state/Pushpin 0_0.audio_in.json"):
        assert updater.is_user_file(name), name
    for name in ("app.py", "init_state.json", "definitions/instrument_listing.json", "sequencer/sequencer_metro.py"):
        assert not updater.is_user_file(name), name


# ------------------------------------------------------------- what it needs

def test_packages_are_installed_only_when_they_changed(github, pi):
    release(github, "v1.0.0-rc10", {"app.py": "new app"})
    release(github, "v1.0.0-rc11", {"requirements.txt": "mido\nnew"})
    install = MagicMock()
    prepare(pi, install=install)
    install.assert_not_called()
    assert prepare(pi, "v1.0.0-rc11", install=install).old_requirements == "mido"
    install.assert_called_once_with("mido\nnew")


def test_packages_that_do_not_install_leave_everything_as_it_was(github, pi):
    release(github, "v1.0.0-rc10", {"requirements.txt": "broken"})
    installed = []

    def install(text):
        installed.append(text)
        if text == "broken":
            raise subprocess.CalledProcessError(1, "pip")

    with pytest.raises(UpdateError, match="packages"):
        prepare(pi, install=install)
    assert installed == ["broken", "mido"]
    assert updater.current_tag(pi) == "v1.0.0-rc9"


def test_m2k_is_rebuilt_when_its_source_changed_and_goes_back_with_the_rest(github, pi, tmp_path):
    release(github, "v1.0.0-rc10", {"engines/m2k/m2k_jack.c": "new engine"})
    write(pi, {updater.M2K_BINARY: "old binary"})
    write(str(tmp_path), {"built": "new binary"})
    prepare(pi, build=lambda tag, root: str(tmp_path / "built")).switch()
    assert read(pi, updater.M2K_BINARY) == "new binary"
    for _ in range(MAX_STARTS + 1):
        updater.check_last_update(pi)
    assert read(pi, updater.M2K_BINARY) == "old binary"


def test_m2k_builds_from_the_new_release_apart_from_the_app(github, pi, monkeypatch):
    script = 'set -e\ncd "$(dirname "$0")"\nmkdir -p build\nprintf "#!/bin/sh\\n# %s\\n" "$(cat m2k_jack.c)" > build/m2k-jack\nchmod +x build/m2k-jack\n'
    release(github, "v1.0.0-rc10", {"engines/m2k/m2k_jack.c": "new engine", "engines/m2k/build.sh": script})
    sh(pi, "fetch", "-q", "origin", "tag", "v1.0.0-rc10")
    os.makedirs(updater.work_dir())
    assert "new engine" in read("/", updater.build_m2k("v1.0.0-rc10", pi))
    assert read(pi, "engines/m2k/m2k_jack.c") == "old engine"
    assert len(sh(pi, "worktree", "list").splitlines()) == 1


def test_a_release_that_needs_a_newer_image_is_not_installed(github, pi, monkeypatch):
    release(github, "v1.0.0-rc10", {updater.IMAGE_VERSION_FILE: "2\n"})
    with pytest.raises(UpdateError, match="needs a new image"):
        prepare(pi)
    monkeypatch.setattr(updater, "installed_image_version", lambda: 2)
    prepare(pi)


# -------------------------------------------------------------- going back

def test_an_update_that_does_not_start_is_undone(github, pi):
    release(github, "v1.0.0-rc10", {"app.py": "broken app", "requirements.txt": "new"})
    write(pi, {"seq_metro_A B_0.json": "MY CLIP"})
    os.remove(os.path.join(pi, "seq_metro_A B_1.json"))
    prepare(pi).switch()
    install = MagicMock()
    for _ in range(MAX_STARTS):
        updater.check_last_update(pi, install)
        assert updater.current_tag(pi) == "v1.0.0-rc10"
    updater.check_last_update(pi, install)
    assert updater.current_tag(pi) == "v1.0.0-rc9"
    assert read(pi, "app.py") == "old app"
    assert read(pi, "seq_metro_A B_0.json") == "MY CLIP"
    assert not os.path.exists(os.path.join(pi, "seq_metro_A B_1.json"))
    install.assert_called_once_with("mido")
    assert updater.take_note() == "v1.0.0-rc10 didn't start: back to v1.0.0-rc9"
    assert updater.take_note() == ""
    updater.check_last_update(pi, install)         # and that's the end of it
    assert updater.current_tag(pi) == "v1.0.0-rc9"


def test_an_update_that_started_stays(github, pi):
    release(github, "v1.0.0-rc10", {"app.py": "new app"})
    prepare(pi).switch()
    updater.check_last_update(pi)
    assert updater.mark_started() == "Updated to v1.0.0-rc10"
    assert updater.mark_started() == ""
    for _ in range(MAX_STARTS + 2):
        updater.check_last_update(pi)
    assert updater.current_tag(pi) == "v1.0.0-rc10"


def test_the_power_going_during_the_switch_is_undone(github, pi, monkeypatch):
    release(github, "v1.0.0-rc10", {"app.py": "new app", "seq_metro_A B_0.json": "new shipped clip"})
    write(pi, {"seq_metro_A B_0.json": "MY CLIP"})
    update = prepare(pi)
    real = updater.check_out

    def power_cut(tag, record, root):
        sh(root, "checkout", "-q", "--force", "--detach", tag)      # my files aren't back yet
        raise KeyboardInterrupt

    monkeypatch.setattr(updater, "check_out", power_cut)
    monkeypatch.setattr(updater, "go_back", lambda *args: None)     # nothing runs after a power cut
    with pytest.raises(KeyboardInterrupt):
        update.switch()
    monkeypatch.undo()
    monkeypatch.setenv(updater.WORK_DIR_ENV, os.path.join(os.path.dirname(pi), "work"))
    assert updater.check_out is real
    assert read(pi, "seq_metro_A B_0.json") == "new shipped clip"
    write(pi, {".git/index.lock": ""})

    updater.check_last_update(pi)
    assert updater.current_tag(pi) == "v1.0.0-rc9"
    assert read(pi, "seq_metro_A B_0.json") == "MY CLIP"
    assert "wasn't finished" in updater.take_note()


def test_a_switch_that_fails_puts_the_old_version_back(github, pi, monkeypatch):
    release(github, "v1.0.0-rc10", {"app.py": "new app"})
    write(pi, {"seq_metro_A B_0.json": "MY CLIP"})
    update = prepare(pi)
    real, calls = updater.check_out, []

    def fail_first(tag, record, root):
        calls.append(tag)
        real(tag, record, root)
        if len(calls) == 1:
            raise OSError("disk full")

    monkeypatch.setattr(updater, "check_out", fail_first)
    with pytest.raises(OSError):
        update.switch()
    assert updater.current_tag(pi) == "v1.0.0-rc9"
    assert (read(pi, "app.py"), read(pi, "seq_metro_A B_0.json")) == ("old app", "MY CLIP")
    assert updater.read_record() is None


def test_nothing_to_check_without_an_update(pi):
    updater.check_last_update(pi)
    assert updater.current_tag(pi) == "v1.0.0-rc9"


# ------------------------------------------------------------------ the button

def press(button):
    button.press()
    button.thread.join(10)


def test_first_press_looks_second_installs():
    update = object()
    button = UpdateButton(restart=MagicMock(), find=lambda: "v1.0.0-rc10", prepare=MagicMock(return_value=update))
    press(button)
    assert "Press again" in button.status
    button.restart.assert_not_called()
    press(button)
    button.restart.assert_called_once_with(update)


@pytest.mark.parametrize("find,status", [
    (lambda: None, "This is the newest version"),
    (MagicMock(side_effect=UpdateError("Can't reach GitHub")), "Can't reach GitHub"),
    (MagicMock(side_effect=RuntimeError("?")), "The update failed. Nothing was changed"),
])
def test_status_when_there_is_nothing_to_install(find, status):
    button = UpdateButton(restart=MagicMock(), find=find, prepare=MagicMock())
    press(button)
    assert button.status == status
    press(button)                              # looks again, doesn't install
    button.prepare.assert_not_called()


def test_finishing_saves_then_switches_then_restarts(monkeypatch):
    steps = MagicMock()
    monkeypatch.setattr(settings_mode.shutdown, "save_on_exit", steps.save)
    monkeypatch.setattr(settings_mode.shutdown, "exit_after_crash", steps.exit)
    monkeypatch.setattr(settings_mode, "restart_program", steps.restart)
    monkeypatch.setenv("INVOCATION_ID", "systemd")
    mode = MagicMock()
    asyncio.run(settings_mode.finish_sw_update(mode, steps.update))
    assert [c[0] for c in steps.mock_calls if "__" not in c[0]][:3] == ["save", "update.switch", "exit"]


def test_a_failed_switch_keeps_the_app_running(monkeypatch):
    monkeypatch.setattr(settings_mode.shutdown, "save_on_exit", MagicMock())
    restart = MagicMock()
    monkeypatch.setattr(settings_mode, "restart_program", restart)
    monkeypatch.setattr(settings_mode.shutdown, "exit_after_crash", restart)
    mode, update = MagicMock(), MagicMock()
    update.switch.side_effect = OSError("disk full")
    asyncio.run(settings_mode.finish_sw_update(mode, update))
    restart.assert_not_called()
    mode.update_button.say.assert_called_once_with("The update failed. The old version is back")


def test_record_is_readable_json(github, pi):
    release(github, "v1.0.0-rc10")
    prepare(pi).switch()
    with open(updater.record_path()) as f:
        assert json.load(f)["switched"] is True


def test_status_is_drawn_over_every_column(app, push):
    """Each column's background is drawn in turn, and cut a longer message off."""
    from user_interface.recording_context import RecordingContext
    push.encoders.available_names = []
    mode = settings_mode.SettingsMode(app, settings=None)
    mode.current_page, mode.update_button = 2, MagicMock(status="a long message")
    app.actual_frame_rate = 30
    ctx = RecordingContext()
    mode.update_display(ctx, 960, 160)
    ops = [c[:2] if c[0] == "show_text" else c[0] for c in ctx.commands]
    assert "fill" not in ops[ops.index(("show_text", "a long message")):]
