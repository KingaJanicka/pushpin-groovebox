#!/bin/bash
#
# Render the printable cheat sheet from tools/cheatsheet/cheatsheet.html:
#   docs/cheatsheet.pdf   A4 landscape, linked from the website's manual
#   docs/cheatsheet.png   the same page as a picture (2x)
#
#   tools/cheatsheet/build.sh
#
# Needs Google Chrome or Chromium (CHROME=/path/to/chrome to choose one).

set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
PAGE="file://$HERE/cheatsheet.html"

CHROME="${CHROME:-}"
if [ -z "$CHROME" ]; then
    for c in "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
             "/Applications/Chromium.app/Contents/MacOS/Chromium" \
             google-chrome chromium chromium-browser; do
        if [ -x "$c" ] || command -v "$c" > /dev/null 2>&1; then CHROME="$c"; break; fi
    done
fi
[ -n "$CHROME" ] || { echo "build.sh: no Chrome found (set CHROME=/path/to/chrome)" >&2; exit 1; }

# A throwaway profile, so this never touches a Chrome you have open
PROFILE="$(mktemp -d)"
trap 'rm -rf "$PROFILE"' EXIT
chrome() {
    "$CHROME" --headless=new --disable-gpu --no-first-run --no-default-browser-check \
        --user-data-dir="$PROFILE" --hide-scrollbars --virtual-time-budget=3000 "$@" 2> /dev/null
}

chrome --no-pdf-header-footer --print-to-pdf="$ROOT/docs/cheatsheet.pdf" "$PAGE"
chrome --window-size=1123,794 --force-device-scale-factor=2 --screenshot="$ROOT/docs/cheatsheet.png" "$PAGE"

echo "docs/cheatsheet.pdf: $(du -k "$ROOT/docs/cheatsheet.pdf" | cut -f1) KB"
echo "docs/cheatsheet.png: $(du -k "$ROOT/docs/cheatsheet.png" | cut -f1) KB"
