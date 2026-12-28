"""The set as one file: every clip, slot sound, preset and setting the player
made, as a .tar.gz the web page downloads, and uploads back to restore.

Each Area is one folder of the player's files. Restoring replaces an area's
files with the backup's (a clip the backup doesn't have is gone afterwards),
except for the user preset libraries, which it only adds to: presets made since
the backup stay.
"""
from __future__ import annotations

import fnmatch
import io
import json
import os
import posixpath
import tarfile
import time
from dataclasses import dataclass
from typing import IO, Iterable, Iterator

import definitions
import updater
from master_bus import state_dir

FORMAT = 1
MANIFEST = "manifest.json"
MAX_FILES = 20000
MAX_BYTES = 256 * 1024 * 1024          # unpacked
SAFETY_COPIES = 5
SAFETY_FOLDER = "backups"              # in state_dir()


class BackupError(Exception):
    """Why a backup can't be read or restored, in words for the page."""


@dataclass(frozen=True)
class Area:
    prefix: str               # its folder in the archive
    root: str                 # its folder on disk
    patterns: tuple[str, ...]  # which files, by their path in ``root``
    recursive: bool = False
    replace: bool = True       # restoring removes files the backup doesn't have

    def wants(self, relative: str) -> bool:
        if not self.recursive and "/" in relative:
            return False
        return any(fnmatch.fnmatchcase(posixpath.basename(relative), p) for p in self.patterns)


def areas() -> list[Area]:
    """Where the app keeps the player's files (see updater.USER_FILES)."""
    in_checkout = tuple(p for p in updater.USER_FILES if "/" not in p)
    return [
        # (the app saves these relative to where it runs: the checkout)
        Area("checkout/", os.getcwd(), in_checkout),
        Area("surge_state/", definitions.SURGE_STATE_FOLDER, ("Pushpin *.fxp", "Pushpin *.audio_in.json")),
        Area("state/", state_dir(), ("session.json", "master-bus.json", "m2k-reverb.json")),
        Area("m2k_state/", definitions.M2K_STATE_FOLDER, ("*.json",)),
        Area("m2k_presets/", definitions.M2K_USER_PRESETS_FOLDER, ("*.json",), recursive=True, replace=False),
        Area("surge_patches/", definitions.USER_PATCHES_FOLDER, ("*.fxp",), recursive=True, replace=False),
    ]


def files(places: Iterable[Area]) -> Iterator[tuple[str, str]]:
    """(name in the archive, path on disk) of every file to back up."""
    for area in places:
        if not os.path.isdir(area.root):
            continue
        for folder, dirs, names in os.walk(area.root):
            relative_folder = os.path.relpath(folder, area.root)
            if relative_folder != "." and not area.recursive:
                dirs[:] = []
                continue
            dirs.sort()
            for name in sorted(names):
                relative = name if relative_folder == "." else f"{relative_folder}/{name}".replace(os.sep, "/")
                path = os.path.join(folder, name)
                if area.wants(relative) and os.path.isfile(path) and not os.path.islink(path):
                    yield area.prefix + relative, path


def write(out: IO[bytes], places: Iterable[Area], about: dict | None = None) -> int:
    """The backup of ``places`` into ``out``. How many files it holds."""
    places = list(places)
    manifest = {"pushpin_backup": FORMAT, "created": time.strftime("%Y-%m-%dT%H:%M:%S"), **(about or {})}
    count = 0
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        _add_bytes(tar, MANIFEST, json.dumps(manifest, indent=1).encode())
        for name, path in files(places):
            try:
                with open(path, "rb") as f:
                    _add_bytes(tar, name, f.read())
            except OSError:
                continue        # (gone since it was listed)
            count += 1
    return count


def _add_bytes(tar: tarfile.TarFile, name: str, data: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    info.mtime = int(time.time())
    info.mode = 0o644
    tar.addfile(info, io.BytesIO(data))


def as_bytes(places: Iterable[Area], about: dict | None = None) -> bytes:
    out = io.BytesIO()
    write(out, places, about)
    return out.getvalue()


def read(data: bytes, places: Iterable[Area]) -> tuple[dict, dict[str, bytes]]:
    """The manifest and the files (name in the archive -> bytes) of a backup,
    once every file in it is one a backup would have. Raises BackupError."""
    places = list(places)
    try:
        tar = tarfile.open(fileobj=io.BytesIO(data), mode="r:gz")
        members = tar.getmembers()
    except (tarfile.TarError, EOFError, OSError) as e:
        raise BackupError("That isn't a Pushpin backup (not a .tar.gz)") from e
    if len(members) > MAX_FILES:
        raise BackupError("That backup has too many files")
    contents: dict[str, bytes] = {}
    total = 0
    with tar:
        for member in members:
            if member.isdir():
                continue
            name = member.name
            if not member.isfile():
                raise BackupError(f"That backup has something that isn't a file: {name}")
            if name.startswith("/") or "\\" in name or any(p in ("", ".", "..") for p in name.split("/")):
                raise BackupError(f"That backup has a file in the wrong place: {name}")
            if name != MANIFEST and area_of(name, places) is None:
                raise BackupError(f"That backup has a file Pushpin doesn't keep: {name}")
            total += member.size
            if total > MAX_BYTES:
                raise BackupError("That backup is too big")
            f = tar.extractfile(member)
            contents[name] = f.read() if f is not None else b""
    if MANIFEST not in contents:
        raise BackupError("That isn't a Pushpin backup (no manifest)")
    try:
        manifest = json.loads(contents.pop(MANIFEST))
    except ValueError as e:
        raise BackupError("That backup's manifest can't be read") from e
    if not isinstance(manifest, dict) or manifest.get("pushpin_backup") != FORMAT:
        raise BackupError("That isn't a Pushpin backup this version can restore")
    return manifest, contents


def area_of(name: str, places: Iterable[Area]) -> Area | None:
    for area in places:
        if name.startswith(area.prefix) and area.wants(name[len(area.prefix):]):
            return area
    return None


def restore(contents: dict[str, bytes], places: Iterable[Area]) -> None:
    """Put a backup's files (read()'s) in place. Raises OSError."""
    places = list(places)
    for area in places:
        if area.replace:
            for name, path in list(files([area])):
                if name not in contents:
                    os.remove(path)
    for name, data in contents.items():
        area = area_of(name, places)
        if area is None:        # (read() let it in: it's one of these)
            continue
        path = os.path.join(area.root, *name[len(area.prefix):].split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".restoring", "wb") as f:
            f.write(data)
        os.replace(path + ".restoring", path)


def keep_safety_copy(places: Iterable[Area], folder: str | None = None,
                     keep: int = SAFETY_COPIES, about: dict | None = None) -> str:
    """A backup of the set as it is now, before a restore replaces it; only the
    newest ``keep`` are kept. Its path."""
    folder = folder or os.path.join(state_dir(), SAFETY_FOLDER)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, time.strftime("before-restore-%Y%m%d-%H%M%S.tar.gz"))
    with open(path + ".tmp", "wb") as f:
        write(f, places, about)
    os.replace(path + ".tmp", path)
    copies = sorted(n for n in os.listdir(folder) if n.startswith("before-restore-") and n.endswith(".tar.gz"))
    for old in copies[:-keep] if keep else copies:
        if os.path.join(folder, old) != path:
            os.remove(os.path.join(folder, old))
    return path
