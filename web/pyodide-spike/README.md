# Pushpin's Python modes in the browser (Pyodide spike)

Pushpin's own `app.py` and every mode `init_modes()` creates, running unchanged
in a web page through [Pyodide](https://pyodide.org). The page acts as the
hardware:

- **Drawn Push:** pads, buttons, encoders and touchstrip. It reuses
  `../push2-spike/panel.js` on the website manual's own drawing
  (`docs/assets/push-drawing.js` and `push.css`); every LED shown is what
  Pushpin sent, in the manual's colours.
- **Real Push 2 (optional):** over Web MIDI and WebUSB, using
  `../push2-spike/push2-midi.js` and `../push2-spike/push2-display.js`.
- **The screen:** Pushpin records each frame with
  `user_interface/recording_context.py`, and `replay.js` draws it on a canvas
  instead of in Cairo.
- **Sound: mono2k.** `engines/m2k/m2k_wasm.c` is m2k-jack's engine compiled to
  WebAssembly, running in an AudioWorklet (`m2k-worklet.js`). Every track starts
  on mono2k. Each track's mono2k MIDI port (`Pushpin N m2k`) plays that track, and
  Pushpin's track faders (OSC `/vol_N`) set its volume. Click anywhere to start
  the audio, as browsers require.

Surge XT isn't here. Its OSC goes to the log (tick the box to see it), and is
answered the way Surge answers, so its device pages keep the values you set.

## Run it

```bash
engines/m2k/build.sh        # fetches and patches MONO2K (and builds the native m2k-jack)
engines/m2k/build_wasm.sh   # m2k.wasm; needs zig: brew install zig, or ZIG=/path/to/zig
cd web/pyodide-spike
npm install                 # Pyodide (and, after the first run, numpy) in node_modules/
python3 build.py            # bundles the app into dist/pushpin.zip, copies m2k.wasm to dist/
node run-node.mjs           # headless check: boots it, presses Play and Note, prints what happened
cd ../.. && python3 -m http.server 8413   # the repo root: the page uses docs/assets/
```

Then open <http://localhost:8413/web/pyodide-spike/>. `node run-node.mjs` has to run
once before the page works offline. It downloads numpy's wheel from the Pyodide
CDN into `node_modules/pyodide/`, and the page loads it from there.

Re-run `build.py` after changing any Python. It bundles the tracked files as they
are on disk.

## On the website

The site (GitHub Pages: `docs/` on `main`, at pushpin.kinga.dev) serves a copy of
this page at <https://pushpin.kinga.dev/demo/>, from `docs/demo/`. The copy isn't
rebuilt automatically, so republish it whenever the app or the page should change
on the site:

```bash
python3 web/pyodide-spike/publish.py   # runs build.py, then rewrites docs/demo/
python3 -m http.server 8411 -d docs    # check it as Pages serves it: localhost:8411/demo/
```

Then commit `docs/demo/`. It goes live once it reaches `main`. Edit the sources
here, never `docs/demo/`. The copy changes only paths: Pyodide is loaded from
jsDelivr at the version `package.json` pins, and the Push 2 modules go in
`push2/`. It's about 2.8 MB, mostly `m2k.wasm`.

## Checking every feature

`test/features.js` checks what each feature of the website manual should do, the
way the Pi does it, not only that nothing fails: the mode buttons, Play and its
MIDI clock, track and device selection, the encoders reaching the synth, the
device and engine menus, the keyboard (layout, octaves, velocity, Accent), the
sequencer (pitch, locks, gate length and ties, the timing page), clips, mutes,
the preset browser, Save to New and Rename. Some checks feed raw Push MIDI the
way the hardware sends it. In the page's console, after a click:

```js
const { features } = await import("./test/features.js");
await features();   // -> { passed: 28, failed: [] }
```

It changes and saves the demo's state; press **Forget saved state** afterwards.

## Saved state

Like the Pi, the demo keeps what Pushpin saves (sequences, the timing page, each
track's mono2k sounds and engine, presets, settings) across reloads. It stores
them in the browser's IndexedDB. `boot.mjs` mounts that at `/persist`, and
`pushpin_web.restore_saved()` puts the files back before the app starts. Every
3 seconds after input, and when the page closes, the page runs Pushpin's own
exit save, then `save_changes()` copies what changed. **Forget saved state**
clears it.

- **Survives closing the browser.** After the first save, the page asks the
  browser to keep the storage permanently (`navigator.storage.persist()`).
  Without that, a browser may clear it when the disk runs low. Safari clears a
  site's stored data after 7 days without a visit, whatever it is.
- **Only one tab saves.** A second tab still plays, but says its changes won't
  be saved, so two copies of Pushpin can't overwrite each other's work (Web Locks).
- **Not cookies.** A saved state is about 3.6 MB (20 KB compressed); a cookie
  holds 4 KB and is sent with every request to the site.

## Checking every control

`test/sweep-controls.js` presses every button, turns every encoder (by dragging and by
the wheel), hits pads and drags the touchstrip, through the drawn Push. It does this in
each mode a button leads to, then over a seeded random walk that also holds things
latched (Shift + pad, a step + an encoder, …). It reports the app's errors, grouped by
the line that raised them. In the page's console:

```js
const { sweep } = await import("./test/sweep-controls.js");
await sweep({ random: 2000, seed: 1 });   // -> { actions, errors: [] }
```

It found three bugs in Pushpin itself, which happen on the Pi too:

- **Releasing an encoder raised `AttributeError`.** `PyshaMode` had no
  `on_encoder_released`, so `app.py`'s loop over the modes failed at the first mode
  without one.
- **Changing track could leave the device selection past the new track's last
  device.** A Surge track's second page holds more devices than a mono2k track's.
  After that, every button press raised `IndexError` in `osc_mode.py`.
- **Add Device could raise `IndexError`.** The device menu kept the item it had
  highlighted the last time it was open, even when the slot now had fewer devices.

`test/features.js` found four more, also on the Pi:

- **The device menu's arrows compared button names with `is`.** They only matched
  because push2_python happens to hand over the very string objects of its
  constants. Names from anywhere else (the browser) never moved the highlight, so
  the machine couldn't be changed. They now use `==`. The browser's push2_python
  stand-in also hands over push2_python's own name objects, as the hardware does.
- **Accent didn't reach the track's synth.** It fixed the velocity only for the
  MIDI out's copy of the note, not for Surge's or mono2k's.
- **Saving a sequence took 64 ms.** It took about 8 ms per track on the page's
  thread: `json.dump` to a file is Python's slow encoder. Now it uses
  `json.dumps` and skips a clip that hasn't changed.
- **A mono2k sound changed just before stopping was lost.** The autosave runs only
  every 5 s, and the exit save didn't include the sounds. It does now.

## How it fits together

| Pi | Browser |
|---|---|
| `push2_python` (rtmidi, pyusb, threads) | `py/shims/push2_python`: same API; LED/palette bytes go to `pushpin_bridge.midi_send`. Input arrives through `Push2.trigger_action` |
| `display_process.py` (Cairo in a subprocess) | `pushpin_web.BrowserDisplayProcess`: recorded commands go to `replay.js` |
| `cairo` for `text_extents()` | `py/shims/cairo.py`: measures with the page's canvas, in the same CSS font `replay.js` draws with |
| `Scheduler`'s clock thread | `pushpin_web.BrowserScheduler`: no thread; `pump()` calls `Scheduler.run_due()` every 5 ms from asyncio |
| `python-osc` over UDP to `surge-xt-cli` | `py/shims/pythonosc`: in-page; answers on the out port as Surge would |
| `mido`/`isobar` MIDI ports to the synths | `py/shims/mido.py`, `py/shims/isobar`: messages go to `pushpin_bridge.synth_midi`; the page plays the mono2k ports' on m2k.wasm |
| `m2k-jack`, a JACK client | `m2k.wasm` in an AudioWorklet: the same C, with `wm_init`/`wm_midi`/`wm_render` in place of JACK's ports. Pushpin sees a placeholder at the binary's path, so it builds the mono2k voices |
| Pd volume node (OSC `/vol_N`) | per-track gains in `m2k.wasm` |
| JACK, PipeWire, Pd, `psutil`, `ratelimit` | empty or minimal stand-ins (`py/shims/`) |

`py/pushpin_web.py` builds `PyshaApp()` the way `app.py`'s `__main__` does,
minus the engines, PipeWire and USB. It then runs `PyshaApp.run_loop()` on
Pyodide's event loop. `boot.mjs` starts it, for both the page and the Node
harness.

## What this spike found

- **mono2k sounds the same as on the Pi.** `test/m2k-wasm.test.mjs` renders one
  script of notes and CCs through the native `m2k-jack --render` and through
  `m2k.wasm`. The two differ by at most 1 in 32767, which is rounding. A WebAssembly
  render runs far faster than real time: the whole test takes about 70 ms.

- **It runs.** All 16 modes build, with 8 tracks and 116 Surge device pages
  each. Start-up takes about 2.5 s after Pyodide has loaded.
- **Speed:** a frame costs about 1.9 ms: 0.8 ms for Pushpin to draw, the rest
  for the canvas replay. The app holds 30 fps.
- **The sequencer plays** on the real `Scheduler`, polled from asyncio: 48 ticks
  a beat at 120 bpm, and notes on all 8 tracks from the saved state.
- **Pyodide's ≤ 2 ms sleeps starve the loop.** In a browser, Pyodide runs a
  `sleep()` of 2 ms or less through its immediate queue (a `MessageChannel`). A
  task that sleeps that little re-queues itself at once and floods the queue. The
  frame rate fell to about 1 a second, and a 30 ms sleep never returned. Node
  uses `setImmediate` instead, so it doesn't happen there. The clock polls every
  5 ms for this reason.
- **`time.sleep()` blocks the page.** On the Pi, `init_surge_preset_state()`
  sleeps 0.2 s for every missing `surge_state` file, `menu_mode.py` 0.3 s, and the
  preset save path 0.5 s. In the browser each of those freezes the page. Here
  `surge_state/` is bundled, so start-up skips the first one. `state()["sleeps"]`
  counts any that run.
- **Font metrics differ slightly:** text is measured and drawn with the
  browser's font instead of Cairo's, so a label can sit a pixel or two off.

## Not done yet

- Python runs on the page's main thread. A Web Worker would keep a slow Python
  frame from delaying input and the display.
- MIDI reaches the worklet at the start of its next 128-frame block (up to
  about 3 ms late), not at the exact sample as on JACK.
- Surge XT. Its DSP could be built for WebAssembly too, but much more work: see
  the investigation.
- `m2k.wasm` is GPL-3.0-only, as `engines/m2k` is. Hosting it on a site means
  offering its source, which this repo does.
