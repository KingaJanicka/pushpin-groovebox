"""Saving state files safely.

Pushpin is usually switched off at the wall, so a save can be cut off part
way. Writing to a temporary file in the same folder and then renaming it over
the old one means a cut leaves either the old file or the new one, never a
half-written one.
"""
from __future__ import annotations

import json
import os
from typing import Any


def write_text_atomic(path: str, text: str) -> None:
    """Replace the file at ``path`` with ``text`` in one step. Raises OSError
    (with the old file untouched) if it can't be written."""
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    tmp = f"{path}.tmp"
    try:
        with open(tmp, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def write_json_atomic(path: str, data: Any, **dump_kwargs: Any) -> None:
    """Save ``data`` as JSON at ``path`` (see write_text_atomic). The data is
    encoded before the file is touched, so data that can't be encoded
    (TypeError/ValueError) leaves the old file as it was."""
    write_text_atomic(path, json.dumps(data, **dump_kwargs))
