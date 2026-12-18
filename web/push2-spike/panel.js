// The whole Push 2 drawn on the page: the website manual's own drawing
// (docs/assets/push-drawing.js, styled by docs/assets/push.css), played with the
// mouse and lit by what was actually sent to the Push. The page loads
// push-drawing.js with a <script> before this module.
//
// The LEDs show the MIDI sent to the Push (showOutgoing() decodes it), in the
// manual's colours, so the page and the hardware can be compared side by side.
//
// With no Push plugged in, the drawing is played with the mouse:
//   buttons, pads     click (held while the mouse button is down)
//   encoders          drag up/down, or scroll; touched while dragged or scrolled (a click
//                     without moving is a quick touch, as tapping the knob)
//   display           drag up/down on a value to turn the encoder above it
//   touchstrip        drag
//   holding two things at once (Shift + pad, a step + an encoder, ...):
//                     right-click a button or pad to latch it held, right-click again
//                     to let go; the keyboard's Shift and Alt hold Shift and Select

const PD = window.PushDrawing;
if (!PD) throw new Error("load docs/assets/push-drawing.js before panel.js");

const NS = "http://www.w3.org/2000/svg";

// What the default palette's named entries look like; Pushpin redefines the
// palette with its own colours, and those use the RGB it sent
const NAMED_CSS = {
  orange: "#f80", yellow: "#ee0", turquoise: "#2dd", purple: "#93f", pink: "#f6c",
  white: "#fff", light_gray: "#aaa", dark_gray: "#555", blue: "#36f", green: "#3c3", red: "#f22",
};
// push2_python's default palette: a white LED's brightness for each index it names
const DEFAULT_WHITE = { 16: 64, 48: 160, 127: 255 };

// Encoder feel. A drag maps finger travel onto the control's whole range: FULL_SWEEP_PX
// from min to max with the finger on the knob, and finer the further the finger moves
// sideways from it (as Loopy Pro's knobs): another FULL_SWEEP_PX for every FINE_PX
// away, up to MAX_FINE times. Where the page doesn't know the range (Tempo, a held
// step's lock), a click is UNKNOWN_PX_PER_CLICK near the knob.
const FULL_SWEEP_PX = 180;
const FINE_PX = 90;
const MAX_FINE = 8;
const UNKNOWN_PX_PER_CLICK = 4;
const MIN_PX_PER_CLICK = 0.75;
const WHEEL_PX_PER_CLICK = 20;
// A wheel-turned knob counts as touched until this long after its last notch
const WHEEL_TOUCH_MS = 400;
// Keyboard keys that hold a Push button while down
const KEY_HOLDS = { Shift: "shift", Alt: "select" };

const ID_BY_NAME = new Map(Object.entries(PD.PUSH2_NAMES).map(([id, name]) => [name, id]));

/** A white LED at this brightness (0-255), as the manual draws one: off, dim or on. */
function whiteLed(w) {
  if (!w) return null;
  return w < 128 ? PD.DIM : PD.WHITE;
}

export class Panel {
  /**
   * midi: the Push2Midi (its palette names the colours; its _emit fakes input).
   * screen: the 960x160 canvas the demo draws, copied into the drawn display.
   */
  constructor(container, midi, screen) {
    this.midi = midi;
    this.screen = screen;
    this.customRgb = new Map(); // palette index -> [r, g, b], from sysex sent
    this.customWhite = new Map(); // palette index -> white LED brightness, from sysex sent
    this.latched = new Map(); // id or "r,c" -> its release function, for right-click holds
    this._releaseAll = []; // each encoder's "let go now"
    const releaseAll = () => this._releaseAll.forEach((f) => f());
    addEventListener("blur", releaseAll);
    document.addEventListener("visibilitychange", () => document.hidden && releaseAll());
    this.push = PD.build({
      onControl: (g, id, shape) => this._wire(g, id, shape),
      onPad: (rect, r, c) => this._wirePad(rect, r, c),
    });
    this.svg = this.push.svg;
    container.appendChild(this.svg);
    this.svg.addEventListener("contextmenu", (e) => e.preventDefault());

    // The demo's canvas, copied into the drawn display every frame. It lies over the
    // drawing's screen as plain HTML: WebKit (Safari, every iOS browser) doesn't scale
    // a canvas inside the SVG (foreignObject) with the drawing, and draws it full size
    const scr = this.push.screenSvg;
    const pct = (attr, of) => `${(Number(scr.getAttribute(attr)) / of) * 100}%`;
    this.mini = document.createElement("canvas");
    this.mini.width = 960;
    this.mini.height = 160;
    this.mini.style.cssText = `position:absolute;pointer-events:none;left:${pct("x", PD.W)};top:${pct("y", PD.H)};` +
      `width:${pct("width", PD.W)};height:${pct("height", PD.H)}`;
    container.style.position = "relative";
    container.appendChild(this.mini);
    this._screenDrags(container);

    this._keyboard();
  }

  // ── input ─────────────────────────────────────────────────────────────

  _wire(g, id, shape) {
    const name = PD.PUSH2_NAMES[id];
    const title = document.createElementNS(NS, "title");
    g.appendChild(title);
    if (id === "touchstrip") {
      title.textContent = "Touchstrip: drag";
      this._touchstrip(shape);
    } else if (id.startsWith("enc_")) {
      title.textContent = `${name}: drag up/down or scroll to turn`;
      this._encoder(g, name);
    } else {
      title.textContent = name;
      this._press(g, id, () => this.midi._emit("buttonPressed", { name }), () => this.midi._emit("buttonReleased", { name }));
    }
  }

  _wirePad(rect, r, c) {
    const n = 36 + (7 - r) * 8 + c;
    const ij = [r, c];
    this._press(rect, ij, () => this.midi._emit("padPressed", { n, ij, velocity: 100 }),
      () => this.midi._emit("padReleased", { n, ij, velocity: 0 }), { slide: true });
  }

  /**
   * Press on the left button, let go on release; the right button latches it held.
   * slide (pads): a finger or held mouse button sliding onto it presses it and
   * sliding off lets go, as a finger across the Push's pads plays each one.
   */
  _press(target, id, down, up, { slide = false } = {}) {
    const key = String(id);
    let held = false;
    target.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      if (e.button === 2) {
        this._toggleLatch(id, key, down, up);
        return;
      }
      // A touch belongs to where it went down until it lifts: let it go, so the
      // pads it slides onto hear it (a mouse isn't held to one element anyway)
      if (slide) {
        try {
          target.releasePointerCapture(e.pointerId);
        } catch {
          // (not a live pointer: a test's synthetic one)
        }
      }
      if (this.latched.has(key)) return; // (latched: a left click doesn't let go of it)
      // (a touch enters before it goes down, with its finger already on: the enter
      // pressed it already)
      if (held) return;
      held = true;
      down();
    });
    if (slide) {
      target.addEventListener("pointerenter", (e) => {
        if (!(e.buttons & 1) || held || this.latched.has(key)) return;
        held = true;
        down();
      });
    }
    const release = () => {
      if (held) up();
      held = false;
    };
    target.addEventListener("pointerup", release);
    target.addEventListener("pointerleave", release);
    target.addEventListener("pointercancel", release); // (a touch the browser took over)
  }

  _toggleLatch(id, key, down, up) {
    if (this.latched.has(key)) {
      this.latched.get(key)();
      this.latched.delete(key);
      this.push.setHeld(id, false);
    } else {
      down();
      this.latched.set(key, up);
      this.push.setHeld(id, true);
    }
  }

  _keyboard() {
    const down = new Set();
    const release = (id) => {
      this.midi._emit("buttonReleased", { name: PD.PUSH2_NAMES[id] });
      this.push.setHeld(id, false);
    };
    addEventListener("keydown", (e) => {
      const id = KEY_HOLDS[e.key];
      if (!id || down.has(id) || e.target.closest?.("input, select, textarea")) return;
      down.add(id);
      this.midi._emit("buttonPressed", { name: PD.PUSH2_NAMES[id] });
      this.push.setHeld(id, true);
    });
    addEventListener("keyup", (e) => {
      const id = KEY_HOLDS[e.key];
      if (!id || !down.has(id)) return;
      down.delete(id);
      release(id);
    });
    // A key let go while the page wasn't looking still lets go of its button
    addEventListener("blur", () => {
      for (const id of down) release(id);
      down.clear();
    });
  }

  /** The display's eight columns, each dragged like the encoder above it: on a touch
   *  screen the value itself is what a finger goes for. */
  _screenDrags(container) {
    const scr = this.push.screenSvg;
    const at = (attr) => Number(scr.getAttribute(attr));
    const width = at("width") / 8;
    for (let i = 0; i < 8; i++) {
      const name = PD.PUSH2_NAMES[`enc_${i + 1}`];
      const column = document.createElement("div");
      column.className = "screen-drag";
      column.title = `${name}: drag up/down to turn`;
      column.style.cssText = `position:absolute;touch-action:none;cursor:ns-resize;` +
        `left:${((at("x") + i * width) / PD.W) * 100}%;top:${(at("y") / PD.H) * 100}%;` +
        `width:${(width / PD.W) * 100}%;height:${(at("height") / PD.H) * 100}%`;
      column.addEventListener("contextmenu", (e) => e.preventDefault());
      container.appendChild(column);
      // (no wheel: scrolling the page past the display mustn't turn what's under the pointer)
      this._encoder(column, name, { wheel: false });
    }
  }

  _encoder(g, name, { wheel = true } = {}) {
    // Touched while a finger would be on it: while it's dragged, and while the wheel
    // turns it (until WHEEL_TOUCH_MS after the last notch, or the pointer leaving).
    // Hovering doesn't touch it: on the Push a quick touch and release means
    // something (with a step held, it clears that encoder's lock), and a pointer
    // passing over knobs isn't that.
    let dragging = false, wheeling = false, touched = false, wheelTimer = 0;
    const touch = () => {
      const now = dragging || wheeling;
      if (now !== touched) {
        touched = now;
        this.midi._emit(now ? "encoderTouched" : "encoderReleased", { name });
      }
    };
    const turn = (clicks) => {
      // one message a click, as a slow turn of the Push's knob sends them
      for (let i = 0; i < Math.abs(clicks); i++) this.midi._emit("encoderRotated", { name, increment: Math.sign(clicks) });
    };
    let lastY = 0, dragRest = 0, centreX = 0, radius = 0;
    // How finely a drag turns: 1 with the finger over the knob, more the further away
    const fineness = (x) => Math.min(MAX_FINE, 1 + Math.max(0, Math.abs(x - centreX) - radius) / FINE_PX);
    const pxPerClick = (info, x) =>
      Math.max(MIN_PX_PER_CLICK, info ? FULL_SWEEP_PX / info.clicks : UNKNOWN_PX_PER_CLICK) * fineness(x);
    g.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      e.preventDefault();
      dragging = true;
      lastY = e.clientY;
      dragRest = 0;
      const r = g.getBoundingClientRect();
      centreX = r.left + r.width / 2;
      radius = r.width / 2;
      try {
        g.setPointerCapture(e.pointerId);
      } catch {
        // (not a live pointer: a test's synthetic one)
      }
      g.classList.add("dragging");
      this.onKnobDrag?.(true);
      touch();
      this._guide(name, e, fineness(e.clientX), pxPerClick);
    });
    g.addEventListener("pointermove", (e) => {
      if (!dragging) return;
      const info = this.knobInfo?.(name);
      const step = pxPerClick(info, e.clientX);
      dragRest += lastY - e.clientY; // up turns clockwise
      lastY = e.clientY;
      const clicks = Math.trunc(dragRest / step);
      dragRest -= clicks * step;
      turn(clicks);
      this._guide(name, e, fineness(e.clientX), pxPerClick);
    });
    const endDrag = () => {
      if (!dragging) return;
      dragging = false;
      g.classList.remove("dragging");
      this.onKnobDrag?.(false);
      this._guide(null);
      touch();
    };
    // However the drag ends: let go, cancelled, capture lost
    g.addEventListener("pointerup", endDrag);
    g.addEventListener("pointercancel", endDrag);
    g.addEventListener("lostpointercapture", endDrag);
    const endWheel = () => {
      clearTimeout(wheelTimer);
      if (!wheeling) return;
      wheeling = false;
      touch();
    };
    let wheelRest = 0;
    if (wheel) g.addEventListener("wheel", (e) => {
      e.preventDefault();
      wheeling = true;
      touch();
      clearTimeout(wheelTimer);
      wheelTimer = setTimeout(endWheel, WHEEL_TOUCH_MS);
      // lines (a mouse wheel's notches, in some browsers) are a click each; pixels add up
      const px = e.deltaMode === 1 ? e.deltaY * WHEEL_PX_PER_CLICK : e.deltaMode === 2 ? e.deltaY * 400 : e.deltaY;
      wheelRest -= px;
      const clicks = Math.trunc(wheelRest / WHEEL_PX_PER_CLICK);
      wheelRest -= clicks * WHEEL_PX_PER_CLICK;
      turn(clicks);
    }, { passive: false });
    g.addEventListener("pointerleave", endWheel);
    // The page losing the pointer (another window, a hidden tab) lets go of it too
    this._releaseAll.push(() => { endWheel(); endDrag(); });
  }

  /**
   * The range guide beside a dragged knob's finger: a bar from min (bottom) to max
   * (top), with a mark at the control's current value. It stays inside the part of
   * the drawn Push that's on screen (the window turned sideways, or zoomed in): where
   * the range's true length fits, the mark is level with the finger and moving the
   * finger to the bar's top turns the control all the way up; where it doesn't, the
   * bar is the range drawn smaller. Hidden for knobs whose range the page doesn't
   * know (knobInfo returns nothing).
   */
  _guide(name, e, fine, pxPerClick) {
    const info = name && this.knobInfo?.(name);
    if (!info) {
      if (this.guideEl) this.guideEl.hidden = true;
      return;
    }
    if (!this.guideEl) {
      this.guideEl = document.createElement("div");
      this.guideEl.className = "knob-guide";
      this.guideEl.innerHTML = '<div class="kg-bar"><div class="kg-fill"></div></div><div class="kg-mark"></div>' +
        '<span class="kg-max">max</span><span class="kg-min">min</span><span class="kg-label"></span>';
      document.body.appendChild(this.guideEl);
    }
    const el = this.guideEl;
    const b = this._visiblePush();
    const PAD = 20, BAR = 14, GAP = 44; // (room for "max"/"min" past the ends; the bar's width; off the finger)
    // (in page coordinates, as the guide is placed: zoomed in, iOS Safari doesn't
    // agree with itself on where a fixed element goes)
    const x = e.clientX + scrollX, y = e.clientY + scrollY;
    const length = info.clicks * pxPerClick(info, e.clientX);
    const height = Math.max(40, Math.min(length, b.bottom - b.top - 2 * PAD));
    const toValue = (1 - info.fraction) * height; // the mark, down from the bar's top
    const clamp = (v, lo, hi) => Math.min(Math.max(v, lo), Math.max(lo, hi));
    const top = clamp(y - toValue, b.top + PAD, b.bottom - PAD - height);
    // Beside the finger, on the side with more of the Push (a finger covers what's under it)
    const right = x < (b.left + b.right) / 2;
    const left = clamp(right ? x + GAP : x - GAP - BAR, b.left + 4, b.right - BAR - 4);
    el.hidden = false;
    el.style.left = `${left}px`;
    el.style.top = `${top}px`;
    el.style.height = `${height}px`;
    el.querySelector(".kg-fill").style.height = `${info.fraction * 100}%`;
    el.querySelector(".kg-label").textContent = fine > 1.05 ? `${info.label} · fine ×${fine.toFixed(1)}` : info.label;
    el.style.setProperty("--kg-finger", `${toValue}px`);
    el.classList.toggle("kg-left", !right);
  }

  /** The drawn Push's on-screen part, in page pixels: its box, cut to the visual
   *  viewport (which, zoomed in, is a window onto the page). */
  _visiblePush() {
    const r = this.svg.getBoundingClientRect();
    const px = r.left + scrollX, py = r.top + scrollY;
    const vv = window.visualViewport;
    const vx = vv ? vv.pageLeft : scrollX, vy = vv ? vv.pageTop : scrollY;
    const vw = vv ? vv.width : innerWidth, vh = vv ? vv.height : innerHeight;
    return {
      left: Math.max(px, vx), right: Math.min(px + r.width, vx + vw),
      top: Math.max(py, vy), bottom: Math.min(py + r.height, vy + vh),
    };
  }

  _touchstrip(strip) {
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
        this.customRgb.set(bytes[7], [v(8), v(10), v(12)]);
        this.customWhite.set(bytes[7], v(14));
      }
      return;
    }
    const type = status & 0xf0;
    const anim = PD.animation(status & 0x0f);
    if (type === 0x90 && d1 >= 36 && d1 <= 99) {
      const r = 7 - Math.floor((d1 - 36) / 8), c = (d1 - 36) % 8;
      const css = this._padColor(d2);
      // An animation's start colour is the static note sent just before it:
      // a blink alternates between the two
      this.padStatic = this.padStatic || new Map();
      if (!anim) this.padStatic.set(d1, css);
      const alt = anim && anim.kind === "blink" ? this.padStatic.get(d1) : undefined;
      this.push.setPad(r, c, css, { anim, alt: alt && alt !== css ? alt : undefined });
    } else if (type === 0xb0) {
      const name = this.midi.buttonsByCc.get(d1)?.name;
      const id = name && ID_BY_NAME.get(name);
      if (!id) return;
      const css = this.midi.buttonsByName.get(name).rgb ? this._rgbButtonColor(d2) : whiteLed(this._white(d2));
      this.push.setButton(id, css, { anim });
    }
  }

  _rgb(idx) {
    // A palette entry the app defined first: Pushpin's index 0 is orange, its black is 10
    if (this.customRgb.has(idx)) return this.customRgb.get(idx);
    if (idx === 0) return null;
    const css = NAMED_CSS[this.midi.palette[idx]?.[0]];
    return css || `hsl(${(idx * 37) % 360} 70% 55%)`;
  }

  _padColor(idx) {
    const c = this._rgb(idx);
    if (!c || typeof c === "string") return c;
    return c.every((v) => v === 0) ? null : `rgb(${c.join(", ")})`;
  }

  /** An RGB button: a grey (Pushpin's white, gray_dark for "available") lights as the manual's white LEDs do. */
  _rgbButtonColor(idx) {
    const c = this._rgb(idx);
    if (!c || typeof c === "string") return c;
    if (c[0] === c[1] && c[1] === c[2]) return whiteLed(c[0]);   // (black: off)
    return `rgb(${c.join(", ")})`;
  }

  _white(idx) {
    if (this.customWhite.has(idx)) return this.customWhite.get(idx);
    if (idx === 0) return 0;
    return DEFAULT_WHITE[idx] ?? Math.round((idx / 127) * 255);
  }

  /** Copy the demo's screen into the drawn display; call once a frame. */
  drawScreen() {
    this.mini.getContext("2d").drawImage(this.screen, 0, 0);
  }
}
