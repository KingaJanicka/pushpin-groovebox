// The Push 2's pads, buttons, encoders, touchstrip and LEDs over Web MIDI.
//
// Mirrors what push2_python does for Pushpin, with the same names and
// numbering so Pushpin's modes could sit on top unchanged:
//   pads       notes 36-99, pad_ij = ((99 - n) >> 3, 7 - (99 - n) % 8), row 0 at the top
//   buttons    CC, 127 pressed / 0 released; LED colour = CC value (palette index)
//   encoders   CC, relative (1..63 clockwise, 65..127 counter-clockwise); touch = notes 0-10
//   touchstrip pitch bend
//   LEDs       pads: note on, velocity = palette index, channel = animation
//   palette    sysex F0 00 21 1D 01 01 03 idx r g b w F7 (7-bit pairs), then 05 to apply
//
// Like push2_python this uses the Live port (Pushpin opens push2_python.Push2()
// without use_user_midi_port).

import { BUTTONS, ENCODERS } from "./push2-map.js";

const SYSEX_PREFIX = [0xf0, 0x00, 0x21, 0x1d, 0x01, 0x01];

// push2_python's DEFAULT_COLOR_PALETTE: index -> [rgb name, bw name]
export const DEFAULT_PALETTE = {
  0: ["black", "black"],
  3: ["orange", null],
  8: ["yellow", null],
  15: ["turquoise", null],
  16: [null, "dark_gray"],
  22: ["purple", null],
  25: ["pink", null],
  48: [null, "light_gray"],
  122: ["white", null],
  123: ["light_gray", null],
  124: ["dark_gray", null],
  125: ["blue", null],
  126: ["green", null],
  127: ["red", "white"],
};
const DEFAULT_RGB = 126;
const DEFAULT_BW = 127;

// push2_python ignores everything for a second after the Push first speaks:
// it sends a burst of its own state then
const STARTUP_IGNORE_MS = 1000;

export const padIJ = (n) => [(99 - n) >> 3, 7 - ((99 - n) % 8)];
export const padN = (i, j) => 92 - i * 8 + j;

export class Push2Midi extends EventTarget {
  constructor() {
    super();
    this.access = null;
    this.input = null;
    this.output = null;
    this.palette = { ...DEFAULT_PALETTE };
    this.lastActiveSensing = null;
    this.ignoreUntil = 0;
    this.buttonsByCc = new Map(BUTTONS.map(([cc, name, rgb]) => [cc, { name, rgb }]));
    this.buttonsByName = new Map(BUTTONS.map(([cc, name, rgb]) => [name, { cc, rgb }]));
    this.encodersByCc = new Map(ENCODERS.map(([cc, name]) => [cc, name]));
    this.encodersByTouch = new Map(ENCODERS.map(([, name, touch]) => [touch, name]));
    this._onMessage = (e) => this._handle(e.data);
    // Sees every message sent (or that would be, with no Push): the page's drawn Push uses it
    this.onSend = null;
  }

  static supported() {
    return typeof navigator.requestMIDIAccess === "function";
  }

  /** Ask for MIDI with sysex (the palette needs it). Must run from a click the first time. */
  async init() {
    this.access = await navigator.requestMIDIAccess({ sysex: true });
    this.access.addEventListener("statechange", () => this._emit("ports"));
    return this.ports();
  }

  ports() {
    const list = (m) => [...m.values()].map((p) => ({ id: p.id, name: p.name, state: p.state }));
    return { inputs: list(this.access.inputs), outputs: list(this.access.outputs) };
  }

  /** The Push 2 Live port, by name: macOS "… Live Port", Windows "Ableton Push 2", Linux the first Push port. */
  static guessPort(ports) {
    const push = ports.filter((p) => /push 2/i.test(p.name) && !/user|midiin2|midiout2/i.test(p.name));
    return push.find((p) => /live/i.test(p.name)) || push[0] || null;
  }

  connect(inputId, outputId) {
    this.disconnect();
    this.input = inputId ? this.access.inputs.get(inputId) : null;
    this.output = outputId ? this.access.outputs.get(outputId) : null;
    if (this.input) this.input.addEventListener("midimessage", this._onMessage);
    this.lastActiveSensing = null;
    this.ignoreUntil = performance.now() + STARTUP_IGNORE_MS;
    this._emit("connected", { input: this.input?.name, output: this.output?.name });
  }

  disconnect() {
    if (this.input) this.input.removeEventListener("midimessage", this._onMessage);
    this.input = null;
    this.output = null;
  }

  // ── LEDs ────────────────────────────────────────────────────────────────

  rgbColor(name) {
    if (typeof name === "number") return name;
    for (const [idx, [rgb]] of Object.entries(this.palette)) if (rgb === name) return Number(idx);
    return DEFAULT_RGB;
  }

  bwColor(name) {
    if (typeof name === "number") return name;
    for (const [idx, [, bw]] of Object.entries(this.palette)) if (bw === name) return Number(idx);
    return DEFAULT_BW;
  }

  setPadColor([i, j], color = "white", animation = 0) {
    this.send([0x90 | animation, padN(i, j), this.rgbColor(color)]);
  }

  setAllPads(color = "black") {
    for (let i = 0; i < 8; i++) for (let j = 0; j < 8; j++) this.setPadColor([i, j], color);
  }

  setButtonColor(name, color = "white", animation = 0) {
    const b = this.buttonsByName.get(name);
    if (!b) return;
    const idx = b.rgb ? this.rgbColor(color) : this.bwColor(color);
    if (animation !== 0) {
      // push2_python sets it black and static first, or the animation doesn't show
      this.send([0xb0, b.cc, b.rgb ? this.rgbColor("black") : this.bwColor("black")]);
    }
    this.send([0xb0 | animation, b.cc, idx]);
  }

  setAllButtons(color = "black") {
    for (const name of this.buttonsByName.keys()) this.setButtonColor(name, color);
  }

  /** Palette entry idx = rgb [0..255]x3 (and white w); applied by reapplyPalette(). */
  setPaletteEntry(idx, names, [r, g, b], w = Math.floor((r + g + b) / 3)) {
    const two = (v) => [v % 128, v >> 7];
    this.send([...SYSEX_PREFIX, 0x03, idx, ...two(r), ...two(g), ...two(b), ...two(w), 0xf7]);
    this.palette[idx] = Array.isArray(names) ? names : [names, names];
  }

  reapplyPalette() {
    this.send([...SYSEX_PREFIX, 0x05, 0xf7]);
  }

  send(bytes) {
    if (this.onSend) this.onSend(bytes);
    if (this.output) this.output.send(bytes);
  }

  // ── input ───────────────────────────────────────────────────────────────

  _handle(data) {
    const [status, d1, d2] = data;
    if (status === 0xfe) {
      const first = this.lastActiveSensing === null;
      this.lastActiveSensing = performance.now();
      if (first) {
        this.ignoreUntil = this.lastActiveSensing + STARTUP_IGNORE_MS;
        this._emit("pushAlive");
      }
      return;
    }
    if (performance.now() < this.ignoreUntil) return;

    const type = status & 0xf0;
    if (type === 0x90 || type === 0x80) {
      const on = type === 0x90 && d2 > 0;
      if (d1 >= 36 && d1 <= 99) {
        this._emit(on ? "padPressed" : "padReleased", { n: d1, ij: padIJ(d1), velocity: d2 });
      } else if (this.encodersByTouch.has(d1)) {
        // push2_python: velocity 127 is a touch, anything else a release
        const touched = type === 0x90 && d2 === 127;
        this._emit(touched ? "encoderTouched" : "encoderReleased", { name: this.encodersByTouch.get(d1) });
      }
    } else if (type === 0xa0) {
      if (d1 >= 36 && d1 <= 99) this._emit("padAftertouch", { n: d1, ij: padIJ(d1), value: d2 });
    } else if (type === 0xd0) {
      this._emit("channelAftertouch", { value: d1 });
    } else if (type === 0xb0) {
      if (this.encodersByCc.has(d1)) {
        this._emit("encoderRotated", { name: this.encodersByCc.get(d1), increment: d2 > 63 ? d2 - 128 : d2 });
      } else if (this.buttonsByCc.has(d1)) {
        this._emit(d2 === 127 ? "buttonPressed" : "buttonReleased", { name: this.buttonsByCc.get(d1).name });
      } else if (d1 === 64) {
        this._emit("sustain", { on: d2 >= 64 });
      } else {
        this._emit("touchstrip", { value: d2 });
      }
    } else if (type === 0xe0) {
      // As mido's pitch: -8192..8191
      this._emit("touchstrip", { value: ((d2 << 7) | d1) - 8192 });
    }
  }

  _emit(type, detail = {}) {
    this.dispatchEvent(new CustomEvent(type, { detail }));
  }
}
