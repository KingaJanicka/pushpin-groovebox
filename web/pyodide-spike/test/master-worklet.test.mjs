// node --test web/pyodide-spike/test/master-worklet.test.mjs
//
// The page's master bus (master-worklet.js: Airwindows Pressure5 -> Inflamer, ported
// from the airwindows-lv2 C), run the way an AudioWorklet runs it: 128-frame blocks.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const RATE = 48000;
const BLOCK = 128;
const SOURCE = readFileSync(new URL("../master-worklet.js", import.meta.url), "utf8");

/** A fresh processor, as the browser would make one; send() posts it params. */
function makeProcessor(params = {}) {
  let Processor = null;
  const context = {
    sampleRate: RATE,
    AudioWorkletProcessor: class {
      constructor() {
        this.port = { onmessage: null };
      }
    },
    registerProcessor: (name, cls) => {
      assert.equal(name, "pushpin-master");
      Processor = cls;
    },
    Math, Float64Array, Number, Object,
  };
  vm.runInNewContext(SOURCE, context);
  const p = new Processor();
  p.send = (ps) => p.port.onmessage({ data: { type: "params", params: ps } });
  // As master_bus.py starts the page's chain: every knob, from the Python defaults
  p.send({
    "comp:pressure": 0.25, "comp:speed": 0.25, "comp:mewiness": 1, "comp:pawclaw": 0.5,
    "comp:output": 0.5, "comp:drywet": 1, "sat:drive": 0.5, "sat:curve": 0.5, "sat:effect": 0.5,
    ...params,
  });
  return p;
}

/** Run stereo ``input`` (a function of the frame) for ``frames``; the left output. */
function run(p, frames, input) {
  const out = [];
  for (let start = 0; start < frames; start += BLOCK) {
    const L = new Float32Array(BLOCK);
    const R = new Float32Array(BLOCK);
    for (let i = 0; i < BLOCK; i++) L[i] = R[i] = input(start + i);
    const oL = new Float32Array(BLOCK);
    const oR = new Float32Array(BLOCK);
    p.process([[L, R]], [[oL, oR]]);
    out.push(...oL);
  }
  return out;
}

const sine = (amp, hz = 220) => (i) => amp * Math.sin((2 * Math.PI * hz * i) / RATE);
const peak = (xs) => Math.max(...xs.map(Math.abs));
const rms = (xs) => Math.sqrt(xs.reduce((a, x) => a + x * x, 0) / xs.length);

test("silence in, silence out", () => {
  const out = run(makeProcessor(), RATE / 10, () => 0);
  assert.ok(peak(out) < 1e-9);
});

test("no input connected yet: silence, not an error", () => {
  const p = makeProcessor();
  const oL = new Float32Array(BLOCK).fill(1);
  const oR = new Float32Array(BLOCK).fill(1);
  p.process([[]], [[oL, oR]]);
  assert.equal(peak([...oL, ...oR]), 0);
});

test("with no pressure and the saturation dry, a quiet signal passes, one sample late", () => {
  // (Pressure5's own ClipOnly2 runs one 44.1k sample behind: one frame at 48 kHz)
  const p = makeProcessor({ "comp:pressure": 0, "sat:effect": 0 });
  const x = sine(0.1);
  const out = run(p, 2048, x);
  for (let i = 1; i < 2048; i++) assert.ok(Math.abs(out[i] - x(i - 1)) < 1e-6, `frame ${i}`);
});

test("pressure squeezes loud and quiet closer together", () => {
  const settled = (amp) => {
    const out = run(makeProcessor({ "comp:pressure": 0.6, "sat:effect": 0 }), RATE, sine(amp));
    return rms(out.slice(RATE / 2));
  };
  const loud = settled(0.9);
  const quiet = settled(0.1);
  assert.ok(loud / quiet < 9 * 0.8, `in 9x apart, out ${(loud / quiet).toFixed(2)}x`);
});

test("a hot signal comes out of Pressure5 under 0 dBFS (its clipper)", () => {
  const out = run(makeProcessor({ "comp:pressure": 0, "sat:effect": 0 }), RATE / 4, sine(2.5));
  assert.ok(peak(out) < 1.0, `peak ${peak(out)}`);
});

test("Output at 50% is unity, at 25% a quarter (Pressure5's (2 x value)^2)", () => {
  const level = (output) => {
    const out = run(makeProcessor({ "comp:pressure": 0, "comp:output": output, "sat:effect": 0 }), 4096, sine(0.2));
    return peak(out.slice(1024));
  };
  assert.ok(Math.abs(level(0.5) - 0.2) < 1e-3);
  assert.ok(Math.abs(level(0.25) - 0.05) < 1e-3);
});

test("Inflamer matches the C at its defaults (drive and curve 50%, fully wet)", () => {
  // drive 0.5: trim 2^-1; curve 0.5: half the "+" shape, half the "-" one
  const p = makeProcessor({ "comp:pressure": 0, "sat:effect": 1 });
  const out = run(p, 1024, () => 0.5);
  const x = 0.25;
  const plus = 2 * x - x * x;
  const minus = x + x ** 3 * 0.25 - (x ** 2 + x ** 4) * 0.0625;
  assert.ok(Math.abs(out[1000] - (0.5 * plus + 0.5 * minus)) < 1e-6, `${out[1000]}`);
});

test("Inflamer's second harmonic shows as a DC offset on a sine", () => {
  const out = run(makeProcessor({ "comp:pressure": 0, "sat:effect": 1, "sat:drive": 1 }), RATE / 4, sine(0.5));
  const mean = out.reduce((a, x) => a + x, 0) / out.length;
  assert.ok(Math.abs(mean) > 1e-3, `mean ${mean}`);
});

test("params out of range are clamped, unknown ones ignored", () => {
  const p = makeProcessor();
  p.send({ "comp:pressure": 7, "sat:drive": -3, "nope:x": 1, "comp:nope": 1 });
  assert.equal(p.nodes.comp.p.pressure, 1);
  assert.equal(p.nodes.sat.p.drive, 0);
  assert.ok(!("nope" in p.nodes.comp.p));
});

test("every knob master_bus.py names exists in the port", () => {
  const python = readFileSync(new URL("../../../master_bus.py", import.meta.url), "utf8");
  const controls = [...python.matchAll(/MasterParam\("[^"]+", "[^"]+", "([a-z]+):([a-z]+)"/g)];
  assert.ok(controls.length >= 9);
  const p = makeProcessor();
  for (const [, node, symbol] of controls) assert.ok(symbol in p.nodes[node].p, `${node}:${symbol}`);
});

test("stays finite under anything", () => {
  const p = makeProcessor({ "comp:pressure": 1, "comp:speed": 1, "comp:pawclaw": 1, "sat:drive": 1, "sat:curve": 1, "sat:effect": 1 });
  let seed = 1;
  const noise = () => ((seed = (seed * 16807) % 2147483647) / 2147483647 - 0.5) * 8;
  const out = run(p, RATE / 2, noise);
  assert.ok(out.every(Number.isFinite));
});
