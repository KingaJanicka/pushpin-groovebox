"""SW UPDATE: install the newest release over the one that's running.

A Pi's copy of the app is a git checkout of a release's tag, and the app saves
people's work (clips, sounds, the SCALE page) over files of that checkout. So an
update can't be a ``git pull``:

1. ``find_update``: the newest GitHub release, if it's newer than this one.
2. ``prepare``: everything slow or likely to fail, while the old version still
   runs untouched: the download, Python packages, m2k-jack.
3. ``Update.switch``: back up people's files, check out the new tag, put their
   files back. Takes a moment; the app then restarts.
4. ``check_last_update`` (run.sh, before the app): when the new version has failed
   to start MAX_STARTS times, or the power went during step 3, go back to the old
   one. ``mark_started`` (the app, once it's up) ends that watch.

Only the standard library here: run.sh needs this even if a new version's
packages are broken.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

ROOT = os.path.dirname(os.path.abspath(__file__))
# Where the backup and the record of an update being tried out are kept
WORK_DIR_ENV = "PUSHPIN_UPDATE_DIR"
DEFAULT_WORK_DIR = os.path.join("~", ".local", "state", "pushpin-groovebox", "update")

# The files in the checkout that the app saves people's work and settings in.
# A new one has to be added here, or an update refuses to run once it's changed.
USER_FILES = (
    "seq.json", "seq_*.json", "scale_menu*.json", "osc_mode.json", "trig_edit.json",
    "presets.json", "m2k_presets.json", "settings.json", "track_engines.json",
    "surge_state/*",
)

# What the system under the app has to provide (packages, services). The image
# writes its number to INSTALLED_IMAGE_VERSION; a release that needs a higher one
# can't be installed by an update, only by flashing.
IMAGE_VERSION_FILE = "scripts/image/IMAGE_VERSION"
INSTALLED_IMAGE_VERSION = "/etc/pushpin-image-version"

MAX_STARTS = 3
M2K_DIR = "engines/m2k"
M2K_BINARY = "engines/m2k/build/m2k-jack"
TAG = re.compile(r"v(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.]+))?$")


class UpdateError(Exception):
    """Why an update can't go on, in words for the Push's display."""


def work_dir() -> str:
    return os.path.expanduser(os.environ.get(WORK_DIR_ENV) or DEFAULT_WORK_DIR)


def is_user_file(path: str) -> bool:
    return any(fnmatch.fnmatchcase(path, pattern) for pattern in USER_FILES)


def version_key(tag: str) -> tuple[Any, ...] | None:
    """Sorts release tags: v1.0.0-rc9 < v1.0.0-rc10 < v1.0.0. None: not a release's."""
    m = TAG.match(tag)
    if not m:
        return None
    numbers = tuple(int(n) for n in m.group(1, 2, 3))
    if m.group(4) is None:
        return numbers, 1, ()
    parts = re.findall(r"\d+|[A-Za-z]+", m.group(4))
    return numbers, 0, tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in parts)


# ----------------------------------------------------------------------- git

def git(*args: str, root: str = ROOT, timeout: float = 60) -> str:
    """Run git in the checkout; returns its output. Raises CalledProcessError."""
    done = subprocess.run(
        # (an image's files may have other permissions than the repo's)
        ["git", "-c", "core.fileMode=false", "-c", "core.quotePath=false", *args],
        cwd=root, check=True, capture_output=True, text=True, timeout=timeout,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"},
    )
    return done.stdout


def git_lines(command: str, *args: str, root: str = ROOT) -> list[str]:
    return [p for p in git(command, "-z", *args, root=root).split("\0") if p]


def file_at(ref: str, path: str, root: str = ROOT) -> str | None:
    try:
        return git("show", f"{ref}:{path}", root=root)
    except subprocess.CalledProcessError:
        return None


def current_tag(root: str = ROOT) -> str | None:
    """The release that's checked out. None on a branch (a development copy)."""
    try:
        git("symbolic-ref", "-q", "HEAD", root=root)
        return None
    except subprocess.CalledProcessError:
        pass
    tags = [t for t in git("tag", "--points-at", "HEAD", root=root).split() if version_key(t)]
    return max(tags, key=version_key) if tags else None  # type: ignore[type-var]


def version_name(root: str = ROOT) -> str:
    """Pushpin's version, to show: the release's tag ("v1.2.0"), or on a
    development copy the last release before it and how many commits it has
    since ("v1.2.0 +3"). "unknown" without git or any release."""
    try:
        tag = current_tag(root)
        if tag:
            return tag
        described = git("describe", "--tags", "--long", "--match", "v[0-9]*", root=root).strip()
    except (subprocess.SubprocessError, OSError):
        return "unknown"
    tag, commits, _ = described.rsplit("-", 2)
    return tag if commits == "0" else f"{tag} +{commits}"


# ------------------------------------------------------------ finding a release

def fetch_releases(root: str = ROOT) -> list[dict[str, Any]]:
    origin = git("remote", "get-url", "origin", root=root).strip()
    m = re.search(r"github\.com[:/]+([^/]+/[^/]+?)(?:\.git)?/?$", origin)
    if not m:
        raise UpdateError("This copy of Pushpin doesn't come from GitHub")
    url = f"https://api.github.com/repos/{m.group(1)}/releases?per_page=50"
    try:
        with urllib.request.urlopen(url, timeout=20) as response:
            return json.load(response)
    except urllib.error.HTTPError as e:
        raise UpdateError(f"GitHub didn't answer (error {e.code}). Try again later") from e
    except (OSError, ValueError) as e:
        raise UpdateError("Can't reach GitHub. Is the Pi connected to the internet?") from e


def newest_release(releases: list[dict[str, Any]], current: str) -> str | None:
    """The newest release after ``current`` that has an image (so its build
    passed). Pre-releases are only offered to those already on one."""
    now = version_key(current)
    assert now is not None
    on_prerelease = now[1] == 0
    found = []
    for release in releases:
        tag = release.get("tag_name", "")
        key = version_key(tag)
        if key is None or release.get("draft") or key <= now:
            continue
        if not on_prerelease and (key[1] == 0 or release.get("prerelease")):
            continue
        if not any(a.get("name", "").endswith(".img.xz") for a in release.get("assets", [])):
            continue
        found.append((key, tag))
    return max(found)[1] if found else None


def find_update(root: str = ROOT, releases: Callable[..., list[dict[str, Any]]] = fetch_releases) -> str | None:
    """The tag of the release to update to; None when this is the newest."""
    current = current_tag(root)
    if current is None:
        raise UpdateError("This is a development copy: update it with git")
    return newest_release(releases(root), current)


# ------------------------------------------------------------------- preparing

def image_version(text: str | None) -> int:
    try:
        return int((text or "").strip())
    except ValueError:
        return 1          # images and releases from before there was a number


def installed_image_version(path: str = INSTALLED_IMAGE_VERSION) -> int:
    try:
        with open(path) as f:
            return image_version(f.read())
    except OSError:
        return 1


def pip_install(requirements: str) -> None:
    path = os.path.join(work_dir(), "requirements.txt")
    os.makedirs(work_dir(), exist_ok=True)
    with open(path, "w") as f:
        f.write(requirements)
    subprocess.run([sys.executable, "-m", "pip", "install", "-r", path], check=True, timeout=1800)


def build_m2k(tag: str, root: str) -> str:
    """Build the release's m2k-jack apart from the running copy; returns its path."""
    tree = os.path.join(work_dir(), "m2k-source")
    out = os.path.join(work_dir(), "m2k-jack")
    remove_worktree(tree, root)
    try:
        git("worktree", "add", "--detach", "--force", tree, tag, root=root, timeout=300)
        subprocess.run(["sh", os.path.join(tree, M2K_DIR, "build.sh")], check=True, timeout=1800,
                       env={**os.environ, "M2K_REQUIRE_JACK": "1"})
        built = os.path.join(tree, M2K_BINARY)
        subprocess.run([built, "--list-machines"], check=True, timeout=60, stdout=subprocess.DEVNULL)
        shutil.copy2(built, out)
        return out
    finally:
        remove_worktree(tree, root)


def remove_worktree(tree: str, root: str) -> None:
    shutil.rmtree(tree, ignore_errors=True)
    git("worktree", "prune", root=root)


def changes(tag: str, root: str = ROOT) -> tuple[list[str], list[str]]:
    """The files that differ from the installed release, as (to keep, deleted):
    people's work, which goes back over the new release. Raises UpdateError if
    anything else was changed, rather than lose it."""
    keep, deleted = [], []
    changed = git_lines("diff", "--name-only", "--no-renames", "HEAD", root=root)
    tracked = set(git_lines("ls-tree", "-r", "--name-only", "HEAD", root=root))
    # ...and files of the user's own that the new release also has
    changed += [p for p in git_lines("ls-tree", "-r", "--name-only", tag, root=root)
                if p not in tracked and os.path.lexists(os.path.join(root, p))]
    others = [p for p in changed if not is_user_file(p)]
    if others:
        more = f" and {len(others) - 1} more were" if len(others) > 1 else " was"
        raise UpdateError(f"Not updated: {others[0]}{more} changed on this Pi")
    for path in changed:
        (keep if os.path.lexists(os.path.join(root, path)) else deleted).append(path)
    return keep, deleted


@dataclass
class Update:
    """A release that's downloaded and ready to switch to."""
    old: str
    new: str
    root: str = ROOT
    m2k: str | None = None               # its m2k-jack, if that had to be built
    old_requirements: str | None = None  # the old release's, if they were changed

    def switch(self) -> None:
        """Replace the app's files. On any failure the old ones are back."""
        keep, deleted = changes(self.new, self.root)
        backup = os.path.join(work_dir(), "backup")
        shutil.rmtree(backup, ignore_errors=True)
        os.makedirs(backup)
        for path in keep:
            copy_file(os.path.join(self.root, path), os.path.join(backup, path))
        binary = os.path.join(self.root, M2K_BINARY)
        if self.m2k and os.path.exists(binary):
            copy_file(binary, os.path.join(backup, M2K_BINARY))
        record = {"old": self.old, "new": self.new, "keep": keep, "deleted": deleted,
                  "m2k": bool(self.m2k), "old_requirements": self.old_requirements,
                  "switched": False, "starts": 0}
        write_record(record)
        os.sync()          # the backup is on the card before anything is replaced
        try:
            check_out(self.new, record, self.root)
            if self.m2k:
                copy_file(self.m2k, binary)
            os.sync()
            write_record({**record, "switched": True})
        except BaseException:
            go_back(record, self.root)
            if self.old_requirements is not None:
                pip_install(self.old_requirements)
            raise


def prepare(tag: str, root: str = ROOT, say: Callable[[str], None] = lambda text: None,
            install: Callable[[str], None] = pip_install,
            build: Callable[[str, str], str] = build_m2k) -> Update:
    """Download the release and get everything it needs, leaving the app's files alone."""
    old = current_tag(root)
    assert old is not None
    say(f"Downloading {tag}")
    try:
        git("fetch", "--no-tags", "origin", f"+refs/tags/{tag}:refs/tags/{tag}", root=root, timeout=900)
    except (subprocess.SubprocessError, OSError) as e:
        raise UpdateError("The download failed. Try again") from e
    if image_version(file_at(tag, IMAGE_VERSION_FILE, root)) > installed_image_version():
        raise UpdateError(f"{tag} needs a new image: flash it to the SD card")
    changes(tag, root)
    update = Update(old, tag, root)

    if (os.path.exists(os.path.join(root, M2K_BINARY))
            and git("rev-parse", f"HEAD:{M2K_DIR}", root=root) != git("rev-parse", f"{tag}:{M2K_DIR}", root=root)):
        say("Building Monomachine (a few minutes)")
        try:
            update.m2k = build(tag, root)
        except (subprocess.SubprocessError, OSError) as e:
            raise UpdateError("Monomachine didn't build. Nothing was changed") from e

    ours, theirs = (file_at(ref, "requirements.txt", root) or "" for ref in ("HEAD", tag))
    if ours != theirs:
        say("Installing packages")
        try:
            install(theirs)
        except (subprocess.SubprocessError, OSError) as e:
            try:
                install(ours)
            except (subprocess.SubprocessError, OSError):
                pass
            raise UpdateError("The packages didn't install. Try again") from e
        update.old_requirements = ours
    return update


# ------------------------------------------------------- switching and going back

def copy_file(source: str, target: str) -> None:
    """Copy by way of a temporary file: m2k-jack may be running from ``target``."""
    os.makedirs(os.path.dirname(target), exist_ok=True)
    shutil.copy2(source, target + ".new")
    os.replace(target + ".new", target)


def check_out(tag: str, record: dict[str, Any], root: str) -> None:
    """Put the checkout on ``tag``, with the people's files in ``record`` over it."""
    git("checkout", "-q", "--force", "--detach", tag, root=root, timeout=300)
    backup = os.path.join(work_dir(), "backup")
    for path in record["keep"]:
        copy_file(os.path.join(backup, path), os.path.join(root, path))
    for path in record["deleted"]:
        if os.path.lexists(os.path.join(root, path)):
            os.remove(os.path.join(root, path))


def record_path() -> str:
    return os.path.join(work_dir(), "trying.json")


def note_path() -> str:
    return os.path.join(work_dir(), "note.txt")


def write_record(record: dict[str, Any]) -> None:
    with open(record_path() + ".new", "w") as f:
        json.dump(record, f, indent=1)
        f.flush()
        os.fsync(f.fileno())
    os.replace(record_path() + ".new", record_path())


def read_record() -> dict[str, Any] | None:
    try:
        with open(record_path()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def go_back(record: dict[str, Any], root: str = ROOT) -> None:
    """Back to the release from before the update, with people's files as they were."""
    lock = os.path.join(root, ".git", "index.lock")
    if os.path.exists(lock):      # left by a git that the power went on
        os.remove(lock)
    check_out(record["old"], record, root)
    backup = os.path.join(work_dir(), "backup", M2K_BINARY)
    if record["m2k"] and os.path.exists(backup):
        copy_file(backup, os.path.join(root, M2K_BINARY))
    os.sync()
    os.remove(record_path())


def check_last_update(root: str = ROOT, install: Callable[[str], None] = pip_install) -> None:
    """Before the app starts: undo an update that doesn't work."""
    record = read_record()
    if record is None:
        return
    if record["switched"] and record["starts"] < MAX_STARTS:
        write_record({**record, "starts": record["starts"] + 1})
        return
    why = "didn't start" if record["switched"] else "wasn't finished"
    print(f"Update to {record['new']} {why}: going back to {record['old']}", flush=True)
    go_back(record, root)
    with open(note_path(), "w") as f:
        f.write(f"{record['new']} {why}: back to {record['old']}")
    if record["old_requirements"] is not None:
        try:
            install(record["old_requirements"])
        except (subprocess.SubprocessError, OSError) as e:
            print("Could not put the old packages back:", e, flush=True)


def mark_started() -> str:
    """The app is up: if it was just updated, the update is fine. Returns what to
    tell the user ("" if there was no update)."""
    record = read_record()
    if record is None:
        return ""
    os.remove(record_path())
    return f"Updated to {record['new']}"


def take_note() -> str:
    """Why the last update was undone, once ("" if it wasn't)."""
    try:
        with open(note_path()) as f:
            text = f.read()
        os.remove(note_path())
        return text
    except OSError:
        return ""


# ------------------------------------------------------------------ the button

@dataclass
class UpdateButton:
    """SW UPDATE on the settings page: the first press looks for a release, the
    second installs it. The work is done in a thread; ``restart`` is handed the
    prepared Update, to switch on the main loop (where the app saves its files)."""
    restart: Callable[[Update], None]
    status: str = ""
    available: str | None = None
    find: Callable[[], str | None] = find_update
    prepare: Callable[..., Update] = prepare
    thread: threading.Thread | None = field(default=None, repr=False)

    @property
    def busy(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def say(self, text: str) -> None:
        self.status = text

    def press(self) -> None:
        if self.busy:
            return
        self.say("Looking for an update" if self.available is None else "Starting the update")
        self.thread = threading.Thread(target=self._work, name="Updater", daemon=True)
        self.thread.start()

    def _work(self) -> None:
        tag, self.available = self.available, None
        try:
            if tag is None:
                self.available = self.find()
                self.say("This is the newest version" if self.available is None else
                         f"{self.available} is out. Press again to install it: Pushpin will restart")
            else:
                update = self.prepare(tag, say=self.say)
                self.say(f"Switching to {tag}")
                self.restart(update)
        except UpdateError as e:
            self.say(str(e))
        except Exception as e:
            print("Update failed:", repr(e), getattr(e, "stderr", None) or "", flush=True)
            self.say("The update failed. Nothing was changed")


if __name__ == "__main__":
    check_last_update()
