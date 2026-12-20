// Pushpin's master bus on the audio thread: the chain master_bus.py runs on the Pi
// (Airwindows Pressure5 -> one of five saturations -> EQ -> ClipOnly2, in
// PipeWire). The Airwindows plugins are ported to JavaScript from the airwindows-lv2
// C sources (github.com/hannesbraun/airwindows-lv2); the rest is PipeWire's builtins.
//
// Airwindows plugins: Copyright (c) Chris Johnson (airwindows.com), MIT license.
// LV2 port: Hannes Braun, MIT license. Ported to JavaScript for Pushpin.
//
// Left out from the C: Airwindows' 32-bit floating-point dither and its
// denormal guard (JavaScript computes in 64-bit and Web Audio's output is float).
//
// The page sends {type: "params", params: {"comp:pressure": 0.25, ...}}: the same
// "<node>:<LV2 symbol>" names as the Pi's filter-chain controls.

// Airwindows' gain tables are powers of two: index n is 2^-n, and 17 or more is silence
const bitsGain = (bits) => (bits >= 17 ? 0 : 2 ** -bits);
const clampBits = (bits) => Math.min(Math.max(bits, -2), 17);

/** ClipOnly2 on one channel (Pressure5's last stage, and the bus's): rounds off what goes past
 * 0.955 (about -0.4 dBFS), delaying by one 44.1k sample (spacing samples) to do it. */
class ClipOnly2Channel {
  constructor(spacing) {
    this.spacing = spacing;
    this.last = 0;
    this.intermediate = new Float64Array(17);
    this.wasPos = false;
    this.wasNeg = false;
  }

  process(x) {
    if (x > 4) x = 4;
    if (x < -4) x = -4;
    if (this.wasPos) {
      if (x < this.last) this.last = 0.7058208 + x * 0.2609148;
      else this.last = 0.2491717 + this.last * 0.7390851;
    }
    this.wasPos = false;
    if (x > 0.9549925859) {
      this.wasPos = true;
      x = 0.7058208 + this.last * 0.2609148;
    }
    if (this.wasNeg) {
      if (x > this.last) this.last = -0.7058208 + x * 0.2609148;
      else this.last = -0.2491717 + this.last * 0.7390851;
    }
    this.wasNeg = false;
    if (x < -0.9549925859) {
      this.wasNeg = true;
      x = -0.7058208 + this.last * 0.2609148;
    }
    const s = this.spacing;
    const im = this.intermediate;
    im[s] = x;
    x = this.last;
    for (let i = s; i > 0; i--) im[i - 1] = im[i];
    this.last = im[0];
    return x;
  }
}

/** Airwindows' fixed biquad lowpass at 24 kHz (only active above 48 kHz). */
class Ultrasonic {
  constructor(sr) {
    this.freq = 24000 / sr;
    const reso = 0.7071;
    const K = Math.tan(Math.PI * this.freq);
    const norm = 1 / (1 + K / reso + K * K);
    this.a0 = K * K * norm;
    this.a1 = 2 * this.a0;
    this.a2 = this.a0;
    this.b1 = 2 * (K * K - 1) * norm;
    this.b2 = (1 - K / reso + K * K) * norm;
    this.sL1 = this.sL2 = this.sR1 = this.sR2 = 0;
  }

  get active() {
    return this.freq < 0.4999;
  }

  left(x) {
    const t = x * this.a0 + this.sL1;
    this.sL1 = x * this.a1 - t * this.b1 + this.sL2;
    this.sL2 = x * this.a2 - t * this.b2;
    return t;
  }

  right(x) {
    const t = x * this.a0 + this.sR1;
    this.sR1 = x * this.a1 - t * this.b1 + this.sR2;
    this.sR2 = x * this.a2 - t * this.b2;
    return t;
  }
}

/** Pressure5: Airwindows' vari-mu bus compressor, ending in its own ClipOnly2. */
class Pressure5 {
  constructor(sr) {
    this.sr = sr;
    this.overallscale = sr / 44100;
    const spacing = Math.min(Math.max(Math.floor(this.overallscale), 1), 16);
    this.p = { pressure: 0, speed: 0.25, mewiness: 1, pawclaw: 0.5, output: 0.5, drywet: 1 };
    this.muSpeedA = 10000;
    this.muSpeedB = 10000;
    this.muCoefficientA = 1;
    this.muCoefficientB = 1;
    this.muVary = 1;
    this.flip = false;
    this.fixA = new Ultrasonic(sr);
    this.fixB = new Ultrasonic(sr);
    this.clipL = new ClipOnly2Channel(spacing);
    this.clipR = new ClipOnly2Channel(spacing);
    this.slewMax = 0;
  }

  process(L, R, n) {
    const p = this.p;
    const threshold = 1 - p.pressure * 0.95;
    const muMakeupGain = 1 / threshold;
    let release = Math.pow(1.28 - p.speed, 5) * 32768;
    let fastest = Math.sqrt(release);
    release /= this.overallscale;
    fastest /= this.overallscale;
    const mewinessRef = p.mewiness;
    const pawsClaws = -(p.pawclaw - 0.5) * 1.618033988749894848204586;
    const outputGain = Math.pow(p.output * 2, 2);
    const wet = p.drywet;

    for (let i = 0; i < n; i++) {
      let l = L[i];
      let r = R[i];
      const dryL = l;
      const dryR = r;
      l *= muMakeupGain;
      r *= muMakeupGain;
      if (this.fixA.active) {
        l = this.fixA.left(l);
        r = this.fixA.right(r);
      }
      const inputSense = Math.max(Math.abs(l), Math.abs(r));

      let mewiness = Math.sin(mewinessRef + this.slewMax * pawsClaws);
      let positivemu = true;
      if (mewiness < 0) {
        positivemu = false;
        mewiness = -mewiness;
      }

      // Two coefficients, alternate samples (Airwindows' "flip")
      let speed = this.flip ? this.muSpeedA : this.muSpeedB;
      let coeff = this.flip ? this.muCoefficientA : this.muCoefficientB;
      if (inputSense > threshold) {
        this.muVary = threshold / inputSense;
        const muAttack = Math.sqrt(Math.abs(speed));
        coeff = coeff * (muAttack - 1);
        coeff += this.muVary < threshold ? threshold : this.muVary;
        coeff /= muAttack;
      } else {
        coeff = coeff * (speed * speed - 1);
        coeff += 1;
        coeff /= speed * speed;
      }
      const muNewSpeed = speed * (speed - 1) + Math.abs(inputSense * release) + fastest;
      speed = muNewSpeed / speed;
      if (this.flip) {
        this.muSpeedA = speed;
        this.muCoefficientA = coeff;
      } else {
        this.muSpeedB = speed;
        this.muCoefficientB = coeff;
      }

      let coefficient = positivemu ? coeff * coeff : Math.sqrt(coeff);
      coefficient = coefficient * mewiness + coeff * (1 - mewiness);
      l *= coefficient;
      r *= coefficient;
      if (outputGain !== 1) {
        l *= outputGain;
        r *= outputGain;
      }
      this.flip = !this.flip;

      if (this.fixB.active) {
        l = this.fixB.left(l);
        r = this.fixB.right(r);
      }
      if (wet !== 1) {
        l = l * wet + dryL * (1 - wet);
        r = r * wet + dryR * (1 - wet);
      }
      this.slewMax = Math.max(Math.abs(l - this.clipL.last), Math.abs(r - this.clipR.last));
      L[i] = this.clipL.process(l);
      R[i] = this.clipR.process(r);
    }
  }
}

/** Inflamer: Airwindows' take on the Oxford Inflator's waveshapers. */
class Inflamer {
  constructor() {
    this.p = { drive: 0.5, curve: 0.5, effect: 1 };
  }

  process(L, R, n) {
    const p = this.p;
    // Input trim
    const gainControl = p.drive * 0.5 + 0.05;
    let gainBits = 20;
    if (gainControl > 0) gainBits = Math.floor(1 / gainControl) - 2;
    const gain = bitsGain(clampBits(gainBits));
    // The curve: how much of the "+" shape (second harmonic) against the "-" one
    const panControl = p.curve * 2 - 1;
    const panAttenuation = 1 - Math.abs(panControl);
    let panBits = 20;
    if (panAttenuation > 0) panBits = Math.floor(1 / panAttenuation);
    let bitshiftL = 1;
    let bitshiftR = 1;
    if (panControl > 0.25) bitshiftL += panBits;
    if (panControl < -0.25) bitshiftR += panBits;
    const negacurve = bitsGain(clampBits(bitshiftL));
    const curve = bitsGain(clampBits(bitshiftR));
    const effectOut = p.effect;

    const shape = (x) => {
      const dry = x;
      x *= gain;
      const x2 = x * x;
      const plus = x * 2 - x2; // +50: very much just second harmonic
      const minus = x + x2 * x * 0.25 - (x2 + x2 * x2) * 0.0625; // -50
      x = plus * curve + minus * negacurve;
      return x * effectOut + dry * (1 - effectOut);
    };
    for (let i = 0; i < n; i++) {
      L[i] = shape(L[i]);
      R[i] = shape(R[i]);
    }
  }
}

// The other saturations, one channel each. The level into them (the drive) and out
// of them is set around them (master_bus.py's pre* and drive* nodes).

/** TapeHack: a sine-shaped soft clip. */
class TapeHack {
  process(x) {
    x = Math.min(Math.max(x, -2.305929007734908), 2.305929007734908);
    const x2 = x * x;
    let e = x * x2;
    x -= e / 6;
    x += (e *= x2) / 69;
    x -= (e *= x2) / 2530.08;
    x += (e *= x2) / 224985.6;
    x -= (e *= x2) / 9979200;
    return x * 0.9239;
  }
}

/** Mackity: an overdriven mixing desk, a hard clip between two lowpass filters. */
class Mackity {
  constructor(sr) {
    const scale = sr / 44100;
    this.hpA = 0.001860867 / scale;
    this.hpB = 0.000287496 / scale;
    this.iirA = this.iirB = 0;
    const lowpass = (reso) => {
      const K = Math.tan((Math.PI * 19160) / sr);
      const norm = 1 / (1 + K / reso + K * K);
      return { a: K * K * norm, b1: 2 * (K * K - 1) * norm, b2: (1 - K / reso + K * K) * norm, x1: 0, x2: 0, y1: 0, y2: 0 };
    };
    this.A = lowpass(0.431684981684982);
    this.B = lowpass(1.1582298);
  }

  static filter(f, x) {
    const y = f.a * (x + 2 * f.x1 + f.x2) - f.b1 * f.y1 - f.b2 * f.y2;
    f.x2 = f.x1;
    f.x1 = x;
    f.y2 = f.y1;
    f.y1 = y;
    return y;
  }

  process(x) {
    this.iirA = this.iirA * (1 - this.hpA) + x * this.hpA;
    x = Math.min(Math.max(Mackity.filter(this.A, x - this.iirA), -1), 1);
    x = Mackity.filter(this.B, x - x ** 5 * 0.1768);
    this.iirB = this.iirB * (1 - this.hpB) + x * this.hpB;
    return x - this.iirB;
  }
}

/** Drive: a hard clip, then the same cubic shape over and over. */
class Drive {
  process(x, { drive }) {
    x = Math.min(Math.max(x, -1), 1);
    let left = (drive / 50) ** 2;
    for (; left > 0.6; left -= 0.6) x = x * (1 - x * x * 0.36) * 1.6;
    return x * (1 - x * x * left * left) * (1 + left);
  }
}

/** Fracture: a sine that folds the wave back on itself. */
class Fracture {
  process(x, { fracture }) {
    const top = fracture * Math.PI;
    const y = Math.sin(Math.min(Math.abs(x) * top, top));
    return x > 0 ? y : -y;
  }
}

/** EQ: three bands split by simple filters, each turned up through a sine's curve
 * (so a boost also saturates) or down through a cosine's. Left out: its highpass,
 * lowpass and output, which the bus doesn't use. One channel. */
class EQ {
  constructor(sr) {
    this.sr = sr;
    this.x1 = 0;
    this.triplet = new Float64Array(3);
    this.high3 = new Float64Array(3);
    this.low3 = new Float64Array(3);
    this.high2 = new Float64Array(2);
    this.low2 = new Float64Array(2);
    this.high = this.low = 0;
    this.at = 0;
    this.flip = 0;
  }

  static band(x, density) {
    const out = Math.abs(density);
    x *= density + 1;
    let y = Math.min(Math.abs(x) * 1.57079633, 1.57079633);
    y = density > 0 ? Math.sin(y) : 1 - Math.cos(y);
    return x * (1 - out) + (x > 0 ? y : -y) * out;
  }

  process(x, n, p) {
    if (p.treble === 0 && p.mid === 0 && p.bass === 0) return;
    const density = (db) => 10 ** (db / 40) - 1;
    const treble = density(p.treble);
    const mid = density(p.mid);
    const bass = density(p.bass);
    const a = (p.trebFrq * 1000) / this.sr;
    const b = (p.bassFrq * 10) / this.sr;
    for (let i = 0; i < n; i++) {
      const input = x[i];
      const k = this.at;
      const step = this.x1 - input;
      this.x1 = input;
      this.triplet[k] += step;
      this.triplet[(k + 2) % 3] -= step;
      const extra = this.triplet[k] * -treble;
      for (let j = 0; j < 3; j++) this.triplet[j] /= 2;
      this.high3[k] += (input - this.high3[k]) * a;
      this.low3[k] += (input - this.low3[k]) * b;
      let high = input - this.high3[k] + extra;
      const f = this.flip;
      this.high2[f] += (high - this.high2[f]) * a;
      high -= this.high2[f];
      this.low2[f] += (this.low3[k] - this.low2[f]) * b;
      this.high += (high - this.high) * a;
      high -= this.high;
      this.low += (this.low2[f] - this.low) * b;
      x[i] = EQ.band(input - this.low - high, mid) + EQ.band(high, treble) + EQ.band(this.low, bass);
      this.at = (k + 1) % 3;
      this.flip = 1 - f;
    }
  }
}

const SHAPERS = { tape: TapeHack, desk: Mackity, crunch: Drive, fold: Fracture };

class MasterProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    const spacing = Math.min(Math.max(Math.floor(sampleRate / 44100), 1), 16);
    this.comp = new Pressure5(sampleRate);
    this.sat = new Inflamer();
    this.shapers = Object.entries(SHAPERS).map(([name, Shaper]) => ({ name, at: [new Shaper(sampleRate), new Shaper(sampleRate)] }));
    // PipeWire's builtins are mono, so one a channel; both get the same settings,
    // which are kept here under their left one's name
    this.eqs = [new EQ(sampleRate), new EQ(sampleRate)];
    this.clips = [new ClipOnly2Channel(spacing), new ClipOnly2Channel(spacing)];
    this.params = {
      comp: this.comp.p, sat: this.sat.p, crunch: { drive: 50 }, fold: { fracture: 2.5 }, preL: { Mult: 1 },
      driveL: { "Gain 1": 1, "Gain 2": 0, "Gain 3": 0, "Gain 4": 0, "Gain 5": 0, "Gain 6": 0 },
      eq: { bass: 0, mid: 0, treble: 0, bassFrq: 281.2, trebFrq: 3.4 },
    };
    this.satOut = [new Float32Array(128), new Float32Array(128)];
    this.port.onmessage = ({ data }) => {
      if (data.type !== "params") return;
      for (const [name, value] of Object.entries(data.params)) {
        const [node, symbol] = name.split(":");
        const params = this.params[node];
        if (params && symbol in params && Number.isFinite(Number(value))) params[symbol] = Number(value);
      }
    };
  }

  process(inputs, outputs) {
    const input = inputs[0];
    const [L, R] = outputs[0];
    const n = L.length;
    if (!input || input.length === 0) {
      L.fill(0);
      R.fill(0);
    } else {
      L.set(input[0]);
      R.set(input[1] || input[0]);
    }
    this.comp.process(L, R, n);

    // Every saturation beside the dry signal, as driveL / driveR mix them
    const mix = this.params.driveL;
    if (this.satOut[0].length !== n) this.satOut = [new Float32Array(n), new Float32Array(n)];
    const inflate = mix["Gain 2"];
    if (inflate !== 0) {
      this.satOut[0].set(L);
      this.satOut[1].set(R);
      this.sat.process(this.satOut[0], this.satOut[1], n);
    }
    const on = this.shapers.map(({ name, at }, i) => ({ at, p: this.params[name], gain: mix[`Gain ${i + 3}`] })).filter((s) => s.gain !== 0);
    const pre = this.params.preL.Mult;
    [L, R].forEach((x, channel) => {
      for (let i = 0; i < n; i++) {
        let y = x[i] * mix["Gain 1"];
        if (inflate !== 0) y += this.satOut[channel][i] * inflate;
        for (const s of on) y += s.at[channel].process(x[i] * pre, s.p) * s.gain;
        x[i] = y;
      }
      this.eqs[channel].process(x, n, this.params.eq);
      for (let i = 0; i < n; i++) x[i] = this.clips[channel].process(x[i]);
    });
    return true;
  }
}

registerProcessor("pushpin-master", MasterProcessor);
