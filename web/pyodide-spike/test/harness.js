// Drives the page the way a mouse and a real Push would, and records what reaches
// the synth. Used by test/features.js; in the page's console:
//
//   const { harness } = await import("./test/harness.js");
//   const H = harness();  await H.press("play");  H.S()
//
// press/down/up/turn/hit go through the drawn Push (pointer events); raw() feeds
// bytes to the Push connection as if the real Push had sent them.

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const ctl = (id) => {
  const g = document.querySelector(`#panel g.ctl[data-id="${id}"]`);
  if (!g) throw new Error(`no control ${id}`);
  return g;
};
const fire = (el, type, init = {}) =>
  el.dispatchEvent(new (type === "wheel" ? WheelEvent : PointerEvent)(type, { bubbles: true, cancelable: true, ...init }));

const PY_HELPERS = `
import json
import pushpin_web as w
p = w.pysha
def _S():
    inst = p.osc_mode.get_current_instrument()
    return dict(modes=[type(m).__name__ for m in p.active_modes], track=inst.name,
                engine=inst.active_engine_name, dev=list(p.osc_mode.current_device_index_and_page),
                ipage=p.osc_mode.instrument_page, playing=bool(p.global_timeline.running),
                tempo=round(p.global_timeline.tempo, 1), errors=w.stats['errors'])
def _D():
    d = p.osc_mode.get_current_instrument_device()
    vis = d.get_visible_controls() if hasattr(d, 'get_visible_controls') else []
    return dict(label=d.label, page=getattr(d, 'page', None),
                controls=[(getattr(c, 'label', None), round(float(getattr(c, 'value', 0) or 0), 3)) for c in vis][:8])
`;

export function harness() {
  const py = window.pushpin.pyodide;
  py.runPython(PY_HELPERS);
  const H = {
    sleep,
    log: [],
    py: (code) => py.runPython(code),
    json: (expr) => JSON.parse(py.runPython(`json.dumps(${expr}, default=str)`)),
    S: () => H.json("_S()"),
    D: () => H.json("_D()"),
    async press(id, ms = 60) { const g = ctl(id); fire(g, "pointerdown"); fire(g, "pointerup"); await sleep(ms); },
    async down(id, ms = 30) { fire(ctl(id), "pointerdown"); await sleep(ms); },
    async up(id, ms = 30) { fire(ctl(id), "pointerup"); await sleep(ms); },
    /** Drag the knob from its centre, a pixel at a time, until `clicks` clicks went out
     *  (how far a click is depends on the control's range: panel.js). `g` is what to
     *  drag: the knob, or H.value(i), its value on the display. */
    value: (i) => document.querySelectorAll("#panel .screen-drag")[i - 1],
    async turn(id, clicks, ms = 60, g = ctl(id)) {
      const r = g.getBoundingClientRect();
      const x = r.left + r.width / 2, y0 = r.top + r.height / 2;
      const midi = window.pushpinMidi, emit = midi._emit;
      let sent = 0;
      midi._emit = (type, d) => { if (type === "encoderRotated") sent++; return emit.call(midi, type, d); };
      try {
        fire(g, "pointerdown", { button: 0, clientX: x, clientY: y0, pointerId: 9 });
        let y = y0;
        for (let px = 0; sent < Math.abs(clicks) && px < 4000; px++) {
          y -= Math.sign(clicks);
          fire(g, "pointermove", { clientX: x, clientY: y, pointerId: 9 });
        }
        fire(g, "pointerup", { button: 0, clientX: x, clientY: y, pointerId: 9 });
      } finally {
        midi._emit = emit;
      }
      await sleep(ms);
    },
    pad: (r, c) => document.querySelectorAll("#panel .pad")[r * 8 + c],
    async padDown(r, c, ms = 30) { fire(H.pad(r, c), "pointerdown"); await sleep(ms); },
    async padUp(r, c, ms = 30) { fire(H.pad(r, c), "pointerup"); await sleep(ms); },
    async hit(r, c, holdMs = 40) { await H.padDown(r, c, holdMs); await H.padUp(r, c, 40); },
    /** Bytes as the real Push would send them (Push2Midi's input path). */
    async raw(bytes, ms = 20) { window.pushpinMidi._handle(Uint8Array.from(bytes)); await sleep(ms); },
    /** What reached the synth since the last take(). */
    take() { const l = H.log; H.log = []; return l; },
    notesOn: (l) => l.filter((e) => e.k === "midi" && (e.b[0] & 0xf0) === 0x90 && e.b[2] > 0),
    notesOff: (l) => l.filter((e) => e.k === "midi" && ((e.b[0] & 0xf0) === 0x80 || ((e.b[0] & 0xf0) === 0x90 && e.b[2] === 0))),
  };
  const synth = window.pushpinSynth();
  if (!synth.__recorded) {
    const midi = synth.midi.bind(synth), gain = synth.gain.bind(synth);
    synth.midi = (t, b) => { window.__pushpinHarnessLog?.push({ k: "midi", t, b: Array.from(b) }); return midi(t, b); };
    synth.gain = (t, g) => { window.__pushpinHarnessLog?.push({ k: "gain", t, g }); return gain(t, g); };
    synth.__recorded = true;
  }
  // one recording at a time: the newest harness
  window.__pushpinHarnessLog = { push: (e) => H.log.push(e) };
  return H;
}
