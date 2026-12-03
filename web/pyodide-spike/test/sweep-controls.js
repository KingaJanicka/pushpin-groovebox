// Every control on the drawn Push, driven the way a mouse drives them, with the app's
// errors collected. Run it in the page's console:
//
//   const { sweep } = await import("./test/sweep-controls.js");
//   await sweep();                       // each button, then the encoders and pads in the mode it leads to
//   await sweep({ random: 3000 });       // plus 3000 random presses, turns and hits (seeded, repeatable)
//
// Resolves to { actions, errors: [{ where, count, first, traceback }] }, errors grouped by
// the line they were raised on.

const wait = (ms) => new Promise((r) => setTimeout(r, ms));

function controls() {
  // The drawn Push is docs/assets/push-drawing.js's: each control's <g> carries its id
  const svg = document.querySelector("#panel svg");
  const byTitle = new Map();
  for (const g of svg.querySelectorAll("g.ctl[data-id]")) {
    if (g.dataset.id !== "touchstrip") byTitle.set(g.dataset.id, g);
  }
  const encoders = [...byTitle.keys()].filter((n) => n.startsWith("enc_"));
  const buttons = [...byTitle.keys()].filter((n) => !n.startsWith("enc_"));
  const pads = [...svg.querySelectorAll(".pad")];
  const strip = svg.querySelector(".strip");
  return { byTitle, encoders, buttons, pads, strip };
}

const fire = (el, type, init = {}) =>
  el.dispatchEvent(new (type === "wheel" ? WheelEvent : PointerEvent)(type, { bubbles: true, cancelable: true, ...init }));

export async function sweep({ random = 0, seed = 1, settle = 15 } = {}) {
  const py = window.pushpin;
  window.pushpinNoReload = true; // Settings' restart would reload the page mid-sweep
  const c = controls();
  const groups = new Map();
  let seen = py.state().errors;
  let actions = 0;
  let current = "start";

  const check = () => {
    const st = py.state();
    // recent_errors keeps the last 20; the error count says how many of them are new
    const n = st.errors - seen;
    seen = st.errors;
    const fresh = n > 0 ? st.recent_errors.slice(-Math.min(n, 20)) : [];
    for (const tb of fresh) {
      const lines = tb.trim().split("\n");
      const frames = lines.filter((l) => l.trim().startsWith("File "));
      const key = `${frames.at(-1)?.trim() ?? "?"} | ${lines.at(-1)}`;
      const g = groups.get(key) || { where: key, count: 0, first: current, traceback: tb };
      g.count++;
      groups.set(key, g);
    }
  };
  const act = async (label, fn) => {
    current = label;
    fn();
    actions++;
    await wait(settle);
    check();
  };
  const press = (name) => act(`press ${name}`, () => {
    const g = c.byTitle.get(name);
    fire(g, "pointerdown");
    fire(g, "pointerup");
  });
  // Turns alternate between the two ways a mouse turns a knob: dragging, and the wheel (20 px a click)
  let byWheel = false;
  const turn = (name, n) => act(`turn ${name} ${n > 0 ? "+" : ""}${n}`, () => {
    const g = c.byTitle.get(name);
    fire(g, "pointerenter");
    if ((byWheel = !byWheel)) {
      for (let i = 0; i < Math.abs(n); i++) fire(g, "wheel", { deltaY: n > 0 ? -20 : 20 });
    } else {
      fire(g, "pointerdown", { button: 0, clientY: 300, pointerId: 7 });
      fire(g, "pointermove", { clientY: 300 - 4 * n, pointerId: 7 });
      fire(g, "pointerup", { button: 0, clientY: 300 - 4 * n, pointerId: 7 });
    }
    fire(g, "pointerleave");
  });
  // A right-click latches a button or pad held (and another lets go)
  const latch = (el, label) => act(`latch ${label}`, () => fire(el, "pointerdown", { button: 2 }));
  const hit = (i) => act(`pad ${i}`, () => {
    fire(c.pads[i], "pointerdown");
    fire(c.pads[i], "pointerup");
  });
  const strip = (f) => act(`touchstrip ${f}`, () => {
    const r = c.strip.getBoundingClientRect();
    const y = r.top + r.height * (1 - f);
    fire(c.strip, "pointerdown", { clientX: r.left + 5, clientY: y, pointerId: 1 });
    fire(c.strip, "pointerup", { clientX: r.left + 5, clientY: y, pointerId: 1 });
  });

  // Each button, then everything in whatever mode it opened, then the button again (most toggle back)
  for (const b of c.buttons) {
    await press(b);
    for (const e of c.encoders) {
      await turn(e, 3);
      await turn(e, -3);
    }
    for (const i of [0, 9, 27, 36, 63]) await hit(i);
    await strip(0.8);
    await press(b);
  }

  // A seeded random walk: combinations the fixed pass doesn't reach
  let s = seed >>> 0;
  const rnd = (n) => ((s = (s * 1664525 + 1013904223) >>> 0) % n);
  const holdable = [...c.buttons.map((b) => [c.byTitle.get(b), b]), ...c.pads.map((p, i) => [p, `pad ${i}`])];
  for (let k = 0; k < random; k++) {
    const r = rnd(12);
    if (r >= 10) {
      // something held while a few other things happen: Shift/Select + pad, a step + an encoder, ...
      const [el, label] = r === 10 ? [c.byTitle.get(["shift", "select"][rnd(2)]), "Shift/Select"] : holdable[rnd(holdable.length)];
      await latch(el, label);
      for (let j = 0; j < 3; j++) {
        if (rnd(2)) await hit(rnd(64));
        else await turn(c.encoders[rnd(c.encoders.length)], rnd(9) - 4 || 1);
      }
      await latch(el, label);
    } else if (r < 4) await press(c.buttons[rnd(c.buttons.length)]);
    else if (r < 7) await turn(c.encoders[rnd(c.encoders.length)], rnd(9) - 4 || 1);
    else if (r < 9) await hit(rnd(64));
    else await strip(rnd(100) / 100);
  }

  window.pushpinNoReload = false;
  return { actions, errors: [...groups.values()].sort((a, b) => b.count - a.count) };
}
