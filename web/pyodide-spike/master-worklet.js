// Pushpin's master bus on the audio thread: the chain master_bus.py runs on the Pi
// (Airwindows Pressure5 -> Inflamer, as LV2 in PipeWire), ported to
// JavaScript from the airwindows-lv2 C sources (github.com/hannesbraun/airwindows-lv2).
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

/** ClipOnly2 on one channel (Pressure5's last stage): rounds off what goes past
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

class MasterProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.nodes = { comp: new Pressure5(sampleRate), sat: new Inflamer() };
    this.port.onmessage = ({ data }) => {
      if (data.type !== "params") return;
      for (const [name, value] of Object.entries(data.params)) {
        const [node, symbol] = name.split(":");
        const params = this.nodes[node]?.p;
        if (params && symbol in params) params[symbol] = Math.min(Math.max(Number(value), 0), 1);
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
    this.nodes.comp.process(L, R, n);
    this.nodes.sat.process(L, R, n);
    return true;
  }
}

registerProcessor("pushpin-master", MasterProcessor);
