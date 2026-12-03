// The whole Push 2 drawn on the page: every button, encoder, the touchstrip,
// the pads and the display. Geometry is the docs site's interactive manual's
// (docs/assets/manual.js), names are push2_python's.
//
// The LEDs show what was actually sent to the Push (Panel.showOutgoing() decodes
// the MIDI bytes), so the page and the hardware can be compared side by side.
//
// With no Push plugged in, the drawing is played with the mouse:
//   buttons, pads     click (held while the mouse button is down)
//   encoders          drag up/down, or scroll; touched while the pointer is on them
//   touchstrip        drag
//   holding two things at once (Shift + pad, a step + an encoder, ...):
//                     right-click a button or pad to latch it held, right-click again
//                     to let go; the keyboard's Shift and Alt hold Shift and Select

const NS = "http://www.w3.org/2000/svg";
const W = 800, H = 643;
const COL_X = (i) => 146 + i * 61;
const PAD_W = 54, PAD_H = 40, PAD_Y = 255, ROW = 46;
const ENC_Y = 32;

// [push2_python name, printed label, x, y, w, h, icon]
const SIDE_BUTTONS = [
  ["Tap Tempo", "Tap Tempo", 12, 61, 55, 24], ["Metronome", "Metronome", 68, 61, 56, 24],
  ["Delete", "Delete", 12, 107, 43, 40], ["Undo", "Undo", 12, 148, 43, 42],
  ["Mute", "Mute", 12, 213, 36, 24], ["Solo", "Solo", 49, 213, 36, 24], ["Stop", "Stop Clip", 86, 213, 38, 24],
  ["Convert", "Convert", 12, 255, 43, 37], ["Double Loop", "Double Loop", 12, 293, 43, 37], ["Quantize", "Quantize", 12, 331, 43, 38],
  ["Duplicate", "Duplicate", 12, 375, 43, 38], ["New", "New", 12, 414, 43, 38],
  ["Fixed Length", "Fixed Length", 12, 463, 43, 36], ["Automate", "Automate", 12, 500, 43, 36],
  ["Record", "", 12, 538, 43, 38, "record"], ["Play", "", 12, 579, 43, 41, "play"],
  ["Setup", "Setup", 705, 61, 40, 24], ["User", "User", 746, 61, 40, 24],
  ["Add Device", "Add Device", 651, 107, 42, 40], ["Add Track", "Add Track", 651, 148, 42, 42],
  ["Device", "Device", 705, 107, 40, 40], ["Mix", "Mix", 746, 107, 40, 40],
  ["Browse", "Browse", 705, 148, 40, 42], ["Clip", "Clip", 746, 148, 40, 42],
  ["Master", "Master", 651, 213, 42, 24],
  ["Repeat", "Repeat", 705, 393, 40, 40], ["Accent", "Accent", 746, 393, 40, 40],
  ["Scale", "Scale", 705, 434, 40, 36], ["Layout", "Layout", 746, 434, 40, 36],
  ["Note", "Note", 705, 471, 40, 34], ["Session", "Session", 746, 471, 40, 34],
  ["Shift", "Shift", 705, 595, 40, 25], ["Select", "Select", 746, 595, 40, 25],
];
// [x, y, size, names clockwise from the top, words]
const DIAMONDS = [
  [705, 213, 81, ["Up", "Right", "Down", "Left"], ["", "", "", ""]],
  [705, 510, 81, ["Octave Up", "Page Right", "Octave Down", "Page Left"], ["Octave", "Page", "Octave", "Page"]],
];
const SCENE = ["1/32t", "1/32", "1/16t", "1/16", "1/8t", "1/8", "1/4t", "1/4"];

// What the default palette's named entries look like; redefined entries use their sent RGB
const NAMED_CSS = {
  black: "#1c1c1c", orange: "#f80", yellow: "#ee0", turquoise: "#2dd", purple: "#93f", pink: "#f6c",
  white: "#fff", light_gray: "#aaa", dark_gray: "#555", blue: "#36f", green: "#3c3", red: "#f22",
};
const OFF = "#1c1c1c";

function el(tag, attrs, parent) {
  const e = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  if (parent) parent.appendChild(e);
  return e;
}

// Encoder feel: one click per this many pixels dragged or scrolled
const DRAG_PX_PER_CLICK = 4;
const WHEEL_PX_PER_CLICK = 20;
// Keyboard keys that hold a Push button while down
const KEY_HOLDS = { Shift: "Shift", Alt: "Select" };

export class Panel {
  /**
   * midi: the Push2Midi (its palette names the colours; its _emit fakes input).
   * screen: the 960x160 canvas the demo draws, copied into the drawn display.
   */
  constructor(container, midi, screen) {
    this.midi = midi;
    this.screen = screen;
    this.buttons = new Map(); // name -> {shape, led, rgb}
    this.pads = new Map(); // MIDI note -> rect
    this.encoders = new Map(); // name -> circle
    this.customRgb = new Map(); // palette index -> css, from sysex sent
    this.latched = new Map(); // shape -> its release function, for right-click holds
    this.svg = el("svg", { viewBox: `0 0 ${W} ${H}`, class: "push" }, container);
    this.svg.addEventListener("contextmenu", (e) => e.preventDefault());
    this._build();
    this._keyboard();
  }

  _keyboard() {
    const down = new Set();
    addEventListener("keydown", (e) => {
      const name = KEY_HOLDS[e.key];
      if (!name || down.has(name) || e.target.closest?.("input, select, textarea")) return;
      down.add(name);
      this.midi._emit("buttonPressed", { name });
      this.buttons.get(name)?.shape.classList.add("held");
    });
    addEventListener("keyup", (e) => {
      const name = KEY_HOLDS[e.key];
      if (!name || !down.has(name)) return;
      down.delete(name);
      this.midi._emit("buttonReleased", { name });
      this.buttons.get(name)?.shape.classList.remove("held");
    });
    // A key let go while the page wasn't looking still lets go of its button
    addEventListener("blur", () => {
      for (const name of down) {
        this.midi._emit("buttonReleased", { name });
        this.buttons.get(name)?.shape.classList.remove("held");
      }
      down.clear();
    });
  }

  // ── drawing ───────────────────────────────────────────────────────────

  _build() {
    const s = this.svg;
    el("rect", { x: 1, y: 1, width: W - 2, height: H - 2, rx: 10, class: "body" }, s);

    const encs = [["Tempo Encoder", 36], ["Swing Encoder", 99]];
    for (let i = 1; i <= 8; i++) encs.push([`Track${i} Encoder`, COL_X(i - 1) + PAD_W / 2]);
    encs.push(["Master Encoder", 745]);
    for (const [name, cx] of encs) this._encoder(name, cx);
    el("text", { x: 672, y: ENC_Y + 3, class: "wordmark" }, s).textContent = "PUSHPIN";

    // Display, with the demo's canvas copied in every frame
    el("rect", { x: 138, y: 105, width: 497, height: 88, rx: 2, class: "bezel" }, s);
    const fo = el("foreignObject", { x: 142, y: 109, width: 489, height: 80 }, s);
    this.mini = document.createElement("canvas");
    this.mini.width = 960;
    this.mini.height = 160;
    this.mini.style.cssText = "width:100%;height:100%;display:block";
    fo.appendChild(this.mini);

    for (let i = 0; i < 8; i++) {
      this._rowButton(`Upper Row ${i + 1}`, COL_X(i), 61);
      this._rowButton(`Lower Row ${i + 1}`, COL_X(i), 213);
    }
    for (const [name, label, x, y, w, h, icon] of SIDE_BUTTONS) this._button(name, label, x, y, w, h, icon);
    for (const d of DIAMONDS) this._diamond(...d);
    SCENE.forEach((name, r) => this._button(name, name, 651, PAD_Y + r * ROW, 42, PAD_H));

    this._touchstrip();

    for (let i = 0; i < 8; i++) {
      for (let j = 0; j < 8; j++) {
        const n = 92 - i * 8 + j;
        const p = el("rect", { x: COL_X(j), y: PAD_Y + i * ROW, width: PAD_W, height: PAD_H, rx: 3, class: "pad", fill: OFF }, s);
        this._press(p, () => this.midi._emit("padPressed", { n, ij: [i, j], velocity: 100 }),
          () => this.midi._emit("padReleased", { n, ij: [i, j], velocity: 0 }));
        this.pads.set(n, p);
      }
    }
  }

  /** Press on the left button, let go on release; the right button latches it held. */
  _press(shape, down, up, outline = shape) {
    let held = false;
    shape.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      if (e.button === 2) {
        this._toggleLatch(outline, down, up);
        return;
      }
      if (this.latched.has(outline)) return; // (latched: a left click doesn't let go of it)
      held = true;
      down();
    });
    const release = () => {
      if (held) up();
      held = false;
    };
    shape.addEventListener("pointerup", release);
    shape.addEventListener("pointerleave", release);
  }

  _toggleLatch(outline, down, up) {
    if (this.latched.has(outline)) {
      this.latched.get(outline)();
      this.latched.delete(outline);
      outline.classList.remove("held");
    } else {
      down();
      this.latched.set(outline, up);
      outline.classList.add("held");
    }
  }

  _buttonPress(g, name, outline) {
    g.style.cursor = "pointer";
    this._press(g, () => this.midi._emit("buttonPressed", { name }), () => this.midi._emit("buttonReleased", { name }), outline);
  }

  _encoder(name, cx) {
    const g = el("g", { class: "ctl knob-ctl" }, this.svg);
    const ring = el("circle", { cx, cy: ENC_Y, r: 13.5, class: "knob" }, g);
    el("circle", { cx, cy: ENC_Y, r: 10, class: "knob-top" }, g);
    el("title", {}, g).textContent = `${name}: drag up/down or scroll to turn`;
    // Touched while the pointer is on it or dragging it (the Push's knobs sense a finger)
    let hovering = false, dragging = false, touched = false;
    const touch = () => {
      const now = hovering || dragging;
      if (now !== touched) {
        touched = now;
        this.midi._emit(now ? "encoderTouched" : "encoderReleased", { name });
      }
    };
    const turn = (clicks) => {
      // one message a click, as a slow turn of the Push's knob sends them
      for (let i = 0; i < Math.abs(clicks); i++) this.midi._emit("encoderRotated", { name, increment: Math.sign(clicks) });
    };
    g.addEventListener("pointerenter", () => { hovering = true; touch(); });
    g.addEventListener("pointerleave", () => { hovering = false; touch(); });
    let lastY = 0, dragRest = 0;
    g.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      e.preventDefault();
      dragging = true;
      lastY = e.clientY;
      dragRest = 0;
      g.setPointerCapture?.(e.pointerId);
      g.classList.add("dragging");
      touch();
    });
    g.addEventListener("pointermove", (e) => {
      if (!dragging) return;
      dragRest += lastY - e.clientY; // up turns clockwise
      lastY = e.clientY;
      const clicks = Math.trunc(dragRest / DRAG_PX_PER_CLICK);
      dragRest -= clicks * DRAG_PX_PER_CLICK;
      turn(clicks);
    });
    const endDrag = () => {
      if (!dragging) return;
      dragging = false;
      g.classList.remove("dragging");
      touch();
    };
    g.addEventListener("pointerup", endDrag);
    g.addEventListener("pointercancel", endDrag);
    let wheelRest = 0;
    g.addEventListener("wheel", (e) => {
      e.preventDefault();
      // lines (a mouse wheel's notches, in some browsers) are a click each; pixels add up
      const px = e.deltaMode === 1 ? e.deltaY * WHEEL_PX_PER_CLICK : e.deltaMode === 2 ? e.deltaY * 400 : e.deltaY;
      wheelRest -= px;
      const clicks = Math.trunc(wheelRest / WHEEL_PX_PER_CLICK);
      wheelRest -= clicks * WHEEL_PX_PER_CLICK;
      turn(clicks);
    }, { passive: false });
    this.encoders.set(name, ring);
  }

  _rowButton(name, x, y) {
    const g = el("g", { class: "ctl" }, this.svg);
    const shape = el("rect", { x, y, width: PAD_W + 2, height: 24, rx: 2, class: "btn" }, g);
    const led = el("rect", { x: x + 5, y: y + 10.5, width: PAD_W - 8, height: 3, rx: 1.5, fill: OFF }, g);
    el("title", {}, g).textContent = name;
    this._buttonPress(g, name, shape);
    this.buttons.set(name, { shape, led });
  }

  _button(name, label, x, y, w, h, icon) {
    const g = el("g", { class: "ctl" }, this.svg);
    const shape = el("rect", { x, y, width: w, height: h, rx: 2, class: "btn" }, g);
    let led;
    if (icon === "record") led = el("circle", { cx: x + w / 2, cy: y + h / 2, r: 8, class: "icon", stroke: OFF }, g);
    else if (icon === "play") {
      const cx = x + w / 2, cy = y + h / 2;
      led = el("path", { d: `M${cx - 6} ${cy - 9} L${cx + 8} ${cy} L${cx - 6} ${cy + 9} Z`, class: "icon", stroke: OFF }, g);
    } else {
      led = el("text", { x: x + 4, y: y + 10, class: "btn-label", fill: OFF }, g);
      const words = label.length * 4.3 > w - 6 ? label.split(" ") : [label];
      words.forEach((word, i) => {
        el("tspan", { x: x + 4, dy: i ? 8.5 : 0 }, led).textContent = word;
      });
    }
    el("title", {}, g).textContent = name;
    this._buttonPress(g, name, shape);
    this.buttons.set(name, { shape, led, icon });
  }

  _diamond(x, y, size, names, words) {
    const cx = x + size / 2, cy = y + size / 2;
    const corners = [[x, y], [x + size, y], [x + size, y + size], [x, y + size]];
    const dirs = [[0, -1], [1, 0], [0, 1], [-1, 0]];
    el("rect", { x, y, width: size, height: size, rx: 2, class: "btn" }, this.svg);
    names.forEach((name, i) => {
      const g = el("g", { class: "ctl" }, this.svg);
      const a = corners[i], b = corners[(i + 1) % 4];
      const shape = el("path", { d: `M${a[0]} ${a[1]} L${b[0]} ${b[1]} L${cx} ${cy} Z`, class: "btn tri" }, g);
      const [dx, dy] = dirs[i];
      const px = cx + dx * 12, py = cy + dy * 12;
      const side = [-dy * 6, dx * 6];
      const led = el("path", {
        d: `M${px - dx * 2 + side[0]} ${py - dy * 2 + side[1]} L${px + dx * 4} ${py + dy * 4} L${px - dx * 2 - side[0]} ${py - dy * 2 - side[1]}`,
        class: "icon", stroke: OFF,
      }, g);
      if (words[i]) {
        el("text", { x: cx + dx * 29, y: cy + dy * 28 + 2.5, class: "btn-label mid", fill: "#666" }, g).textContent = words[i];
      }
      el("title", {}, g).textContent = name;
      this._buttonPress(g, name, shape);
      this.buttons.set(name, { shape, led, icon: "chevron" });
    });
    el("path", { d: `M${x} ${y} L${x + size} ${y + size} M${x + size} ${y} L${x} ${y + size}`, class: "diamond-x" }, this.svg);
  }

  _touchstrip() {
    const top = PAD_Y, height = 7 * ROW + PAD_H;
    const strip = el("rect", { x: 77, y: top, width: 47, height, rx: 2, class: "strip" }, this.svg);
    el("title", {}, strip).textContent = "Touchstrip: drag";
    let dragging = false;
    const send = (e) => {
      const r = strip.getBoundingClientRect();
      const f = 1 - Math.min(1, Math.max(0, (e.clientY - r.top) / r.height));
      this.midi._emit("touchstrip", { value: Math.round(f * 16383) - 8192 });
    };
    strip.addEventListener("pointerdown", (e) => {
      dragging = true;
      strip.setPointerCapture(e.pointerId);
      send(e);
    });
    strip.addEventListener("pointermove", (e) => dragging && send(e));
    strip.addEventListener("pointerup", () => (dragging = false));
  }

  // ── LEDs, from the bytes sent to the Push ─────────────────────────────

  showOutgoing(bytes) {
    const [status, d1, d2] = bytes;
    if (status === 0xf0) {
      // palette entry: F0 00 21 1D 01 01 03 idx rl rh gl gh bl bh wl wh F7
      if (bytes[6] === 0x03) {
        const v = (k) => bytes[k] + (bytes[k + 1] << 7);
        this.customRgb.set(bytes[7], `rgb(${v(8)}, ${v(10)}, ${v(12)})`);
      }
      return;
    }
    const type = status & 0xf0;
    const blinking = (status & 0x0f) !== 0;
    if (type === 0x90 && this.pads.has(d1)) {
      this._light(this.pads.get(d1), "fill", this._rgb(d2), blinking);
    } else if (type === 0xb0) {
      const name = this.midi.buttonsByCc.get(d1)?.name;
      const b = name && this.buttons.get(name);
      if (!b) return;
      const rgb = this.midi.buttonsByName.get(name).rgb;
      const css = rgb ? this._rgb(d2) : this._bw(d2);
      this._light(b.led, b.icon ? "stroke" : "fill", css, blinking);
    }
  }

  _light(shape, attr, css, blinking) {
    shape.setAttribute(attr, css);
    shape.classList.toggle("blink", blinking);
  }

  _rgb(idx) {
    if (this.customRgb.has(idx)) return this.customRgb.get(idx);
    const name = this.midi.palette[idx]?.[0];
    return idx === 0 ? OFF : NAMED_CSS[name] || `hsl(${(idx * 37) % 360} 70% 55%)`;
  }

  _bw(idx) {
    if (idx === 0) return OFF;
    const v = Math.round(60 + (idx / 127) * 195);
    return `rgb(${v}, ${v}, ${v})`;
  }

  /** Copy the demo's screen into the drawn display; call once a frame. */
  drawScreen() {
    this.mini.getContext("2d").drawImage(this.screen, 0, 0);
  }
}
