// Demo wiring for the spike: everything the Push does shows on its own screen
// and LEDs, so one look at the hardware says whether both halves work.
//   Track encoders 1-8   a level per column: drawn on the screen and as a meter on the pads
//   Tempo/Swing/Master   values at the top of the screen
//   pads                 light the pin's crimson while held (a palette entry set by sysex)
//   Play                 runs a playhead across the pads at 120 bpm (a stream of LED updates)
//   every button         dimly lit, so all of them show; white while held, name on the screen

import { Push2Midi } from "./push2-midi.js";
import { Push2Display, WIDTH, HEIGHT } from "./push2-display.js";
import { Panel } from "./panel.js";

const $ = (id) => document.getElementById(id);
const canvas = $("screen");
const ctx = canvas.getContext("2d", { willReadFrequently: true });

const COLUMN_COLORS = ["red", "orange", "yellow", "green", "turquoise", "blue", "purple", "pink"];
const PIN = 4; // palette index we redefine as the logo's crimson
const CSS = {
  orange: "#f80", yellow: "#ee0", turquoise: "#2dd", purple: "#93f", pink: "#f6c", blue: "#36f", green: "#3c3", red: "#f22",
};

const state = {
  levels: Array(8).fill(64),
  touched: new Set(),
  globals: { "Tempo Encoder": 120, "Swing Encoder": 50, "Master Encoder": 100 },
  held: new Map(), // pad n -> velocity
  lastEvent: "waiting for the Push…",
  touchstrip: null,
  playing: false,
  step: 0,
};

// ── log ─────────────────────────────────────────────────────────────────

const logLines = [];
function log(text) {
  logLines.push(`${new Date().toISOString().slice(11, 23)}  ${text}`);
  if (logLines.length > 300) logLines.shift();
  $("log").textContent = logLines.join("\n");
  $("log").scrollTop = 1e9;
}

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
  const el = $(id);
  el.textContent = text;
  el.className = `status ${ok ? "ok" : "bad"}`;
}

const problems = [];
if (!Push2Midi.supported()) problems.push("This browser has no Web MIDI (Safari doesn't).");
if (!Push2Display.supported()) problems.push("This browser has no WebUSB (Firefox and Safari don't), so no display.");
if (!window.isSecureContext) problems.push("Serve this page over https or from localhost: WebUSB and Web MIDI need a secure context.");
if (problems.length) {
  $("unsupported").style.display = "block";
  $("unsupported").textContent = problems.join(" ");
}
$("midiBtn").disabled = !Push2Midi.supported();
$("usbBtn").disabled = !Push2Display.supported();

$("midiBtn").onclick = async () => {
  try {
    await midi.init();
    fillPorts();
    connectSelected();
  } catch (e) {
    log(`MIDI access refused: ${e.message}`);
    setStatus("midiStatus", "MIDI: refused", false);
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
  if (ok) setUpLeds();
}

$("usbBtn").onclick = async () => {
  try {
    await display.request();
  } catch (e) {
    log(`display: ${e.message}`);
    setStatus("usbStatus", "display: not connected", false);
  }
};
display.reconnect().catch((e) => log(`display: ${e.message}`));
display.start(() => ctx.getImageData(0, 0, WIDTH, HEIGHT).data, 30);

// ── LEDs ────────────────────────────────────────────────────────────────

const padLeds = new Map(); // pad "i,j" -> colour sent, so only changes go out

// A button's resting light: the upper row in its column's colour, Play green
// (pulsing while playing), every other button dim, so all of them show
function restingColor(name) {
  const m = /^Upper Row (\d)$/.exec(name);
  if (m) return [COLUMN_COLORS[m[1] - 1], 0];
  if (name === "Play") return state.playing ? ["green", 9] : ["green", 0];
  return ["dark_gray", 0];
}

function setUpLeds() {
  midi.setPaletteEntry(PIN, "pin", [168, 8, 56]);
  midi.reapplyPalette();
  padLeds.clear();
  for (const name of midi.buttonsByName.keys()) midi.setButtonColor(name, ...restingColor(name));
  updatePads();
  log("LEDs set up: every button lit, palette entry 4 = #a80838 by sysex");
}

function padColor(i, j) {
  const n = 92 - i * 8 + j;
  if (state.held.has(n)) return "pin";
  if (state.playing && j === state.step % 8 && i === 0) return "white";
  const lit = Math.round((state.levels[j] / 127) * 8);
  return 7 - i < lit ? COLUMN_COLORS[j] : "black";
}

function updatePads() {
  for (let i = 0; i < 8; i++) {
    for (let j = 0; j < 8; j++) {
      const c = padColor(i, j);
      const key = `${i},${j}`;
      if (padLeds.get(key) !== c) {
        padLeds.set(key, c);
        midi.setPadColor([i, j], c === "pin" ? PIN : c);
      }
    }
  }
}

// ── events (from the Push, or the page's fake pads) ────────────────────

function on(type, fn) {
  midi.addEventListener(type, (e) => fn(e.detail));
}

on("pushAlive", () => {
  log("Push 2 is talking (active sensing)");
  setUpLeds();
});
on("padPressed", ({ n, ij, velocity }) => {
  state.held.set(n, velocity);
  state.lastEvent = `pad ${n} (${ij}) pressed, velocity ${velocity}`;
  log(state.lastEvent);
  updatePads();
});
on("padReleased", ({ n, ij }) => {
  state.held.delete(n);
  log(`pad ${n} (${ij}) released`);
  updatePads();
});
on("padAftertouch", ({ n, value }) => {
  if (state.held.has(n)) state.held.set(n, value);
});
on("buttonPressed", ({ name }) => {
  state.lastEvent = `button: ${name}`;
  log(`${name} pressed`);
  if (name === "Play") {
    state.playing = !state.playing;
    midi.setButtonColor("Play", ...restingColor("Play"));
  } else {
    midi.setButtonColor(name, "white");
  }
});
on("buttonReleased", ({ name }) => {
  log(`${name} released`);
  if (name === "Play") return;
  midi.setButtonColor(name, ...restingColor(name));
});
on("encoderRotated", ({ name, increment }) => {
  const t = /^Track(\d) Encoder$/.exec(name);
  if (t) {
    const j = t[1] - 1;
    state.levels[j] = Math.max(0, Math.min(127, state.levels[j] + increment));
    updatePads();
  } else {
    state.globals[name] = (state.globals[name] ?? 0) + increment;
  }
  state.lastEvent = `${name} ${increment > 0 ? "+" : ""}${increment}`;
});
on("encoderTouched", ({ name }) => state.touched.add(name));
on("encoderReleased", ({ name }) => state.touched.delete(name));
on("touchstrip", ({ value }) => {
  state.touchstrip = value;
  state.lastEvent = `touchstrip ${value}`;
});
on("sustain", ({ on: down }) => log(`sustain ${down ? "down" : "up"}`));

// The drawn Push lights up before any hardware is connected
setUpLeds();

// Playhead: 16ths at 120 bpm
setInterval(() => {
  if (!state.playing) return;
  state.step++;
  updatePads();
}, 125);

// ── the screen ──────────────────────────────────────────────────────────

function draw() {
  ctx.fillStyle = "#000";
  ctx.fillRect(0, 0, WIDTH, HEIGHT);

  ctx.fillStyle = "#a80838";
  ctx.fillRect(0, 0, WIDTH, 22);
  ctx.fillStyle = "#fff";
  ctx.font = "bold 14px sans-serif";
  ctx.textBaseline = "middle";
  ctx.fillText("PUSHPIN · browser spike", 8, 11);
  ctx.font = "13px sans-serif";
  const g = state.globals;
  ctx.textAlign = "right";
  ctx.fillText(`tempo ${g["Tempo Encoder"]}   swing ${g["Swing Encoder"]}   master ${g["Master Encoder"]}`, WIDTH - 8, 11);
  ctx.textAlign = "left";

  for (let j = 0; j < 8; j++) {
    const x = j * 120;
    const cx = x + 60;
    const touched = state.touched.has(`Track${j + 1} Encoder`);
    ctx.fillStyle = touched ? "#fff" : "#888";
    ctx.font = "12px sans-serif";
    ctx.textAlign = "center";
    ctx.fillText(`Track ${j + 1}`, cx, 38);
    // arc from 7 o'clock to 5 o'clock, like a knob
    const a0 = Math.PI * 0.75;
    const span = Math.PI * 1.5;
    ctx.lineWidth = 6;
    ctx.strokeStyle = "#333";
    ctx.beginPath();
    ctx.arc(cx, 86, 26, a0, a0 + span);
    ctx.stroke();
    ctx.strokeStyle = CSS[COLUMN_COLORS[j]];
    ctx.beginPath();
    ctx.arc(cx, 86, 26, a0, a0 + span * (state.levels[j] / 127));
    ctx.stroke();
    ctx.fillStyle = "#fff";
    ctx.font = "bold 15px sans-serif";
    ctx.fillText(String(state.levels[j]), cx, 88);
    if (j > 0) {
      ctx.fillStyle = "#222";
      ctx.fillRect(x, 30, 1, 90);
    }
  }
  ctx.textAlign = "left";

  ctx.fillStyle = "#ccc";
  ctx.font = "13px sans-serif";
  ctx.fillText(state.lastEvent, 8, 140);
  if (state.touchstrip !== null) {
    ctx.fillStyle = "#333";
    ctx.fillRect(700, 134, 250, 12);
    ctx.fillStyle = "#a80838";
    const f = state.touchstrip < 0 || state.touchstrip > 127 ? (state.touchstrip + 8192) / 16383 : state.touchstrip / 127;
    ctx.fillRect(700, 134, 250 * f, 12);
  }
  if (state.playing) {
    ctx.fillStyle = "#3c3";
    ctx.fillText(`▶ step ${(state.step % 16) + 1}`, 600, 140);
  }

  panel.drawScreen();
  const s = display.stats;
  $("fps").textContent = display.connected ? `frames ${s.frames}, last ${s.lastMs.toFixed(1)} ms, errors ${s.errors}` : "";
  requestAnimationFrame(draw);
}
requestAnimationFrame(draw);
log("ready: connect MIDI and the display");
