#!/bin/sh
# Builds m2k.wasm (m2k_wasm.c: m2k-jack's engine for a web page's AudioWorklet) into engines/m2k/build/.
#
#   engines/m2k/build_wasm.sh
#
# Uses the same patched MONO2K copy as build.sh (run that first, or this runs it), and zig's clang with its
# bundled WASI libc: zig on PATH (brew install zig), or $ZIG (an unpacked release from ziglang.org/download).
# The result needs a few WASI imports, which the worklet stubs out: nothing in the render path touches files
# or the clock.
set -eu

HERE=$(cd "$(dirname "$0")" && pwd)
OUT="$HERE/build"
CORE="$OUT/mono2k"

[ -d "$CORE/firmware/src" ] || "$HERE/build.sh"
ZIG=${ZIG:-zig}
command -v "$ZIG" >/dev/null || { echo "error: needs zig (brew install zig, or set ZIG=/path/to/zig)" >&2; exit 1; }

# shellcheck disable=SC2086
"$ZIG" cc -target wasm32-wasi -mexec-model=reactor -O2 -std=gnu11 \
    -Wall -Wno-unused-function -Wno-unused-variable -Wno-unused-but-set-variable \
    -DM2K_TRACKS=8 -D_WASI_EMULATED_SIGNAL -lwasi-emulated-signal \
    -I"$CORE/firmware/src" -I"$CORE/firmware/gen" \
    -o "$OUT/m2k.wasm" "$HERE/m2k_wasm.c"
echo "built $OUT/m2k.wasm ($(wc -c < "$OUT/m2k.wasm" | tr -d ' ') bytes)"
