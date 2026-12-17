// A Push 2 drawn in SVG, and how its LEDs look: shared by the website's
// interactive manual (manual.js) and the browser demos (web/push2-spike,
// web/pyodide-spike), so both show the same Push. Styled by push.css.
//
//   const push = PushDrawing.build({
//     onControl(g, id, shape) { ... },   // each button, encoder and the touchstrip
//     onPad(rect, r, c) { ... },         // each pad, row 0 at the top
//   });
//   parent.appendChild(push.svg);
//   push.setButton("play", "#3c3");      // an LED: a CSS colour, null for off
//   push.setPad(0, 0, "#f80");
//
// Ids are the manual's (play, upper_row_1, enc_tempo, 1_32t, ...);
// PushDrawing.PUSH2_NAMES has push2_python's name for each.
// A classic script (window.PushDrawing), so the site can load it with a plain
// <script> as it does manual.js, and the demos' modules can use it too.
(function () {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";

  // ---- Layout (viewBox units, roughly millimetres x 2.1) -----------------
  // Proportions follow the Push 2 itself: encoders along the top, the upper
  // button row ABOVE the display and the lower row below it, a wide touch
  // strip, pads a little wider than tall, and the diamond arrow keys.
  const W = 800, H = 643;
  const COL_X = (i) => 146 + i * 61;           // the 8 columns over the display and pads
  const PAD_W = 54, PAD_H = 40, PAD_Y = 255, ROW = 46;
  const ENC_Y = 32;

  // [id, label, x, y, w, h, icon, push2_python name]
  const SIDE_BUTTONS = [
    ["tap_tempo", "Tap Tempo", 12, 61, 55, 24, null, "Tap Tempo"], ["metronome", "Metronome", 68, 61, 56, 24, null, "Metronome"],
    ["delete", "Delete", 12, 107, 43, 40, null, "Delete"], ["undo", "Undo", 12, 148, 43, 42, null, "Undo"],
    ["mute", "Mute", 12, 213, 36, 24, null, "Mute"], ["solo", "Solo", 49, 213, 36, 24, null, "Solo"], ["stop", "Stop Clip", 86, 213, 38, 24, null, "Stop"],
    ["convert", "Convert", 12, 255, 43, 37, null, "Convert"], ["double_loop", "Double Loop", 12, 293, 43, 37, null, "Double Loop"], ["quantize", "Quantize", 12, 331, 43, 38, null, "Quantize"],
    ["duplicate", "Duplicate", 12, 375, 43, 38, null, "Duplicate"], ["new", "New", 12, 414, 43, 38, null, "New"],
    ["fixed_length", "Fixed Length", 12, 463, 43, 36, null, "Fixed Length"], ["automate", "Automate", 12, 500, 43, 36, null, "Automate"],
    ["record", "", 12, 538, 43, 38, "record", "Record"], ["play", "", 12, 579, 43, 41, "play", "Play"],

    ["setup", "Setup", 705, 61, 40, 24, null, "Setup"], ["user", "User", 746, 61, 40, 24, null, "User"],
    ["add_device", "Add Device", 651, 107, 42, 40, null, "Add Device"], ["add_track", "Add Track", 651, 148, 42, 42, null, "Add Track"],
    ["device", "Device", 705, 107, 40, 40, null, "Device"], ["mix", "Mix", 746, 107, 40, 40, null, "Mix"],
    ["browse", "Browse", 705, 148, 40, 42, null, "Browse"], ["clip", "Clip", 746, 148, 40, 42, null, "Clip"],
    ["master", "Master", 651, 213, 42, 24, null, "Master"],
    ["repeat", "Repeat", 705, 393, 40, 40, null, "Repeat"], ["accent", "Accent", 746, 393, 40, 40, null, "Accent"],
    ["scale", "Scale", 705, 434, 40, 36, null, "Scale"], ["layout", "Layout", 746, 434, 40, 36, null, "Layout"],
    ["note", "Note", 705, 471, 40, 34, null, "Note"], ["session", "Session", 746, 471, 40, 34, null, "Session"],
    ["shift", "Shift", 705, 595, 40, 25, null, "Shift"], ["select", "Select", 746, 595, 40, 25, null, "Select"],
  ];
  // The two diamond keys: [x, y, size, [top, right, bottom, left] ids, labels]
  const DIAMONDS = [
    [705, 213, 81, ["up", "right", "down", "left"], ["", "", "", ""]],
    [705, 510, 81, ["octave_up", "page_right", "octave_down", "page_left"], ["Octave", "Page", "Octave", "Page"]],
  ];
  // The scene buttons right of the pads, top to bottom
  const SCENE = ["1_32t", "1_32", "1_16t", "1_16", "1_8t", "1_8", "1_4t", "1_4"];
  const SCENE_LABEL = { "1_4": "1/4", "1_4t": "1/4t", "1_8": "1/8", "1_8t": "1/8t", "1_16": "1/16", "1_16t": "1/16t", "1_32": "1/32", "1_32t": "1/32t" };

  const NAMES = {
    enc_tempo: "Tempo encoder", enc_swing: "Swing encoder (post-fader volume)", enc_master: "Master encoder (synth volume)",
    touchstrip: "Touch strip", up: "Up", down: "Down", left: "Left", right: "Right",
    octave_up: "Octave Up", octave_down: "Octave Down", page_left: "Page Left", page_right: "Page Right",
  };
  // push2_python's name for each control
  const PUSH2_NAMES = {
    enc_tempo: "Tempo Encoder", enc_swing: "Swing Encoder", enc_master: "Master Encoder",
    up: "Up", down: "Down", left: "Left", right: "Right",
    octave_up: "Octave Up", octave_down: "Octave Down", page_left: "Page Left", page_right: "Page Right",
  };
  for (let i = 1; i <= 8; i++) {
    NAMES["enc_" + i] = "Encoder " + i;
    NAMES["upper_row_" + i] = "Upper button " + i;
    NAMES["lower_row_" + i] = "Lower button " + i;
    PUSH2_NAMES["enc_" + i] = "Track" + i + " Encoder";
    PUSH2_NAMES["upper_row_" + i] = "Upper Row " + i;
    PUSH2_NAMES["lower_row_" + i] = "Lower Row " + i;
  }
  SIDE_BUTTONS.forEach(([id, label, , , , , , name]) => { if (!NAMES[id]) NAMES[id] = label; PUSH2_NAMES[id] = name; });
  SCENE.forEach((id) => { NAMES[id] = SCENE_LABEL[id]; PUSH2_NAMES[id] = SCENE_LABEL[id]; });

  // ---- How an LED looks ----------------------------------------------------
  const PAD_OFF = "#060607";       // an unlit pad: near black, well apart from gray_dark
  const WHITE = "#ffffff";         // a white LED on
  const DIM = "#8e8e95";           // a white LED dimmed (available, not active)

  // The Push's LED animations (MIDI channel of the note or CC), at 120 bpm as
  // push2_python leaves them: 1-5 one-shot, 6-10 pulsing, 11-15 blinking, each a
  // 24th, 16th, 8th, quarter or half note long.
  const BEAT_SECONDS = 0.5;
  const ANIM_BEATS = [1 / 6, 1 / 4, 1 / 2, 1, 2];
  function animation(channel) {
    if (channel >= 6 && channel <= 15) {
      return { kind: channel <= 10 ? "pulse" : "blink", seconds: ANIM_BEATS[(channel - 6) % 5] * BEAT_SECONDS };
    }
    return null;
  }

  function svg(tag, attrs, parent) {
    const n = document.createElementNS(SVG_NS, tag);
    for (const k in attrs) n.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(n);
    return n;
  }

  function build(hooks) {
    hooks = hooks || {};
    const el = {};          // id -> the control's outline shape
    const groups = {};      // id -> its <g>
    const labels = {};      // id -> the text or icon that lights up
    const leds = {};        // id -> the LED bar of an upper or lower row button
    const pads = [];        // [row][col] rects

    function control(parent, id, draw) {
      const g = svg("g", { class: "ctl", tabindex: 0, role: "button", "data-id": id, "aria-label": NAMES[id] || id }, parent);
      el[id] = draw(g);
      groups[id] = g;
      if (hooks.onControl) hooks.onControl(g, id, el[id]);
      return g;
    }

    // Labels sit top-left, as printed on the Push; long ones wrap
    function printLabel(g, label, x, y, w) {
      const words = label.length * 4.3 > w - 6 ? label.split(" ") : [label];
      const t = svg("text", { x: x + 4, y: y + 10, class: "btn-label" }, g);
      words.forEach((word, i) => {
        const span = svg("tspan", { x: x + 4, dy: i ? 8.5 : 0 }, t);
        span.textContent = word;
      });
      return t;
    }

    function button(parent, id, label, x, y, w, h, icon) {
      control(parent, id, (g) => {
        const r = svg("rect", { x: x, y: y, width: w, height: h, rx: 2, class: "btn" }, g);
        if (icon === "record") labels[id] = svg("circle", { cx: x + w / 2, cy: y + h / 2, r: 8, class: "icon-line" }, g);
        else if (icon === "play") labels[id] = svg("path", { d: `M${x + w / 2 - 6} ${y + h / 2 - 9} L${x + w / 2 + 8} ${y + h / 2} L${x + w / 2 - 6} ${y + h / 2 + 9} Z`, class: "icon-line" }, g);
        else {
          const lab = svg("g", { class: "lab" }, g);
          printLabel(lab, label, x, y, w);
          if (icon === "chevron") {
            const cx = x + w - 13, cy = y + h - 13;
            svg("path", { d: `M${cx} ${cy - 5} L${cx + 5} ${cy} L${cx} ${cy + 5}`, class: "chevron" }, lab);
          }
          labels[id] = lab;
        }
        return r;
      });
    }

    function rowButton(parent, id, x, y) {
      control(parent, id, (g) => {
        const r = svg("rect", { x: x, y: y, width: PAD_W + 2, height: 24, rx: 2, class: "btn" }, g);
        leds[id] = svg("rect", { x: x + 5, y: y + 10.5, width: PAD_W - 8, height: 3, rx: 1.5, class: "led" }, g);
        return r;
      });
    }

    // A square key split corner to corner into four triangles, chevrons pointing out
    function diamond(parent, [x, y, size, ids, words]) {
      const cx = x + size / 2, cy = y + size / 2;
      const corners = [[x, y], [x + size, y], [x + size, y + size], [x, y + size]];
      const chev = [[0, -1], [1, 0], [0, 1], [-1, 0]];
      svg("rect", { x: x, y: y, width: size, height: size, rx: 2, class: "btn diamond-base" }, parent);
      ids.forEach((id, i) => control(parent, id, (g) => {
        const a = corners[i], b = corners[(i + 1) % 4];
        const tri = svg("path", { d: `M${a[0]} ${a[1]} L${b[0]} ${b[1]} L${cx} ${cy} Z`, class: "btn tri" }, g);
        const [dx, dy] = chev[i];
        const px = cx + dx * 12, py = cy + dy * 12;
        const tip = [px + dx * 4, py + dy * 4];
        const side = [-dy * 6, dx * 6];
        const path = `M${px - dx * 2 + side[0]} ${py - dy * 2 + side[1]} L${tip[0]} ${tip[1]} L${px - dx * 2 - side[0]} ${py - dy * 2 - side[1]}`;
        const icon = svg("g", {}, g);
        svg("path", { d: path, class: "chevron" }, icon);
        if (words[i]) {
          const t = svg("text", { x: cx + dx * 29, y: cy + dy * 28 + 2.5, class: "btn-label mid" }, icon);
          t.textContent = words[i];
        }
        labels[id] = icon;
        return tri;
      }));
      svg("path", { d: `M${x} ${y} L${x + size} ${y + size} M${x + size} ${y} L${x} ${y + size}`, class: "diamond-x" }, parent);
    }

    const s = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "push", role: "group", "aria-label": "Push 2 controller" });
    svg("rect", { x: 1, y: 1, width: W - 2, height: H - 2, rx: 10, class: "body" }, s);

    // Encoders: tempo and swing, eight above the display, master
    const encs = [["enc_tempo", 36], ["enc_swing", 99]];
    for (let i = 1; i <= 8; i++) encs.push(["enc_" + i, COL_X(i - 1) + PAD_W / 2]);
    encs.push(["enc_master", 745]);
    encs.forEach(([id, cx]) => control(s, id, (g) => {
      g.classList.add("knob-ctl");
      const k = svg("circle", { cx: cx, cy: ENC_Y, r: 13.5, class: "knob" }, g);
      svg("circle", { cx: cx, cy: ENC_Y, r: 10, class: "knob-top" }, g);
      return k;
    }));
    const mark = svg("text", { x: 672, y: ENC_Y + 3, class: "wordmark" }, s);
    mark.textContent = "PUSHPIN";

    // Display: the bezel, and the screen in its own 960x160 pixels
    svg("rect", { x: 138, y: 105, width: 497, height: 88, rx: 2, class: "bezel" }, s);
    const screenSvg = svg("svg", { x: 142, y: 109, width: 489, height: 80, viewBox: "0 0 960 160", preserveAspectRatio: "none", class: "screen-px" }, s);
    svg("rect", { x: 0, y: 0, width: 960, height: 160, fill: "#000" }, screenSvg);
    const screen = svg("g", {}, screenSvg);

    // The upper row sits above the display, the lower row below it
    for (let i = 0; i < 8; i++) {
      rowButton(s, "upper_row_" + (i + 1), COL_X(i), 61);
      rowButton(s, "lower_row_" + (i + 1), COL_X(i), 213);
    }

    SIDE_BUTTONS.forEach(([id, label, x, y, w, h, icon]) => button(s, id, label, x, y, w, h, icon));
    DIAMONDS.forEach((dm) => diamond(s, dm));

    // Touch strip
    control(s, "touchstrip", (g) => {
      const r = svg("rect", { x: 77, y: PAD_Y, width: 47, height: 7 * ROW + PAD_H, rx: 2, class: "strip" }, g);
      for (let i = 0; i < 4; i++) svg("circle", { cx: 100.5, cy: PAD_Y + 2.6 * ROW + i * 12, r: 2, class: "strip-led" }, g);
      return r;
    });

    // Pads
    const pg = svg("g", { class: "pads" }, s);
    for (let r = 0; r < 8; r++) {
      pads.push([]);
      for (let c = 0; c < 8; c++) {
        const p = svg("rect", { x: COL_X(c), y: PAD_Y + r * ROW, width: PAD_W, height: PAD_H, rx: 3, class: "pad",
          tabindex: r === 0 && c === 0 ? 0 : -1, role: "button", "aria-label": "Pad, row " + (r + 1) + ", column " + (c + 1) }, pg);
        p.dataset.r = r; p.dataset.c = c;
        p.style.fill = PAD_OFF;
        if (hooks.onPad) hooks.onPad(p, r, c);
        pads[r].push(p);
      }
    }

    // Scene buttons, 1/32t at the top
    SCENE.forEach((id, r) => button(s, id, SCENE_LABEL[id], 651, PAD_Y + r * ROW, 42, PAD_H, "chevron"));

    // alt: the colour a blink alternates with (the Push's animation start
    // colour); without one a blink or pulse fades the LED towards off
    function animate(node, anim, alt) {
      node.classList.toggle("led-pulse", !!anim && anim.kind === "pulse");
      node.classList.toggle("led-blink", !!anim && anim.kind === "blink" && !alt);
      node.classList.toggle("led-blink-alt", !!anim && anim.kind === "blink" && !!alt);
      node.style.setProperty("--led-alt", alt || "");
      node.style.animationDuration = anim ? anim.seconds + "s" : "";
    }

    return {
      svg: s, el, groups, labels, leds, pads, screen, screenSvg,
      /** A button's LED: a CSS colour, or null/"" for off. opts: {selected, anim} */
      setButton(id, color, opts) {
        opts = opts || {};
        if (leds[id]) {
          leds[id].style.fill = color || "";
          leds[id].classList.toggle("selected", !!opts.selected);
          animate(leds[id], color && opts.anim);
        }
        if (labels[id]) {
          labels[id].style.color = color || "";   // labels and icons draw in currentColor
          animate(labels[id], color && opts.anim);
        }
      },
      /** A pad's LED: a CSS colour, or null/"" for off. opts: {anim, alt} */
      setPad(r, c, color, opts) {
        const p = pads[r][c];
        p.style.fill = color || PAD_OFF;
        animate(p, color && opts && opts.anim, color && opts && opts.alt);
      },
      /** Outline a control (or a pad, given as [r, c]) as held down. */
      setHeld(id, held) {
        const shape = Array.isArray(id) ? pads[id[0]][id[1]] : el[id];
        if (shape) shape.classList.toggle("held", !!held);
      },
    };
  }

  window.PushDrawing = {
    build, animation,
    W, H, COL_X, PAD_W, PAD_H, PAD_Y, ROW, ENC_Y,
    SIDE_BUTTONS, DIAMONDS, SCENE, SCENE_LABEL, NAMES, PUSH2_NAMES,
    PAD_OFF, WHITE, DIM,
  };
})();
