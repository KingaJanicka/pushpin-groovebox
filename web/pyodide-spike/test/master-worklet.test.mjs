// node --test web/pyodide-spike/test/master-worklet.test.mjs
//
// The page's master bus (master-worklet.js: compressor, saturation, EQ and clipper,
// ported from the airwindows-lv2 C), run the way an AudioWorklet runs it: 128-frame blocks.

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
    Math, Float32Array, Float64Array, Number, Object,
  };
  vm.runInNewContext(SOURCE, context);
  const p = new Processor();
  p.send = (ps) => p.port.onmessage({ data: { type: "params", params: ps } });
  // As master_bus.py starts the page's chain: every knob, from the Python defaults
  p.send({
    "comp:pressure": 0.25, "comp:speed": 0.25, "comp:mewiness": 1, "comp:pawclaw": 0.5,
    "comp:output": 0.5, "comp:drywet": 1, "sat:drive": 0.5, "sat:curve": 0.5, "sat:effect": 1,
    "driveL:Gain 1": 1, "driveL:Gain 2": 0,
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

test("with no pressure and the saturation dry, a quiet signal passes, two samples late", () => {
  // (Pressure5's own ClipOnly2 and the bus's each run one 44.1k sample behind)
  const p = makeProcessor({ "comp:pressure": 0 });
  const x = sine(0.1);
  const out = run(p, 2048, x);
  for (let i = 2; i < 2048; i++) assert.ok(Math.abs(out[i] - x(i - 2)) < 1e-6, `frame ${i}`);
});

test("pressure squeezes loud and quiet closer together", () => {
  const settled = (amp) => {
    const out = run(makeProcessor({ "comp:pressure": 0.6 }), RATE, sine(amp));
    return rms(out.slice(RATE / 2));
  };
  const loud = settled(0.9);
  const quiet = settled(0.1);
  assert.ok(loud / quiet < 9 * 0.8, `in 9x apart, out ${(loud / quiet).toFixed(2)}x`);
});

test("a hot signal comes out of Pressure5 under 0 dBFS (its clipper)", () => {
  const out = run(makeProcessor({ "comp:pressure": 0 }), RATE / 4, sine(2.5));
  assert.ok(peak(out) < 1.0, `peak ${peak(out)}`);
});

test("Output at 50% is unity, at 25% a quarter (Pressure5's (2 x value)^2)", () => {
  const level = (output) => {
    const out = run(makeProcessor({ "comp:pressure": 0, "comp:output": output }), 4096, sine(0.2));
    return peak(out.slice(1024));
  };
  assert.ok(Math.abs(level(0.5) - 0.2) < 1e-3);
  assert.ok(Math.abs(level(0.25) - 0.05) < 1e-3);
});

test("Inflamer matches the C at its defaults (drive and curve 50%, fully wet)", () => {
  // drive 0.5: trim 2^-1; curve 0.5: half the "+" shape, half the "-" one
  const p = makeProcessor({ "comp:pressure": 0, "driveL:Gain 1": 0, "driveL:Gain 2": 1 });
  const out = run(p, 1024, () => 0.5);
  const x = 0.25;
  const plus = 2 * x - x * x;
  const minus = x + x ** 3 * 0.25 - (x ** 2 + x ** 4) * 0.0625;
  assert.ok(Math.abs(out[1000] - (0.5 * plus + 0.5 * minus)) < 1e-6, `${out[1000]}`);
});

test("Inflamer's second harmonic shows as a DC offset on a sine", () => {
  const out = run(makeProcessor({ "comp:pressure": 0, "driveL:Gain 1": 0, "driveL:Gain 2": 1, "sat:drive": 1 }), RATE / 4, sine(0.5));
  const mean = out.reduce((a, x) => a + x, 0) / out.length;
  assert.ok(Math.abs(mean) > 1e-3, `mean ${mean}`);
});

test("unknown params and things that aren't numbers are ignored", () => {
  const p = makeProcessor();
  p.send({ "comp:pressure": "loud", "sat:drive": NaN, "nope:x": 1, "comp:nope": 1, "eq:bass": -6 });
  assert.equal(p.params.comp.pressure, 0.25);
  assert.equal(p.params.sat.drive, 0.5);
  assert.equal(p.params.eq.bass, -6);
  assert.ok(!("nope" in p.params) && !("nope" in p.params.comp));
});

test("every control master_bus.py sends exists in the port", () => {
  const python = readFileSync(new URL("../../../master_bus.py", import.meta.url), "utf8");
  const body = python.slice(python.indexOf("def chain_controls"), python.indexOf("def chain_links"));
  const controls = [...body.matchAll(/"([a-z]+):([a-zA-Z]+)":/g)].map(([, node, symbol]) => [node, symbol]);
  assert.ok(controls.length >= 17);
  // Two the port has no knob for: they're fixed, at the level as it comes
  const fixed = controls.filter(([node, symbol]) => !(symbol in (makeProcessor().params[node] ?? {})));
  assert.deepEqual(fixed.map((c) => c.join(":")), ["tape:input", "desk:intrim"]);
});

/** One saturation alone, fed at ``feed``. */
const only = (n, feed, more = {}) => makeProcessor({ "comp:pressure": 0, "driveL:Gain 1": 0, [`driveL:Gain ${n}`]: 1, "preL:Mult": feed, ...more });

/** How much of a sine's output isn't the sine, 0..1. */
function dirt(p, amp = 0.5) {
  const out = run(p, RATE / 2, sine(amp)).slice(RATE / 4 - ((RATE / 4) % 2400));
  let c = 0;
  let s = 0;
  out.forEach((y, i) => {
    c += y * Math.cos((2 * Math.PI * 220 * i) / RATE);
    s += y * Math.sin((2 * Math.PI * 220 * i) / RATE);
  });
  const tone = (2 * Math.hypot(c, s)) / out.length / Math.SQRT2;
  return Math.sqrt(Math.max(1 - (tone / rms(out)) ** 2, 0));
}

test("the four gritty types are far dirtier than Inflate, and dirtier the harder they're fed", () => {
  const inflate = dirt(makeProcessor({ "comp:pressure": 0, "driveL:Gain 1": 0, "driveL:Gain 2": 1, "sat:drive": 1 }));
  for (const [n, low, high] of [[3, 1, 16], [4, 1, 16], [5, 1, 16], [6, 0.13, 1]]) {
    const soft = dirt(only(n, low));
    const hard = dirt(only(n, high));
    assert.ok(hard > 2 * soft && hard > 0.3, `${n}: ${soft.toFixed(3)} -> ${hard.toFixed(3)}`);
    assert.ok(hard > 1.5 * inflate, `${n}: ${hard.toFixed(3)} against Inflate's ${inflate.toFixed(3)}`);
  }
});

test("TapeHack, Drive and Fracture match the C on a steady level", () => {
  const at = (p) => run(p, 512, () => 0.2)[500];
  assert.ok(Math.abs(at(only(3, 1)) - 0.9239 * Math.sin(0.2)) < 1e-4);            // (its series is a sine, nearly)
  assert.ok(Math.abs(at(only(5, 1, { "crunch:drive": 0 })) - 0.2) < 1e-6);        // no shaping: as it comes
  assert.ok(Math.abs(at(only(5, 100, { "crunch:drive": 0 })) - 0.9549) < 2e-2);   // ...up to a hard clip (then ClipOnly2)
  assert.ok(Math.abs(at(only(6, 1, { "fold:fracture": 2.5 })) - 0.9549) < 2e-2);  // sin(pi / 2)
});

test("the EQ at 0 passes everything, and each band turns its own part", () => {
  const gain = (params, hz) => {
    const x = sine(0.1, hz);
    const out = run(makeProcessor({ "comp:pressure": 0, ...params }), RATE / 2, x).slice(RATE / 4);
    return 20 * Math.log10(rms(out) / (0.1 / Math.SQRT2));
  };
  for (const hz of [50, 400, 8000]) assert.ok(Math.abs(gain({}, hz)) < 0.05);
  for (const [band, own, others] of [["bass", 40, [2000, 10000]], ["mid", 400, []], ["treble", 8000, [40, 100]]]) {
    assert.ok(gain({ [`eq:${band}`]: 6 }, own) > 3.5, `${band} up`);
    assert.ok(gain({ [`eq:${band}`]: -6 }, own) < -3.5, `${band} down`);
    for (const hz of others) assert.ok(Math.abs(gain({ [`eq:${band}`]: 6 }, hz)) < 0.3, `${band} at ${hz}`);
  }
});

test("every boost at once still comes out under 0 dBFS", () => {
  const out = run(makeProcessor({ "comp:pressure": 1, "eq:bass": 12, "eq:mid": 12, "eq:treble": 12 }), RATE / 4, sine(0.9));
  assert.ok(peak(out) < 1, `peak ${peak(out)}`);
});

test("stays finite under anything", () => {
  const p = makeProcessor({ "comp:pressure": 1, "comp:speed": 1, "comp:pawclaw": 1, "sat:drive": 1, "sat:curve": 1, "driveL:Gain 1": 0, "driveL:Gain 2": 1 });
  let seed = 1;
  const noise = () => ((seed = (seed * 16807) % 2147483647) / 2147483647 - 0.5) * 8;
  const out = run(p, RATE / 2, noise);
  assert.ok(out.every(Number.isFinite));
});
