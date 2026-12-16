"""Bundle Pushpin's code for Pyodide: dist/pushpin.zip.

    python3 web/pyodide-spike/build.py

Takes the app as committed (git ls-files: the Python, definitions/ and the
JSON state files), leaves out what the browser can't use (tests, docs, the Pi
image scripts, the web spikes themselves) and adds this spike's py/ folder as
web_py/ (the stand-in modules and the host). The page unpacks it to /pushpin.
Uncommitted changes to tracked files are included, as they are on disk.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
OUT = os.path.join(HERE, "dist", "pushpin.zip")

SKIP_PREFIXES = (
    "tests/", "docs/", "archive/", "scripts/", "web/", ".github/", ".claude/", "tools/", "patch_tool/",
    "engines/m2k/patches/", "puredata_nodes/",
)
SKIP_SUFFIXES = (".pdf", ".png", ".key", ".c", ".cpp", ".sh", ".md", ".txt", ".pa", ".conf")


def newest_release() -> str:
    """The newest finished release's tag, which the demo's About page shows."""
    sys.path.insert(0, ROOT)
    from updater import version_key

    tags = subprocess.run(["git", "tag"], cwd=ROOT, check=True, capture_output=True, text=True).stdout.split()
    releases = [t for t in tags if version_key(t) and "-" not in t]
    return max(releases, key=version_key) if releases else ""


def wanted(path: str) -> bool:
    return not path.startswith(SKIP_PREFIXES) and not path.endswith(SKIP_SUFFIXES)


def main() -> None:
    files = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True
    ).stdout.decode().split("\0")
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    count = 0
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as z:
        for path in filter(None, files):
            full = os.path.join(ROOT, path)
            if wanted(path) and os.path.isfile(full):
                z.write(full, path)
                count += 1
        z.writestr(os.path.join("web_py", "release.txt"), newest_release())
        py = os.path.join(HERE, "py")
        for dirpath, _, names in os.walk(py):
            for name in names:
                if name.endswith((".pyc",)) or "__pycache__" in dirpath:
                    continue
                full = os.path.join(dirpath, name)
                z.write(full, os.path.join("web_py", os.path.relpath(full, py)))
                count += 1
    print(f"{OUT}: {count} files, {os.path.getsize(OUT) // 1024} KB")

    # mono2k for the page's AudioWorklet (engines/m2k/build_wasm.sh)
    wasm = os.path.join(ROOT, "engines", "m2k", "build", "m2k.wasm")
    if os.path.isfile(wasm):
        shutil.copyfile(wasm, os.path.join(os.path.dirname(OUT), "m2k.wasm"))
        print(f"copied {wasm}")
    else:
        print(f"no {wasm}: the page will have no sound (engines/m2k/build_wasm.sh builds it)")


if __name__ == "__main__":
    main()
