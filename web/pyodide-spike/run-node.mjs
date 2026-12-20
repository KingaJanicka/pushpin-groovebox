// Headless check: boots Pushpin in Pyodide under Node, presses a few things,
// and reports what it drew and sent. No browser, no Push.
//
//   python3 web/pyodide-spike/build.py && node web/pyodide-spike/run-node.mjs

import { readFileSync } from "node:fs";
import { loadPyodide } from "pyodide";
import { bootPushpin } from "./boot.mjs";

const sent = { midi: 0, sysex: 0, frames: 0, drawOps: 0, osc: 0, synth: [], synthCC: { routed: 0, lost: 0 } };
let lastFrame = [];
let routing = {};
const bridge = {
  midi_send: (bytes) => {
    const b = bytes.toJs ? bytes.toJs() : bytes;
    sent.midi++;
    if (b[0] === 0xf0) sent.sysex++;
  },
  draw: (commands) => {
    lastFrame = commands.toJs();
    commands.destroy();
    sent.frames++;
    sent.drawOps += lastFrame.length;
  },
  // Rough metrics (no canvas in Node): good enough to lay text out
  measure_text: (font, text) => {
    const size = parseFloat(/([\d.]+)px/.exec(font)?.[1] ?? "10");
    return [text.length * size * 0.55, size * 0.75, size * 0.25];
  },
  osc_send: () => sent.osc++,
  master_params: (params) => {
    sent.master = params.toJs({ dict_converter: Object.fromEntries });
    params.destroy();
  },
  reload: () => console.log("(the app asked to restart)"),
  set_routing: (ports) => {
    routing = ports.toJs({ dict_converter: Object.fromEntries });
    ports.destroy();
  },
  synth_midi: (port, bytes) => {
    const b = bytes.toJs ? bytes.toJs() : bytes;
    // A CC the page would play: on a routed port (sounds sent before routing is known are lost)
    if ((b[0] & 0xf0) === 0xb0) sent.synthCC[port in routing ? "routed" : "lost"]++;
    if ((b[0] & 0xf0) === 0x90 && b[2] > 0) sent.synth.push(`${port}: note ${b[1]} vel ${b[2]}`);
  },
};

const zip = new Uint8Array(readFileSync(new URL("dist/pushpin.zip", import.meta.url)));
let py;
try {
  py = await bootPushpin({ loadPyodide, zip, bridge, log: (s) => process.stdout.write(`  py| ${s}\n`) });
} catch (e) {
  console.error(`boot failed: ${String(e.message || e).slice(-4000)}`);
  process.exit(1);
}
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

await wait(1500);
const web = py.pyodide.pyimport("pushpin_web");
console.log("mono2k ports:", web.m2k_ports().toJs({ dict_converter: Object.fromEntries }));
console.log("active engines:", py.pyodide.runPython(
  "[i.active_engine_name for i in __import__('pushpin_web').pysha.instruments.values()]").toJs());
console.log("after start:", py.state(), { ...sent, synth: sent.synth.length });
const texts = lastFrame.filter((c) => c[0] === "show_text").map((c) => c[1]);
console.log("screen text:", texts.slice(0, 40).join(" | "));

// A few presses, as the Push would send them
const press = (name) => {
  py.event("on_button_pressed", name);
  py.event("on_button_released", name);
};
py.event("on_encoder_rotated", "Track1 Encoder", 5);
py.event("on_pad_pressed", 36, [7, 0], 100);
py.event("on_pad_released", 36, [7, 0], 0);
press("Play");
await wait(2000);
console.log("after Play for 2 s:", py.state(), { ...sent, synth: sent.synth.length });
console.log("notes to synths:", sent.synth.slice(0, 8));
press("Play");
press("Layout");
await wait(300);
console.log("after Layout:", py.state());
console.log("screen text:", lastFrame.filter((c) => c[0] === "show_text").map((c) => c[1]).slice(0, 40).join(" | "));
process.exit(0);
