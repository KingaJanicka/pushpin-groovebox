// The page: boots Pushpin in Pyodide and is its hardware. Pushpin's LEDs go to
// the drawn Push and (when connected) the real one over Web MIDI; its screen is
// replayed on a canvas, shown here and sent over WebUSB; the Push's input,
// real or drawn, goes to app.py's handlers.

import { loadPyodide } from "./node_modules/pyodide/pyodide.mjs";
import { bootPushpin, PUSH_EVENTS } from "./boot.mjs";
import { replay, WIDTH, HEIGHT } from "./replay.js";
import { Push2Midi } from "../push2-spike/push2-midi.js";
import { Push2Display } from "../push2-spike/push2-display.js";
import { Panel } from "../push2-spike/panel.js";
import { M2KSynth } from "./m2k.js";

const $ = (id) => document.getElementById(id);
const canvas = $("screen");
const ctx = canvas.getContext("2d", { willReadFrequently: true });
const measureCtx = new OffscreenCanvas(1, 1).getContext("2d");

// ── log ─────────────────────────────────────────────────────────────────

const lines = [];
let logDirty = false;
let missingWavetables = 0; // Surge's wavetables aren't bundled: one line for all of them, not hundreds
function log(text) {
  if (/^Wavetable '.*' not found$/.test(text)) {
    if (missingWavetables++ === 0) text = "Surge XT's wavetables aren't bundled: its wavetable menus are empty";
    else return;
  }
  lines.push(`${new Date().toISOString().slice(11, 23)}  ${text}`);
  if (lines.length > 400) lines.splice(0, lines.length - 400);
  logDirty = true;
}
// Shown only when asked for (remembered in this browser); it keeps the lines meanwhile
const showLog = (on) => {
  $("grid").classList.toggle("show-log", on);
  $("showLog").checked = on;
  if (on) $("log").scrollTop = 1e9;
};
showLog(localStorage.getItem("pushpin-demo-show-log") === "1");
$("showLog").addEventListener("change", (e) => {
  localStorage.setItem("pushpin-demo-show-log", e.target.checked ? "1" : "0");
  showLog(e.target.checked);
});
setInterval(() => {
  if (!logDirty) return;
  logDirty = false;
  $("log").textContent = lines.join("\n");
  $("log").scrollTop = 1e9;
}, 200);

// ── hardware ────────────────────────────────────────────────────────────

const midi = new Push2Midi();
const panel = new Panel($("panel"), midi, canvas);
midi.onSend = (bytes) => panel.showOutgoing(bytes);
const display = new Push2Display({
  onStatus: (s) => {
    log(s);
    setStatus("usbStatus", `display: ${display.connected ? "connected" : "not connected"}`, display.connected);
  },
});

function setStatus(id, text, ok) {
  $(id).textContent = text;
  $(id).className = `status ${ok ? "ok" : "bad"}`;
}

// ── mono2k (sound) ──────────────────────────────────────────────────────

let synth = null;
let m2kTracks = {}; // "Pushpin 0 m2k" -> 0: set by Python (set_routing) before it sends any sound
let volumePort = -1;
try {
  synth = await M2KSynth.create("dist/m2k.wasm", "m2k-worklet.js", "master-worklet.js");
  synth.ready.then((r) => log(`mono2k playing at ${r.sampleRate} Hz`));
} catch (e) {
  log(`no sound: m2k.wasm didn't load (${e.message}). Build it: engines/m2k/build_wasm.sh, then build.py`);
}
// Browsers start audio only from a click or key: the first one anywhere does it
// (iOS counts only a finished tap, not a touch going down, so it's tried on both)
const startAudio = () => synth && !synth.running && synth.resume().then(() => setSound());
for (const type of ["pointerdown", "pointerup", "touchend", "click", "keydown"]) addEventListener(type, startAudio, { capture: true });
// iOS: play through the ring/silent switch, as music apps do (Safari 17+)
if (navigator.audioSession) navigator.audioSession.type = "playback";
function setSound() {
  const on = synth && synth.running;
  let text = synth ? (on ? "sound: on (mono2k)" : "sound: click anywhere to start") : "sound: m2k.wasm missing";
  if (on) {
    const db = synth.peakDb();
    text += db > -90 ? ` ${db.toFixed(0)} dB` : " (silent)";
    // What the browser adds between a note and the speakers (outputLatency: 0 where it isn't reported)
    const [buffer, output] = synth.latencyMs();
    text += ` · ${synth.ctx.sampleRate / 1000} kHz, latency ${buffer} ms buffer + ${output ? output + " ms output" : "output not reported"}`;
  }
  setStatus("soundStatus", text, on);
}
setInterval(setSound, 250);
window.pushpinSynth = () => synth; // for the console
window.pushpinMidi = midi; // (the Push connection: test/ feeds it raw Push MIDI)

// ── Pushpin ─────────────────────────────────────────────────────────────

let notesLogged = 0;
const bridge = {
  midi_send: (bytes) => {
    const b = bytes.toJs ? bytes.toJs() : bytes;
    if (bytes.destroy) bytes.destroy();
    midi.send(b);
  },
  draw: (commands) => {
    const cmds = commands.toJs();
    commands.destroy();
    replay(ctx, cmds);
    panel.drawScreen();
  },
  measure_text: (font, text) => {
    measureCtx.font = font;
    const m = measureCtx.measureText(text);
    return [m.width, m.actualBoundingBoxAscent, m.actualBoundingBoxDescent];
  },
  osc_send: (port, address, args) => {
    const a = args.toJs ? args.toJs() : args;
    if (args.destroy) args.destroy();
    // A track fader: /vol_<channel> on the volume node's port, two channels a track
    const vol = port === volumePort && /^\/vol_(\d+)$/.exec(address);
    if (vol && synth && vol[1] % 2 === 0) synth.gain(vol[1] / 2, a[0]);
    if ($("logOsc").checked) log(`OSC :${port} ${address} ${a.join(" ")}`);
  },
  // Settings > restart / update: a restart is a reload here (the sweep turns this off)
  reload: () => {
    if (window.pushpinNoReload) log("(restart asked for: not reloading while pushpinNoReload is set)");
    else location.reload();
  },
  // Which port plays which mono2k track, and where the faders go: before the first sound is sent
  set_routing: (ports, volume) => {
    m2kTracks = ports.toJs({ dict_converter: Object.fromEntries });
    ports.destroy();
    volumePort = volume;
    log(`mono2k tracks: ${Object.entries(m2kTracks).map(([p, t]) => `${p} → ${t + 1}`).join(", ")}`);
  },
  // The master bus's knobs (master_bus.py's "<node>:<symbol>" names), as they change
  master_params: (params) => {
    const p = params.toJs ? params.toJs({ dict_converter: Object.fromEntries }) : params;
    if (params.destroy) params.destroy();
    if (synth) synth.master(p);
    if ($("logOsc").checked) log(`master: ${Object.entries(p).map(([k, v]) => `${k}=${v}`).join(" ")}`);
  },
  synth_midi: (port, bytes) => {
    const b = bytes.toJs ? bytes.toJs() : bytes;
    if (bytes.destroy) bytes.destroy();
    const track = m2kTracks[port];
    const kind = b[0] & 0xf0;
    const isNote = kind === 0x90 || kind === 0x80 || b[0] >= 0xf8;
    // While audio is off, notes and clock would only pile up; sounds (CCs, NRPNs) still go in
    if (synth && track !== undefined && (!isNote || synth.running)) synth.midi(track, b);
    if ($("logNotes").checked && kind === 0x90 && b[2] > 0 && notesLogged++ < 5000) {
      log(`♪ ${port}: note ${b[1]} velocity ${b[2]}`);
    }
  },
};

let py = null;
try {
  const zip = new Uint8Array(await (await fetch("dist/pushpin.zip")).arrayBuffer());
  py = await bootPushpin({
    loadPyodide,
    zip,
    bridge,
    indexURL: new URL("./node_modules/pyodide/", import.meta.url).href,
    log,
    persist: true,
  });
} catch (e) {
  log(`Pushpin failed to start: ${e.message || e}`);
  $("loading").textContent = "failed to start: see the log";
  throw e;
}

window.pushpin = py; // for poking at it from the console

// The drawn knobs: what each one turns (for the range guide beside the finger), and
// full-size clicks while one is dragged (pushpin_web.knob_info, exact_knobs)
{
  const web = py.pyodide.pyimport("pushpin_web");
  panel.knobInfo = (name) => {
    const info = web.knob_info(name);
    if (!info) return null;
    const out = info.toJs({ dict_converter: Object.fromEntries });
    info.destroy();
    return out;
  };
  panel.onKnobDrag = (on) => web.exact_knobs(on);
}

// What Pushpin saves stays in this browser, as it stays on the Pi's card: stored
// every few seconds and when the page goes away
// Browsers may clear "best-effort" storage when the disk runs low: once something
// has been saved, ask for it to be kept (Chrome decides by itself, Firefox asks)
let askedToKeep = false;
const keepStorage = async () => {
  if (askedToKeep || !navigator.storage?.persist) return;
  askedToKeep = true;
  const kept = (await navigator.storage.persisted()) || (await navigator.storage.persist());
  log(kept ? "saved state: kept by this browser until you clear it" : "saved state: kept while the browser has room (it didn't grant permanent storage)");
};
const saveNow = (force = false) =>
  !window.pushpinNoSave &&
  py.save(force).then((n) => n && keepStorage()).catch((e) => log(`saving: ${e.message || e}`));
// One tab saves: two would each write their own Pushpin over the other's
if (navigator.locks) {
  navigator.locks.request("pushpin-demo-saved-state", { ifAvailable: true }, (lock) => {
    if (!lock) {
      window.pushpinNoSave = true;
      log("this demo is open in another tab: what you change here won't be saved (close the other tab and reload to save)");
      return;
    }
    return new Promise(() => {}); // held while this page is open
  });
}
setInterval(saveNow, 3000);
addEventListener("pagehide", () => saveNow(true));
$("forgetBtn").disabled = false;
$("forgetBtn").onclick = async () => {
  if (!confirm("Forget every sequence, sound and setting saved in this browser, and start again?")) return;
  window.pushpinNoSave = true;
  await py.forget();
  location.reload();
};
setSound();

for (const [type, toArgs] of Object.entries(PUSH_EVENTS)) {
  midi.addEventListener(type, (e) => {
    const [action, ...args] = toArgs(e.detail);
    py.event(action, ...args);
  });
}
midi.addEventListener("pushAlive", () => {
  log("Push 2 is talking: sending it Pushpin's palette and lights");
  py.pyodide.pyimport("pushpin_web").push_connected();
});

setInterval(() => {
  const s = py.state();
  $("appStatus").textContent =
    `${s.fps} fps · ${s.instrument} · ${s.playing ? "▶ playing" : "stopped"} · ${s.tempo} bpm · ` +
    `${s.modes.join(", ")}${s.errors ? ` · ${s.errors} errors` : ""}`;
  $("appStatus").className = `status ${s.errors ? "bad" : "ok"}`;
}, 500);

// ── connect buttons ─────────────────────────────────────────────────────

$("midiBtn").disabled = !Push2Midi.supported();
$("usbBtn").disabled = !Push2Display.supported();

$("midiBtn").onclick = async () => {
  try {
    await midi.init();
    fillPorts();
    connectSelected();
  } catch (e) {
    log(`MIDI access refused: ${e.message}`);
  }
};
$("inSel").onchange = $("outSel").onchange = () => connectSelected();
midi.addEventListener("ports", () => fillPorts());

function fillPorts() {
  const { inputs, outputs } = midi.ports();
  for (const [sel, list] of [[$("inSel"), inputs], [$("outSel"), outputs]]) {
    const keep = sel.value;
    sel.innerHTML = `<option value="">(none)</option>` +
      list.map((p) => `<option value="${p.id}">${p.name}${p.state === "connected" ? "" : " (gone)"}</option>`).join("");
    const guess = Push2Midi.guessPort(list);
    sel.value = keep && list.some((p) => p.id === keep) ? keep : guess ? guess.id : "";
  }
}

function connectSelected() {
  midi.connect($("inSel").value, $("outSel").value);
  const ok = !!(midi.input && midi.output);
  setStatus("midiStatus", ok ? `MIDI: ${midi.input.name}` : "MIDI: pick the Push 2 Live port", ok);
  if (ok) py.pyodide.pyimport("pushpin_web").push_connected();
}

$("usbBtn").onclick = async () => {
  try {
    await display.request();
  } catch (e) {
    log(`display: ${e.message}`);
  }
};
display.reconnect().catch((e) => log(`display: ${e.message}`));
display.start(() => ctx.getImageData(0, 0, WIDTH, HEIGHT).data, 30);
