// The Push 2 display over WebUSB.
//
// Framing follows push2_python (push2_python/display.py), the code Pushpin
// drives the Push with today, and Ableton's spec
// (https://github.com/Ableton/push-interface, "Display Interface"):
//
//   * a 16-byte frame header, then the whole frame in one bulk transfer, both
//     on interface 0's OUT endpoint (interface 0 is vendor-specific, class
//     0xFF, so Chrome lets a page claim it);
//   * 160 lines of 960 pixels, each pixel 16-bit BGR565 sent low byte first
//     (bits: b4..b0 g5..g0 r4..r0, red in the low bits);
//   * each line padded with 128 filler bytes to 2048;
//   * every byte XORed with the repeating pattern E7 F3 E7 FF.
//
// Ableton warns that made-up headers or transfers could reflash the Push, so
// this file sends nothing but that header and full-size frames.
//
// The Push blanks its display if no frame arrives for about two seconds, so
// the caller keeps frames coming (see Push2Display.start()).

export const WIDTH = 960;
export const HEIGHT = 160;
export const LINE_BYTES = 2048; // 960 * 2 + 128 filler
export const FRAME_BYTES = LINE_BYTES * HEIGHT; // 327 680
export const VENDOR_ID = 0x2982;
export const PRODUCT_ID = 0x1967;
export const FRAME_HEADER = Uint8Array.of(
  0xff, 0xcc, 0xaa, 0x88, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
);
const XOR = [0xe7, 0xf3, 0xe7, 0xff];

/**
 * Encode 960x160 RGBA pixels (a canvas ImageData's data) as a ready-to-send
 * Push 2 frame. Alpha is ignored. Pass `out` to reuse a buffer.
 */
export function encodeFrame(rgba, out = new Uint8Array(FRAME_BYTES)) {
  if (rgba.length !== WIDTH * HEIGHT * 4) {
    throw new Error(`expected ${WIDTH}x${HEIGHT} RGBA, got ${rgba.length} bytes`);
  }
  let src = 0;
  for (let y = 0; y < HEIGHT; y++) {
    let dst = y * LINE_BYTES; // a multiple of 4, so the XOR phase restarts each line
    for (let x = 0; x < WIDTH; x++, src += 4, dst += 2) {
      const v = (rgba[src] >> 3) | ((rgba[src + 1] >> 2) << 5) | ((rgba[src + 2] >> 3) << 11);
      out[dst] = (v & 0xff) ^ XOR[dst & 3];
      out[dst + 1] = (v >> 8) ^ XOR[(dst + 1) & 3];
    }
    for (let end = (y + 1) * LINE_BYTES; dst < end; dst++) out[dst] = XOR[dst & 3];
  }
  return out;
}

export class Push2Display {
  constructor({ onStatus = () => {} } = {}) {
    this.device = null;
    this.endpoint = null;
    this.onStatus = onStatus;
    this.buffer = new Uint8Array(FRAME_BYTES);
    this.sending = false;
    this.stats = { frames: 0, errors: 0, lastMs: 0 };
    this._timer = null;
    if (navigator.usb) {
      navigator.usb.addEventListener("disconnect", (e) => {
        if (e.device === this.device) this._lost("Push 2 display unplugged");
      });
      navigator.usb.addEventListener("connect", (e) => {
        // A Push the page was allowed before: take it back without a prompt
        if (!this.device && isPush2(e.device)) this.open(e.device).catch(() => {});
      });
    }
  }

  static supported() {
    return !!navigator.usb;
  }

  /** Reconnect to a Push 2 this site was already allowed to use (no prompt). */
  async reconnect() {
    if (!navigator.usb) return false;
    const known = (await navigator.usb.getDevices()).find(isPush2);
    if (!known) return false;
    await this.open(known);
    return true;
  }

  /** Ask the user to pick the Push 2 (must run from a click). */
  async request() {
    const device = await navigator.usb.requestDevice({
      filters: [{ vendorId: VENDOR_ID, productId: PRODUCT_ID }],
    });
    await this.open(device);
  }

  async open(device) {
    await device.open();
    if (device.configuration === null) await device.selectConfiguration(1);
    const iface = device.configuration.interfaces.find((i) => i.interfaceNumber === 0);
    const alt = iface && (iface.alternate || iface.alternates[0]);
    const out = alt && alt.endpoints.find((e) => e.direction === "out" && e.type === "bulk");
    if (!out) throw new Error("Push 2 interface 0 has no bulk OUT endpoint");
    await device.claimInterface(0);
    this.device = device;
    this.endpoint = out.endpointNumber;
    this.onStatus(`display connected (interface 0, endpoint ${out.endpointNumber})`);
  }

  get connected() {
    return this.device !== null;
  }

  /** Send one frame: RGBA pixels from a 960x160 canvas. Skips if one is in flight. */
  async send(rgba) {
    if (!this.device || this.sending) return false;
    this.sending = true;
    const t0 = performance.now();
    try {
      encodeFrame(rgba, this.buffer);
      await this.device.transferOut(this.endpoint, FRAME_HEADER);
      const r = await this.device.transferOut(this.endpoint, this.buffer);
      if (r.status !== "ok" || r.bytesWritten !== FRAME_BYTES) {
        throw new Error(`transfer ${r.status}, ${r.bytesWritten}/${FRAME_BYTES} bytes`);
      }
      this.stats.frames++;
      this.stats.lastMs = performance.now() - t0;
      return true;
    } catch (e) {
      this.stats.errors++;
      this._lost(`display transfer failed: ${e.message}`);
      return false;
    } finally {
      this.sending = false;
    }
  }

  /** Keep frames coming from `getPixels()` (returns RGBA) at about `fps`. */
  start(getPixels, fps = 30) {
    this.stop();
    this._timer = setInterval(() => {
      if (this.device) this.send(getPixels());
    }, 1000 / fps);
  }

  stop() {
    clearInterval(this._timer);
    this._timer = null;
  }

  _lost(why) {
    const d = this.device;
    this.device = null;
    this.endpoint = null;
    this.onStatus(why);
    if (d && d.opened) d.close().catch(() => {});
  }
}

function isPush2(d) {
  return d.vendorId === VENDOR_ID && d.productId === PRODUCT_ID;
}
