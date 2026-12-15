"""Put the demo on the website: docs/demo/, served at pushpin.kinga.dev/demo/.

    python3 web/pyodide-spike/publish.py

Builds dist/ (build.py: the app bundle, and m2k.wasm, which must already be
built: engines/m2k/build_wasm.sh), then copies the page into docs/demo/ as
GitHub Pages serves it. Commit docs/demo/ and it goes live when it reaches main.

The copy differs from this folder only in its paths:
- Pyodide comes from its CDN (jsDelivr), not node_modules/, at the version
  package.json pins;
- the Push 2 modules (web/push2-spike) sit in push2/, the site's drawing in
  ../assets/, the bundle and m2k.wasm beside the page;
- boot.mjs is boot.js (every server types .js as JavaScript).
Every rewrite must match, or this stops: a path changed here needs one there.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

import build

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = build.ROOT
SPIKE = os.path.join(ROOT, "web", "push2-spike")
DEST = os.path.join(ROOT, "docs", "demo")


def pyodide_version() -> str:
    with open(os.path.join(HERE, "package.json")) as f:
        return json.load(f)["dependencies"]["pyodide"]


def rewrite(text: str, name: str, swaps: list[tuple[str, str]]) -> str:
    for old, new in swaps:
        if old not in text:
            sys.exit(f"publish: {name} no longer contains {old!r}: update publish.py")
        text = text.replace(old, new)
    return text


def copy_text(src: str, dest: str, swaps: list[tuple[str, str]] = ()) -> None:
    with open(src) as f:
        text = f.read()
    text = rewrite(text, os.path.relpath(src, ROOT), list(swaps))
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "w") as f:
        f.write(text)


def main() -> None:
    build.main()
    dist = os.path.join(HERE, "dist")
    if not os.path.isfile(os.path.join(dist, "m2k.wasm")):
        sys.exit("publish: no dist/m2k.wasm, and the demo would have no sound: run engines/m2k/build_wasm.sh first")

    cdn = f"https://cdn.jsdelivr.net/pyodide/v{pyodide_version()}/full/"
    commit = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True
    ).stdout.strip()

    if os.path.isdir(DEST):
        shutil.rmtree(DEST)
    os.makedirs(DEST)

    copy_text(os.path.join(HERE, "index.html"), os.path.join(DEST, "index.html"), [
        ("../../docs/", "../"),
        ("<head>\n", f"<head>\n<!-- published by web/pyodide-spike/publish.py from {commit}: edit the source there -->\n"),
    ])
    copy_text(os.path.join(HERE, "main.js"), os.path.join(DEST, "main.js"), [
        ('"./node_modules/pyodide/pyodide.mjs"', f'"{cdn}pyodide.mjs"'),
        ('new URL("./node_modules/pyodide/", import.meta.url).href', f'"{cdn}"'),
        ('"./boot.mjs"', '"./boot.js"'),
        ('"../push2-spike/', '"./push2/'),
        ('"dist/m2k.wasm"', '"m2k.wasm"'),
        ('"dist/pushpin.zip"', '"pushpin.zip"'),
    ])
    copy_text(os.path.join(HERE, "boot.mjs"), os.path.join(DEST, "boot.js"))
    for name in ("replay.js", "m2k.js", "m2k-worklet.js", "master-worklet.js"):
        copy_text(os.path.join(HERE, name), os.path.join(DEST, name))
    for name in ("push2-midi.js", "push2-map.js", "push2-display.js", "panel.js"):
        copy_text(os.path.join(SPIKE, name), os.path.join(DEST, "push2", name))
    for name in ("pushpin.zip", "m2k.wasm"):
        shutil.copyfile(os.path.join(dist, name), os.path.join(DEST, name))

    total = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(DEST) for f in fs)
    print(f"{os.path.relpath(DEST, ROOT)}/: {total // 1024} KB, Pyodide {pyodide_version()} from jsDelivr")


if __name__ == "__main__":
    main()
