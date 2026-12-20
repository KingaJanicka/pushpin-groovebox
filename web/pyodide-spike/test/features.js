// Every feature the website manual describes, checked for what it should do (not
// only that nothing raised): through the drawn Push, and through raw Push MIDI as
// the hardware sends it. In the page's console, after a click (for the sound):
//
//   const { features } = await import("./test/features.js");
//   await features();          // -> { passed, failed: [{ name, error }] }
//
// It changes the demo's state (tracks, sequences, sounds) and so saves them: press
// "Forget saved state" afterwards for a fresh start.

import { harness } from "./harness.js";

const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);
function expect(cond, what) {
  if (!cond) throw new Error(what);
}

export async function features() {
  const H = harness();
  window.pushpinNoReload = true;
  H.py(`
m = p.metro_sequencer_mode
ps = p.preset_selection_mode
def grid(track, layer):
    g = m.metro_seq_pad_state[track][layer]
    return [''.join('#' if v is True else ('o' if v == 'Off' else ('T' if v == 'Tie' else '.')) for v in row) for row in g]
def machine(track):
    return p.instruments[track].osc['client'].values.get('/cc/14')
def mutes(track):
    return list(p.mute_mode.tracks_active[track].values())
`);
  const top = () => H.S().modes.at(-1);
  const has = (mode) => H.S().modes.includes(mode);
  const toDevices = async () => {
    for (const b of ["browse", "session", "mute"]) {
      const want = { browse: "PresetSelectionMode", session: "ClipSelectionMode", mute: "MuteMode" }[b];
      if (has(want)) await H.press(b, 120);
    }
  };
  const toMode = async (mode) => { await toDevices(); if (!has(mode)) await H.press(mode === "MelodicMode" ? "layout" : "note", 150); };

  const results = { passed: [], failed: [] };
  const check = async (name, fn) => {
    const errorsBefore = H.S().errors;
    try {
      await fn();
      const errors = H.S().errors - errorsBefore;
      expect(errors === 0, `${errors} error(s) in Pushpin: ${window.pushpin.state().recent_errors.at(-1)?.slice(-300)}`);
      results.passed.push(name);
    } catch (e) {
      results.failed.push({ name, error: e.message });
    }
  };

  await H.press("lower_row_1", 100);
  await toMode("MelodicMode");

  // ── global buttons ──────────────────────────────────────────────────────
  await check("Note goes to the Sequencer, Layout to Play", async () => {
    await H.press("note", 150); expect(has("MetroSequencerMode"), "no sequencer");
    await H.press("note", 150); expect(has("MetroSequencerMode"), "NOTE left the sequencer");
    await H.press("layout", 150); expect(has("MelodicMode"), "no keyboard");
    await H.press("layout", 150); expect(has("MelodicMode"), "LAYOUT left the keyboard");
  });
  for (const [b, mode] of [["session", "ClipSelectionMode"], ["mute", "MuteMode"], ["browse", "PresetSelectionMode"]]) {
    await check(`${b} opens and closes ${mode}`, async () => {
      await H.press(b, 150); expect(top() === mode, `top is ${top()}`);
      await H.press(b, 150); expect(!has(mode), "still open");
    });
  }
  await check("Setup steps through three pages and closes", async () => {
    const pages = [];
    for (let i = 0; i < 3; i++) { await H.press("setup", 120); pages.push(+H.py("str(p.settings_mode.current_page)")); }
    expect(eq(pages, [0, 1, 2]), `pages ${pages}`);
    await H.press("setup", 150); expect(!has("SettingsMode"), "still open");
  });
  await check("User turns the display off and on", async () => {
    await H.press("user", 100); expect(H.py("str(p.use_push2_display)") === "False", "still on");
    await H.press("user", 100); expect(H.py("str(p.use_push2_display)") === "True", "still off");
  });
  await check("Play sequences every track with MIDI clock; stop ends the notes", async () => {
    H.take(); await H.press("play", 1500);
    const l = H.take();
    expect(H.S().playing, "not playing");
    const tracks = new Set(H.notesOn(l).map((e) => e.t));
    expect(tracks.size === 8, `notes on ${tracks.size} tracks`);
    const clocks = l.filter((e) => e.k === "midi" && e.b[0] === 0xf8).length;
    expect(clocks >= 60 && clocks <= 80, `${clocks} clock pulses in 1.5 s at 120 bpm`);
    await H.press("play", 300);
    expect(!H.S().playing, "still playing");
    expect(H.take().some((e) => e.k === "midi" && (e.b[0] & 0xf0) === 0xb0 && e.b[1] === 123), "no all-notes-off");
  });
  await check("The lower row selects the tracks", async () => {
    for (let i = 1; i <= 8; i++) { await H.press(`lower_row_${i}`, 60); expect(H.S().track === `Pushpin ${i - 1}`, `button ${i}: ${H.S().track}`); }
    await H.press("lower_row_1", 100);
  });

  // ── device pages and encoders ───────────────────────────────────────────
  await check("Upper row and left/right buttons choose devices and pages", async () => {
    const labels = [];
    for (let i = 1; i <= 8; i++) { await H.press(`upper_row_${i}`, 60); labels.push(H.D().label); }
    expect(new Set(labels).size === 8, `devices ${labels}`);
    await H.press("upper_row_1", 80); await H.press("upper_row_1", 80);
    await H.press("right", 100); expect(H.S().ipage === 1, "right: no second row");
    await H.press("left", 100); expect(H.S().ipage === 0, "left: no first row");
  });
  await check("Encoders 1-8 turn the shown controls, and the synth follows", async () => {
    if (H.D().page !== 0) await H.press("upper_row_1", 80);
    // Up, or down for a control already at its top (a saved sound may have put it there)
    const params = new Set(), moved = [];
    for (let i = 1; i <= 8; i++) {
      for (const clicks of [6, -6]) {
        const was = H.D().controls[i - 1][1];
        H.take(); await H.turn(`enc_${i}`, clicks, 40);
        // an NRPN's parameter (CC 98), or a plain CC (switch-like controls)
        const ccs = H.take().filter((e) => e.k === "midi" && (e.b[0] & 0xf0) === 0xb0);
        const nrpn = ccs.filter((e) => e.b[1] === 98).map((e) => `nrpn ${e.b[2]}`);
        const sent = nrpn.length ? nrpn : ccs.filter((e) => ![99, 98, 6, 38].includes(e.b[1])).map((e) => `cc ${e.b[1]}`);
        if (H.D().controls[i - 1][1] !== was) {
          moved.push(i); sent.forEach((n) => params.add(n));
          await H.turn(`enc_${i}`, -clicks, 40);
          break;
        }
      }
    }
    expect(moved.length === 8, `encoders that moved their control: ${moved}`);
    expect(params.size === 8, `synth parameters ${[...params]}`);
  });
  await check("Dragging a value on the display turns the encoder above it", async () => {
    for (let i = 1; i <= 8; i++) {
      const before = H.D().controls;
      const label = before[i - 1]?.[0];
      if (!label) continue; // (a spacer)
      const changed = () => H.D().controls.map((c, n) => (eq(c, before[n]) ? 0 : n + 1)).filter(Boolean);
      let way = 4;
      await H.turn(`enc_${i}`, way, 40, H.value(i));
      if (!changed().length) { way = -4; await H.turn(`enc_${i}`, way, 40, H.value(i)); } // (it was at its maximum)
      expect(eq(changed(), [i]), `dragging ${label} changed ${changed()}`);
      await H.turn(`enc_${i}`, -way, 40, H.value(i));
    }
  });
  await check("Tempo encoder: a BPM a click", async () => {
    const t = H.S().tempo; await H.turn("enc_tempo", 3); expect(H.S().tempo === t + 3, `${t} -> ${H.S().tempo}`);
    await H.turn("enc_tempo", -3);
  });
  await check("Mix: MNM Reverb's two pages, and its knobs", async () => {
    await H.press("mix", 120); expect(has("MixerMode"), "no mixer");
    await H.press("upper_row_6", 120);
    const reverb = () => H.json("dict(page=p.mixer_mode.device.page, values=p.m2k_reverb.values)");
    const { values: { decay } } = reverb();
    await H.turn("enc_1", 5); expect(reverb().values.decay === decay + 5, `decay ${reverb().values.decay}`);
    await H.turn("enc_1", -5); expect(reverb().values.decay === decay, "decay didn't come back");
    await H.press("upper_row_6", 120); expect(reverb().page === 1, "no second page");
    await H.press("upper_row_6", 120); expect(reverb().page === 0, "the slot's button didn't turn the page");
    await H.press("mix", 120); expect(!has("MixerMode"), "the mixer stayed open");
  });

  await check("Mix: Master Drive's types and Master EQ", async () => {
    const bus = () => H.json("p.master_bus.values");
    const was = bus();
    await H.press("mix", 120); await H.press("upper_row_4", 120);
    await H.turn("enc_1", 10); expect(bus().drive_type === 3, `type ${bus().drive_type}`);
    await H.turn("enc_1", -12); expect(bus().drive_type === 0, "not back to Inflate");
    await H.press("upper_row_5", 120);
    await H.turn("enc_1", 4); expect(bus().eq_low === was.eq_low + 2, `low ${bus().eq_low}`);
    await H.turn("enc_1", -4); expect(eq(bus(), { ...was }), "the EQ didn't come back");
    await H.press("mix", 120);
  });
  await check("Master encoder: the sound's level reaches the synth", async () => {
    H.take(); await H.turn("enc_master", -3);
    expect(H.take().some((e) => e.k === "midi" && e.b[1] === 98 && e.b[2] === 7), "no level change sent");
    await H.turn("enc_master", 3);
  });
  await check("Swing encoder: the track's fader reaches the synth", async () => {
    H.take(); await H.turn("enc_swing", -3);
    expect(H.take().some((e) => e.k === "gain" && e.t === 0), "no gain sent");
    await H.turn("enc_swing", 3);
  });

  // ── menus ───────────────────────────────────────────────────────────────
  await check("Add Device: the arrows choose another machine", async () => {
    const was = H.json("machine('Pushpin 0')");
    await H.press("add_device", 150); expect(top() === "MenuMode", "no menu");
    // (Left instead, when the menu opened on the last machine)
    const at = () => +H.py("str(p.menu_mode.selected_menu_item_index)");
    const start = at(); await H.press("right"); await H.press("right");
    if (at() === start) { await H.press("left"); await H.press("left"); }
    await H.press("add_device", 300);
    expect(!has("MenuMode"), "menu still open");
    expect(H.json("machine('Pushpin 0')") !== was, `machine still ${was}`);
  });
  await check("Add Track: Surge XT is crossed out and refused (only on the Pi)", async () => {
    await H.press("add_track", 150); expect(top() === "EngineSelectionMode", "no menu");
    await H.press("left");
    H.py(`
_orig_notify = p.add_display_notification
_shown = []
def _notify(text, *a, **k):
    _shown.append(text)
    return _orig_notify(text, *a, **k)
p.add_display_notification = _notify
`);
    await H.press("add_track", 300);
    expect(H.S().engine === "mono2k", `engine ${H.S().engine}`);
    expect(top() === "EngineSelectionMode", "menu closed");
    expect(H.json("_shown").some((t) => /only in the Raspberry Pi version/.test(t)), `message ${H.json("_shown")}`);
    H.py("p.add_display_notification = _orig_notify");
    await H.press("add_track", 200);   // mono2k highlighted? closes on the track's own engine
    if (has("EngineSelectionMode")) { await H.press("right"); await H.press("add_track", 200); }
    expect(!has("EngineSelectionMode"), "menu still open");
  });

  // ── play mode ───────────────────────────────────────────────────────────
  await toMode("MelodicMode");
  // (from the default octave: a saved state may have moved the keyboard)
  H.py("p.melodic_mode.set_root_midi_note(64)");
  await check("Play: pads are semitones across and fourths up", async () => {
    H.take(); await H.hit(7, 0); await H.hit(7, 1); await H.hit(6, 0);
    const [a, b, c] = H.notesOn(H.take()).map((e) => e.b[1]);
    expect(b === a + 1 && c === a + 5, `notes ${a} ${b} ${c}`);
  });
  await check("Octave up and down move the keyboard by 12", async () => {
    H.take(); await H.hit(7, 0); await H.press("octave_up", 80); await H.hit(7, 0); await H.press("octave_down", 80);
    const [a, b] = H.notesOn(H.take()).map((e) => e.b[1]);
    expect(b === a + 12, `notes ${a} ${b}`);
  });
  await check("Real Push: pad velocity reaches the synth", async () => {
    H.take(); await H.raw([0x90, 36, 30]); await H.raw([0x80, 36, 0]); await H.raw([0x90, 36, 120]); await H.raw([0x80, 36, 0]);
    const v = H.notesOn(H.take()).map((e) => e.b[2]);
    expect(eq(v, [30, 120]), `velocities ${v}`);
  });
  await check("Accent plays every pad at full velocity", async () => {
    await H.press("accent", 80); H.take(); await H.raw([0x90, 36, 30]); await H.raw([0x80, 36, 0]); await H.press("accent", 80);
    const v = H.notesOn(H.take()).map((e) => e.b[2]);
    expect(eq(v, [127]), `velocities ${v}`);
  });
  await check("Real Push: buttons and encoders as raw MIDI", async () => {
    await H.raw([0xb0, 85, 127]); await H.raw([0xb0, 85, 0], 300);
    expect(H.S().playing, "Play (CC 85) didn't start");
    await H.raw([0xb0, 85, 127]); await H.raw([0xb0, 85, 0], 200);
    expect(!H.S().playing, "Play didn't stop");
    const t = H.S().tempo; await H.raw([0xb0, 14, 1], 60); expect(H.S().tempo === t + 1, "tempo encoder (CC 14)");
    await H.raw([0xb0, 14, 127], 60);
  });

  // ── sequencer ───────────────────────────────────────────────────────────
  await toMode("MetroSequencerMode");
  await check("Sequencer: a pad sets its stage's pitch", async () => {
    await H.press("1_32t", 100);
    await H.hit(2, 6, 60); await H.sleep(150);
    expect(H.json("grid('Pushpin 0', 'pitch')").map((r) => r[6]).join("") === "..#.....", "column 7");
  });
  await check("Sequencer: hold a step and turn an encoder to lock it; Delete clears it", async () => {
    await H.padDown(4, 6, 700); await H.turn("enc_1", 5, 100); await H.padUp(4, 6, 150);
    const locked = H.json("[v for dev in m.instrument_sequencers['Pushpin 0'].locks[6*8] for v in dev if v is not None]");
    expect(locked.length === 1, `locks ${locked}`);
    await H.padDown(4, 6, 700); await H.press("delete", 100); await H.padUp(4, 6, 150);
    expect(H.json("[v for dev in m.instrument_sequencers['Pushpin 0'].locks[6*8] for v in dev if v is not None]").length === 0, "lock not cleared");
  });
  await check("Gate layer: Select + pad sets a stage's length, Shift + pad ties", async () => {
    await H.press("1_16", 100);
    await H.down("select"); await H.hit(3, 1); await H.up("select"); await H.sleep(150);
    // (rows 3-7 are the stage's five pulses: row 3 on, rows 4-5 off unless tied before)
    const col = H.json("grid('Pushpin 0', 'gate')").map((r) => r[1]).join("");
    expect(col.slice(0, 3) === "..." && col[3] === "#" && /^[oT]{3}$/.test(col.slice(4, 7)), `stage length: ${col}`);
    // Shift + a pulse toggles its tie
    const tie = () => H.json("grid('Pushpin 0', 'gate')")[6][1];
    const was = tie();
    await H.down("shift"); await H.hit(6, 1); await H.up("shift"); await H.sleep(150);
    const now = tie();
    expect((was === "T") !== (now === "T"), `tie ${was} -> ${now}`);
    await H.press("1_32t", 100);
  });
  await check("Shift + pad sets a layer's length (not the gate's)", async () => {
    const len = (layer) => H.json(`m.instrument_sequencers['Pushpin 0'].get_track_length('${layer}')`);
    await H.press("1_32", 100);                                       // octave
    const before = H.json("grid('Pushpin 0', 'octave')");
    await H.down("shift"); await H.hit(5, 2); await H.up("shift"); await H.sleep(150);
    expect(len("octave") === 3, `octave length ${len("octave")}`);
    expect(eq(H.json("grid('Pushpin 0', 'octave')"), before), "the pad edited a step");
    expect(len("pitch") === 8 && len("gate") === 8, "another layer changed");
    await H.down("shift"); await H.hit(5, 7); await H.up("shift"); await H.sleep(150);
    expect(len("octave") === 8, `back to full: ${len("octave")}`);
    await H.press("1_32t", 100);
  });
  await check("Shift + a layer button mutes that layer and stays on the page", async () => {
    await H.press("1_32t", 100);                                      // pitch shown
    await H.down("shift"); await H.press("1_16t", 100); await H.up("shift"); await H.sleep(100);
    expect(H.json("mutes('Pushpin 0')")[2] === false, "velocity not muted");
    expect(H.py("m.selected_track") === "pitch", `page changed to ${H.py("m.selected_track")}`);
    await H.down("shift"); await H.press("1_16t", 100); await H.up("shift"); await H.sleep(100);
    expect(H.json("mutes('Pushpin 0')")[2] === true, "velocity not back");
  });
  await check("Locked steps blink over the layer's colour, on every page", async () => {
    const seq = "m.instrument_sequencers['Pushpin 0']";
    const lockStage5 = (value) => H.py(`
for _s in range(32, 40):
    ${seq}.locks[_s][0][0] = ${value}
p.pads_need_update = True`);
    const blinking = () => [...document.querySelectorAll(".pad.led-blink-alt")]
      .map((p) => p.getAttribute("aria-label")).filter((l) => l.endsWith("column 5"));
    if (H.py(`${seq}.step_has_locks(32)`)) throw new Error("stage 5 already has locks");
    try {
      lockStage5("0.25");
      for (const layer of ["1_32t", "1_16", "1_32"]) {                // pitch, gate, octave
        await H.press(layer, 100); await H.sleep(150);
        expect(blinking().length > 0, `${layer}: no locked pad in column 5 blinks`);
      }
    } finally {
      lockStage5("None");
      await H.press("1_32t", 100);
    }
    await H.sleep(150);
    expect(blinking().length === 0, `still blinking: ${blinking()}`);
  });
  await check("Scale opens the timing page from any page", async () => {
    for (const from of ["layout", "session", "mute", "browse", "mix", "add_track", "setup"]) {
      await H.press("note", 150); await H.press(from, 150); await H.press("scale", 150);
      expect(has("MetroSequencerMode") && H.py("m.show_scale_menu"), `not from ${from}`);
      expect(!has("MixerMode") && !has("SettingsMode") && !has("EngineSelectionMode"), `${from} still open`);
      await H.press("scale", 150); expect(!H.py("m.show_scale_menu"), "didn't close");
    }
  });
  await check("A page opened over the timing page closes it", async () => {
    for (const [b, mode] of [["mix", "MixerMode"], ["add_track", "EngineSelectionMode"], ["add_device", "MenuMode"], ["setup", "SettingsMode"]]) {
      await H.press("scale", 150); await H.press(b, 150);
      expect(has(mode) && !H.py("m.show_scale_menu"), `${b}: ${H.S().modes}`);
      await H.press("scale", 150); await H.press("scale", 150);         // back to the devices
    }
  });
  await check("Timing page: Scale shows it, the encoders change it", async () => {
    await H.press("scale", 120);
    const t = () => H.json("[float(getattr(c, 'value', 0) or 0) for c in m.instrument_scale_edit_controls['Pushpin 0']]");
    const before = t(); await H.turn("enc_1", 3); await H.turn("enc_4", 3);
    const after = t();
    expect(after[0] > before[0] && after[3] > before[3], "unchanged");
    await H.turn("enc_1", -3); await H.turn("enc_4", -3);
    await H.press("scale", 120);
  });

  await check("Pages: Scale sets them, the cross chooses one, each plays in turn", async () => {
    const q = "m.instrument_sequencers['Pushpin 0']";
    const pitch = () => H.json(`[${q}.pitch[0], ${q}.pitch[64], ${q}.pages, m.shown_page('Pushpin 0')]`);
    await H.press("lower_row_1", 100); await H.press("note", 100); await H.press("1_32t", 100);
    const was = pitch();
    await H.press("octave_up", 100); expect(pitch()[3] === 0, "page 2 of a one-page clip");
    await H.press("scale", 120); await H.turn("enc_3", 4); await H.press("scale", 120);
    expect(pitch()[2] === 2, `pages ${pitch()[2]}`);
    await H.press("octave_up", 100); await H.hit(3, 0); await H.sleep(150);
    expect(pitch()[3] === 1 && pitch()[1] === 7 && pitch()[0] === was[0], `page 2: ${pitch()}`);
    await H.press("play"); const seen = new Set();
    for (let i = 0; i < 60 && seen.size < 2; i++) { await H.sleep(100); seen.add(H.py(`${q}.step_index // 64`)); }
    await H.press("play"); expect(seen.size === 2, `pages played: ${[...seen]}`);
    await H.press("scale", 120); await H.turn("enc_3", -4); await H.press("scale", 120);
    expect(pitch()[2] === 1 && pitch()[3] === 0, "not back to one page");
  });

  await check("Shift + Page moves the layer shown a stage, and back", async () => {
    const pads = () => H.json("[grid('Pushpin 0', l) for l in ('pitch', 'gate')]");
    await H.press("lower_row_1", 100); await H.press("note", 100); await H.press("1_32t", 100);
    await H.hit(2, 3); await H.sleep(100);
    const was = pads(), turned = [was[0].map((row) => row.slice(-1) + row.slice(0, -1)), was[1]];
    await H.down("shift"); await H.press("page_right", 120);
    expect(eq(pads(), turned), `right: ${pads()[0]}`);
    await H.press("page_left", 120); await H.up("shift");
    expect(eq(pads(), was), "left didn't move it back");
  });
  await check("Record: what's played becomes the pattern; Undo brings the old one back", async () => {
    const q = "m.instrument_sequencers['Pushpin 0']";
    const seq = () => H.json(`dict(p=${q}.pitch[:64:8], o=${q}.octave[:64:8], g=[str(x) for x in ${q}.gate[:64]], rec=p.live_record.recording is not None)`);
    if (H.S().playing) await H.press("play", 200);
    await H.press("lower_row_1", 100); await H.press("note", 100);
    const was = seq();
    await H.press("record", 150); expect(has("MelodicMode"), "no keyboard");
    expect(!H.S().playing && !seq().rec, "recording before a note");
    const note = (r, c) => +H.py(`p.melodic_mode.pad_ij_to_midi_note([${r}, ${c}])`);
    const notes = [note(6, 1), note(6, 4)];
    await H.hit(6, 1, 150); await H.sleep(800); await H.hit(6, 4, 150);
    expect(H.S().playing && seq().rec, "the first note didn't start it");
    await H.sleep(600); await H.press("record", 200);
    const now = seq();
    const made = new Set(now.p.map((x, i) => x + 12 * now.o[i]));
    expect(eq([...made], notes), `recorded ${[...made]}, played ${notes}`);
    expect(now.g.filter((g) => g === "True").length === 2, `gates ${now.g}`);
    H.take(); await H.sleep(2200);
    const heard = new Set(H.notesOn(H.take()).filter((e) => e.t === "Pushpin 0" || e.t === 0).map((e) => e.b[1]));
    expect(notes.every((n) => heard.has(n)), `heard ${[...heard]}`);
    await H.press("undo", 150); const back = seq();
    expect(eq([back.p, back.g], [was.p, was.g]), "not the old pattern");
    await H.press("play", 200); await H.press("note", 100);
  });

  // ── clips, mutes, presets, rename ───────────────────────────────────────
  await check("Clips: a pad switches its track's clip", async () => {
    await H.press("session", 150);
    await H.hit(3, 4); await H.sleep(150);
    expect(H.py("str(m.current_clip('Pushpin 4'))") === "3", "clip");
    await H.hit(0, 4); await H.sleep(150);
    await H.press("session", 150);
  });
  await check("Shift + a clip loads its preset too, and Shift + a preset its clip", async () => {
    const on = () => [H.py("str(m.current_clip('Pushpin 4'))"), H.py("str(ps.current_slot('Pushpin 4'))")].join();
    const was = on();
    await H.press("session", 150);
    await H.down("shift"); await H.hit(3, 4); await H.up("shift"); await H.sleep(200);
    expect(on() === "3,3", `clip, preset: ${on()}`);
    await H.press("browse", 150);
    await H.down("shift"); await H.hit(0, 4); await H.up("shift"); await H.sleep(200);
    expect(on() === "0,0" && was === "0,0", `preset, clip: ${on()} (was ${was})`);
    await toDevices();
  });
  await check("Clips: hold to copy and paste, DELETE and DELETE again", async () => {
    const pitch = (track) => H.py(`str(m.instrument_sequencers['${track}'].get_state() == m.instrument_sequencers['Pushpin 0'].get_state())`);
    await H.press("session", 150);
    await H.padDown(0, 0, 800); await H.press("upper_row_4", 150); await H.padUp(0, 0, 150);
    await H.padDown(6, 1, 800); await H.press("upper_row_5", 200);
    expect(pitch("Pushpin 1") === "True", "not pasted");
    await H.press("delete", 200);
    expect(pitch("Pushpin 1") === "False", "not deleted");
    await H.press("delete", 200);
    expect(pitch("Pushpin 1") === "True", "not back");
    await H.padUp(6, 1, 150);
    await H.hit(0, 1); await H.sleep(150);
    await H.press("session", 150);
  });
  await check("Mutes: a pad mutes one layer of one track", async () => {
    await H.press("mute", 150);
    await H.hit(1, 3); await H.sleep(100);
    expect(H.json("mutes('Pushpin 3')")[1] === false, "not muted");
    await H.hit(1, 3); await H.sleep(100);
    expect(H.json("mutes('Pushpin 3')")[1] === true, "not back");
    await H.press("mute", 150);
  });
  await check("Presets: hold a slot, choose with the encoders, let go to load", async () => {
    await H.press("browse", 150);
    const was = H.json("machine('Pushpin 0')");
    await H.padDown(4, 0, 800); await H.turn("enc_1", 2, 120); await H.turn("enc_2", 3, 120); await H.padUp(4, 0, 300);
    expect(H.json("ps.current_slot('Pushpin 0')") === 4, "slot (the pad's row)");
    expect(H.json("machine('Pushpin 0')") !== was, "same sound");
  });
  await check("Presets: hold to copy and paste, DELETE and DELETE again", async () => {
    const sound = () => H.py("str(__import__('m2k_state').capture(p.instruments['Pushpin 0'].osc['client'], ps.m2k_sounds).params)");
    const was = sound();
    await H.padDown(4, 0, 800); await H.press("upper_row_4", 150); await H.padUp(4, 0, 200);
    await H.padDown(5, 0, 800); await H.press("upper_row_5", 200); await H.padUp(5, 0, 200);
    expect(sound() === was, "not pasted");
    await H.press("delete", 200);
    expect(sound() !== was, "not reset");
    await H.press("delete", 200);
    expect(sound() === was, "not back");
    await H.hit(4, 0); await H.sleep(150);
  });
  await check("Presets: Save to New, then Rename", async () => {
    const list = () => H.json("sorted(__import__('os').listdir(ps.m2k_sounds.user_folder)) if __import__('os').path.isdir(ps.m2k_sounds.user_folder) else []");
    const before = list();
    await H.press("upper_row_2", 300);
    const added = list().filter((f) => !before.includes(f));
    expect(added.length === 1, `saved ${added}`);
    await H.press("upper_row_3", 200);
    expect(H.py("str(p.is_mode_active(p.rename_mode))") === "True", "no editor");
    // Up changes the first letter; a name that's taken keeps the editor open, so
    // go on to the next letter until one is free (as you would on the Push)
    for (let i = 0; i < 30 && H.py("str(p.is_mode_active(p.rename_mode))") === "True"; i++) {
      await H.press("up"); await H.press("select", 250);
    }
    expect(H.py("str(p.is_mode_active(p.rename_mode))") === "False", "editor still open");
    const now = list().filter((f) => !before.includes(f));
    expect(now.length === 1 && now[0] !== added[0], `renamed ${added} -> ${now}`);
    if (has("PresetSelectionMode")) await H.press("browse", 150);
  });

  window.pushpinNoReload = false;
  return { passed: results.passed.length, failed: results.failed, names: results.passed };
}
