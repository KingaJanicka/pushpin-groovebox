// mono2k on the audio thread: engines/m2k/m2k_wasm.c (m2k-jack's engine) in an AudioWorklet.
// The page sends {type: "init", module} once (a compiled WebAssembly.Module), then
// {type: "midi", track, bytes} and {type: "gain", track, gain} as Pushpin plays.

// m2k.wasm is built for WASI, but nothing it runs touches files or clocks: every import
// answers "done" (0), except exiting, which shouldn't happen
const wasiStub = new Proxy({}, {
  get: (_, name) => (name === "proc_exit" ? (code) => { throw new Error(`m2k.wasm exited (${code})`); } : () => 0),
});

class M2KProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.e = null;
    this.pending = [];
    this.port.onmessage = ({ data }) => {
      if (data.type === "init") this.init(data.module);
      else this.pending.push(data);
    };
  }

  init(module) {
    const instance = new WebAssembly.Instance(module, { wasi_snapshot_preview1: wasiStub });
    const e = instance.exports;
    if (e._initialize) e._initialize();
    if (!e.wm_init(sampleRate)) throw new Error(`m2k.wasm: bad sample rate ${sampleRate}`);
    this.e = e;
    this.port.postMessage({ type: "ready", sampleRate });
  }

  process(_inputs, outputs) {
    const e = this.e;
    const [left, right] = outputs[0];
    if (!e) return true;
    // Everything that arrived since the last block goes in at its start (≤ 128 frames late)
    for (const m of this.pending) {
      if (m.type === "midi") {
        const b = m.bytes;
        e.wm_midi(m.track, b[0], b[1] ?? 0, b[2] ?? 0, b.length);
      } else if (m.type === "gain") {
        e.wm_set_gain(m.track, m.gain);
      }
    }
    this.pending.length = 0;
    const n = e.wm_render(left.length);
    const buf = new Float32Array(e.memory.buffer, e.wm_out(), 2 * n);
    for (let i = 0; i < n; i++) {
      left[i] = buf[2 * i];
      right[i] = buf[2 * i + 1];
    }
    return true;
  }
}

registerProcessor("m2k", M2KProcessor);
