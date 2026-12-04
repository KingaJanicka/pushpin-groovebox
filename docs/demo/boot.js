// Starting Pushpin in Pyodide, shared by the page (main.js) and the Node harness.
//
//   const py = await bootPushpin({ loadPyodide, zip, bridge, indexURL, log });
//   py.event("on_pad_pressed", 92, [0, 0], 100);
//
// `bridge` is what Python calls (pushpin_bridge): master_params(dict), midi_send(bytes),
// draw(commands), measure_text(cssFont, text) -> [width, ascent, descent],
// osc_send(port, address, args), synth_midi(portName, bytes), reload(), and
// set_routing(ports, volumePort): which MIDI port plays which mono2k track, sent
// before Python sends the first sound.
//
// persist: keep what Pushpin saves (sequences, sounds, presets, settings) in the
// browser's IndexedDB, as the Pi keeps it on its card: restored before the app
// starts; save() stores what changed since, forget() drops it all.

export async function bootPushpin({ loadPyodide, zip, bridge, indexURL, log = console.log, persist = false }) {
  const t0 = performance.now();
  const pyodide = await loadPyodide({ indexURL, stdout: (s) => log(s), stderr: (s) => log(s) });
  log(`Pyodide ${pyodide.version} up in ${Math.round(performance.now() - t0)} ms`);
  await pyodide.loadPackage("numpy", { messageCallback: () => {} });
  pyodide.unpackArchive(zip, "zip", { extractDir: "/pushpin" });
  pyodide.registerJsModule("pushpin_bridge", bridge);
  pyodide.runPython(`
import sys
sys.path[:0] = ["/pushpin/web_py/shims", "/pushpin/web_py", "/pushpin"]
`);
  const FS = pyodide.FS;
  const sync = (populate) => new Promise((resolve, reject) => FS.syncfs(populate, (e) => (e ? reject(e) : resolve())));
  if (persist) {
    FS.mkdirTree("/persist");
    FS.mount(FS.filesystems.IDBFS, {}, "/persist");
    await sync(true);
  }
  const t1 = performance.now();
  const restored = await pyodide.runPythonAsync(`
import pushpin_web
n = pushpin_web.restore_saved() if ${persist ? "True" : "False"} else 0
pushpin_web.start("/pushpin")
n
`);
  if (restored) log(`restored ${restored} saved file${restored === 1 ? "" : "s"} (sequences, sounds, presets, settings)`);
  log(`Pushpin started in ${Math.round(performance.now() - t1)} ms`);
  const web = pyodide.pyimport("pushpin_web");
  return {
    pyodide,
    event: (action, ...args) => web.event(action, ...args),
    /** Store what Pushpin wrote since the last save; how many files changed. */
    async save(force = false) {
      if (!persist) return 0;
      const n = web.save_changes.callKwargs({ force });
      if (n) await sync(false);
      return n;
    },
    /** Drop every saved file (the next load starts as a new Pushpin). */
    async forget() {
      if (!persist) return;
      web.forget_saved();
      await sync(false);
    },
    state: () => {
      const s = web.state();
      const out = s.toJs({ dict_converter: Object.fromEntries });
      s.destroy();
      return out;
    },
  };
}

// The Push's events, as push2-midi.js emits them, in push2_python's terms
export const PUSH_EVENTS = {
  padPressed: (d) => ["on_pad_pressed", d.n, d.ij, d.velocity],
  padReleased: (d) => ["on_pad_released", d.n, d.ij, d.velocity],
  padAftertouch: (d) => ["on_pad_aftertouch", d.n, d.ij, d.value],
  // As push2_python: channel aftertouch is a pad aftertouch with no pad (undefined: None)
  channelAftertouch: (d) => ["on_pad_aftertouch", undefined, undefined, d.value],
  buttonPressed: (d) => ["on_button_pressed", d.name],
  buttonReleased: (d) => ["on_button_released", d.name],
  encoderRotated: (d) => ["on_encoder_rotated", d.name, d.increment],
  encoderTouched: (d) => ["on_encoder_touched", d.name],
  encoderReleased: (d) => ["on_encoder_released", d.name],
  touchstrip: (d) => ["on_touchstrip_touched", d.value],
  sustain: (d) => ["on_sustain_pedal", d.on],
};
