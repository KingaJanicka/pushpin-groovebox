// node --test web/pyodide-spike/test/m2k-wasm.test.mjs
//
// m2k.wasm must sound exactly like m2k-jack: render one script of notes and CCs through
// both (the native binary's --render, and the wasm the way the AudioWorklet drives it)
// and compare the 16-bit samples. Needs engines/m2k/build.sh and build_wasm.sh run first.

import { test } from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const BUILD = new URL("../../../engines/m2k/build/", import.meta.url).pathname;
const NATIVE = join(BUILD, "m2k-jack");
const WASM = join(BUILD, "m2k.wasm");
const RATE = 48000;
const SECONDS = 1.5;

// [seconds, status, d1, d2]: the channel is the track (m2k-jack --script's convention).
// Times are whole frames at 48 kHz, so both renders take each event before the same frame.
const SCRIPT = [
  [0.0, 0xb2, 14, 5],      // track 3: machine 5
  [0.0, 0xb0, 19, 110],    // track 1: into the reverb (MNM Reverb, NRPN 2), with
  ...nrpn(0, 90), ...nrpn(3, 40), ...nrpn(4, 30), ...nrpn(6, 100), ...nrpn(8, 100), // its knobs turned
  [0.0, 0x90, 48, 100],    // track 1: a note
  [0.1, 0x91, 60, 120],    // track 2: an accented note
  [0.25, 0x80, 48, 0],
  [0.3, 0x92, 55, 90],
  [0.4, 0xb0, 72, 20],     // track 1: FILT BASE
  [0.5, 0x90, 50, 100],
  [0.6, 0x81, 60, 0],
  [0.9, 0x80, 50, 0],
  [1.0, 0x82, 55, 0],
];

function nrpn(number, value) {
  return [[0.0, 0xb0, 99, 2], [0.0, 0xb0, 98, number], [0.0, 0xb0, 6, value]];
}

const wasiStub = new Proxy({}, { get: () => () => 0 });

function renderWasm() {
  const { exports: e } = new WebAssembly.Instance(new WebAssembly.Module(readFileSync(WASM)), {
    wasi_snapshot_preview1: wasiStub,
  });
  e._initialize?.();
  assert.equal(e.wm_init(RATE), 1);
  const frames = Math.round(SECONDS * RATE);
  const out = new Int16Array(frames * 2);
  let next = 0;
  for (let i = 0; i < frames; i++) {
    // as --render: every event due by this frame goes in before it
    while (next < SCRIPT.length && Math.round(SCRIPT[next][0] * RATE) <= i) {
      const [, s, d1, d2] = SCRIPT[next++];
      e.wm_midi(s & 15, s, d1, d2, 3);
    }
    e.wm_render(1);
    const buf = new Float32Array(e.memory.buffer, e.wm_out(), 2);
    for (let c = 0; c < 2; c++) {
      out[2 * i + c] = Math.max(-32767, Math.min(32767, Math.round(buf[c] * 32767)));
    }
  }
  return out;
}

function renderNative() {
  const dir = mkdtempSync(join(tmpdir(), "m2k-"));
  const script = join(dir, "s.txt");
  writeFileSync(script, SCRIPT.map((l) => l.join(" ")).join("\n") + "\n");
  const wav = join(dir, "out.wav");
  execFileSync(NATIVE, ["--render", wav, "--rate", String(RATE), "--seconds", String(SECONDS), "--script", script]);
  const b = readFileSync(wav);
  return new Int16Array(b.buffer.slice(b.byteOffset + 44, b.byteOffset + b.length));
}

const have = existsSync(NATIVE) && existsSync(WASM);

test("m2k.wasm renders what m2k-jack renders", { skip: !have && "build m2k-jack and m2k.wasm first" }, () => {
  const native = renderNative();
  const wasm = renderWasm();
  assert.equal(wasm.length, native.length);
  let maxDiff = 0, peak = 0;
  for (let i = 0; i < native.length; i++) {
    maxDiff = Math.max(maxDiff, Math.abs(native[i] - wasm[i]));
    peak = Math.max(peak, Math.abs(native[i]));
  }
  console.log(`peak ${peak}, largest difference ${maxDiff} (of 32767)`);
  assert.ok(peak > 1000, "the script should make sound");
  // The reverb's own filters are floats: where the native compiler fuses a multiply and an add
  // (arm64: a Mac, the Pi) they round differently from wasm, and the reverb carries the difference
  // on. Built with -ffp-contract=off the two match to within 1, as they do on x86.
  const most = process.arch === "arm64" ? 64 : 1;
  assert.ok(maxDiff <= most, `samples differ by up to ${maxDiff}`);
});
