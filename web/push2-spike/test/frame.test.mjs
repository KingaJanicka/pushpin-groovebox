// node --test web/push2-spike/test/frame.test.mjs
// Checks encodeFrame() byte-for-byte against push2_python's framing
// (golden-frame.sha256, written by make_golden.py).
import { test } from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { encodeFrame, WIDTH, HEIGHT, FRAME_BYTES } from "../push2-display.js";

function testPattern() {
  // Same pixels as test_pattern() in make_golden.py
  const rgba = new Uint8ClampedArray(WIDTH * HEIGHT * 4);
  for (let y = 0; y < HEIGHT; y++) {
    for (let x = 0; x < WIDTH; x++) {
      const i = (y * WIDTH + x) * 4;
      rgba[i] = (x * 7 + y * 3) % 256;
      rgba[i + 1] = (x * 3 + y * 11 + 17) % 256;
      rgba[i + 2] = (x ^ y) % 256;
      rgba[i + 3] = 255;
    }
  }
  return rgba;
}

test("encodeFrame matches push2_python byte for byte", () => {
  const [digest, size] = readFileSync(new URL("golden-frame.sha256", import.meta.url), "utf8").trim().split(/\s+/);
  const frame = encodeFrame(testPattern());
  assert.equal(frame.length, Number(size));
  assert.equal(createHash("sha256").update(frame).digest("hex"), digest);
});

test("a black frame is the bare XOR pattern", () => {
  const frame = encodeFrame(new Uint8ClampedArray(WIDTH * HEIGHT * 4));
  assert.equal(frame.length, FRAME_BYTES);
  assert.deepEqual([...frame.subarray(0, 8)], [0xe7, 0xf3, 0xe7, 0xff, 0xe7, 0xf3, 0xe7, 0xff]);
});

test("rejects the wrong size", () => {
  assert.throws(() => encodeFrame(new Uint8ClampedArray(10)));
});
