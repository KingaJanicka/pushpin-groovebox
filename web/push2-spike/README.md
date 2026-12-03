# Push 2 in the browser (spike)

Can a browser take the Pi's place as the thing the Push 2 plugs into? This
page drives a Push 2 straight from Chrome, with no Python and no drivers:

- `push2-display.js`: the 960x160 display over **WebUSB**. Same framing as
  push2_python, which Pushpin uses today; checked byte for byte by
  `test/frame.test.mjs`.
- `push2-midi.js`: pads, buttons, encoders, touchstrip, LEDs and the colour
  palette (sysex) over **Web MIDI**. Same names and numbering as push2_python,
  so Pushpin's button names work unchanged.
- `push2-map.js`: the button/encoder map, generated from push2_python's
  `push2_map` (Ableton's `Push2-map.json`).
- `panel.js`: the whole Push 2 on the page, drawn by the website manual's own
  `docs/assets/push-drawing.js` (styled by `push.css`): all 65 buttons, 11
  encoders, the touchstrip, pads and display. Its LEDs are decoded from the MIDI
  actually sent and shown in the manual's colours, so the page, the manual and
  the hardware match. With no Push plugged in, it fakes input: click, drag or
  scroll an encoder, drag the strip, right-click to hold.
- `app.js` / `index.html`: a demo that echoes everything you do onto the Push's
  own screen and LEDs.

No sound: this spike covers the controller only.

## Run it

```bash
python3 -m http.server 8412   # from the repo root: the page uses docs/assets/
```

Open <http://localhost:8412/web/push2-spike/> in **Chrome or Edge** (WebUSB and Web MIDI need
`localhost` or https). Quit Live and Pushpin first: only one program can claim
the display. Then:

1. **Connect MIDI**: allow MIDI with sysex. The page picks the Push's Live port.
   You can change it in the dropdowns.
2. **Connect display**: pick "Ableton Push 2" in Chrome's device chooser. After
   that the page reconnects on its own when you reload or replug.

## What to check on the hardware

- [ ] The screen shows the crimson header and eight knobs, at 30 fps (the
      counter next to the button), with no tearing or wrong colours.
- [ ] Track encoders 1-8 turn the knobs and fill the pad meters; touching one
      highlights its label.
- [ ] Pads light crimson while held (palette entry 4, redefined by sysex).
- [ ] Every button is dimly lit (the upper row in its column's colour) and lights
      white while held; its name shows on the screen.
- [ ] Play makes a playhead run across the top row; the Play button pulses.
- [ ] The touchstrip moves the bar at the bottom right.
- [ ] Unplug and replug the Push: the display comes back without a prompt.
- [ ] Leave it running for a while: no stalls and no transfer errors.

## Platform notes

- **macOS**: should work as is. The display is interface 0, which is
  vendor-specific (class 0xFF), so no system driver holds it.
- **Linux, Chromebook dev mode**: give the browser access to the device:
  `SUBSYSTEM=="usb", ATTR{idVendor}=="2982", ATTR{idProduct}=="1967", MODE="0666"`
  in `/etc/udev/rules.d/50-push2.rules`.
- **Windows**: WebUSB needs the WinUSB driver on interface 0. Ableton's Push 2
  display driver may or may not be WinUSB. Untested.
- **Android Chrome** has both APIs. Use a powered USB-C hub. Untested.
- **Safari** has neither API. **Firefox** has Web MIDI but no WebUSB, so it gets
  no display.
- Chrome slows timers in hidden tabs. The Push blanks its screen after ~2 s
  without a frame, so keep the page in front (a kiosk window does).

## Tests

```bash
node --test web/push2-spike/test/frame.test.mjs
```

`test/make_golden.py` regenerates `golden-frame.sha256` from push2_python's own
`prepare_frame`. Run it with the `pushpin` virtualenv.
