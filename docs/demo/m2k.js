// The page's side of mono2k: an AudioContext running m2k-worklet.js, fed Pushpin's MIDI.

export class M2KSynth {
  static async create(wasmUrl, workletUrl) {
    // The smallest buffer the browser allows (latencyHint 0), at the output's own sample
    // rate (none given: no resampling between the synth and the speakers)
    const ctx = new AudioContext({ latencyHint: 0 });
    const [module] = await Promise.all([
      WebAssembly.compileStreaming(fetch(wasmUrl)),
      ctx.audioWorklet.addModule(workletUrl),
    ]);
    const node = new AudioWorkletNode(ctx, "m2k", { numberOfInputs: 0, outputChannelCount: [2] });
    const ready = new Promise((resolve) => {
      node.port.onmessage = ({ data }) => data.type === "ready" && resolve(data);
    });
    node.port.postMessage({ type: "init", module });
    node.connect(ctx.destination);
    const analyser = new AnalyserNode(ctx, { fftSize: 2048 });
    node.connect(analyser);
    // (the worklet only starts, and says it's ready, once the context runs: after a click)
    return new M2KSynth(ctx, node, ready, analyser);
  }

  constructor(ctx, node, ready, analyser) {
    this.ctx = ctx;
    this.node = node;
    this.ready = ready;
    this.analyser = analyser;
    this._buf = new Float32Array(analyser.fftSize);
  }

  /** The output's peak over the last ~40 ms, in dBFS (-Infinity: silence). */
  peakDb() {
    this.analyser.getFloatTimeDomainData(this._buf);
    let peak = 0;
    for (const v of this._buf) peak = Math.max(peak, Math.abs(v));
    return 20 * Math.log10(peak);
  }

  /** Audio can only start from a click or key press: call this from one. */
  resume() {
    return this.ctx.state === "running" ? Promise.resolve() : this.ctx.resume();
  }

  /** What the browser says a note takes to reach the speakers: [buffer ms, output ms]. */
  latencyMs() {
    return [this.ctx.baseLatency || 0, this.ctx.outputLatency || 0].map((s) => Math.round(s * 1000 * 10) / 10);
  }

  get running() {
    return this.ctx.state === "running";
  }

  midi(track, bytes) {
    this.node.port.postMessage({ type: "midi", track, bytes: Array.from(bytes) });
  }

  gain(track, gain) {
    this.node.port.postMessage({ type: "gain", track, gain });
  }
}
