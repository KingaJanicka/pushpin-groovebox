/* SPDX-License-Identifier: GPL-3.0-only */
/*
 * m2k.wasm: m2k-jack's engine (m2k_jack.c: the MONO2K core with pushpin's MIDI handling, per-track outputs
 * and the bus) for a web page's AudioWorklet. GPL-3.0-only, as m2k_jack.c, which it includes whole.
 *
 * Exports (all a block of frames at a time, on the audio thread):
 *   wm_init(rate)              set up as m2k-jack does with no options: every track on, machine 0's INIT sound
 *   wm_midi(track, b0, b1, b2, n)  one MIDI message for track 0-7, handled exactly as m2k-jack handles a
 *                              JACK MIDI event (n bytes, 1-3); it takes effect from the next frame rendered
 *   wm_set_gain(track, gain)   the track's volume (pushpin's volume node does this on the Pi)
 *   wm_render(frames)          renders up to wm_max_frames() frames: the eight tracks, each times its gain,
 *                              plus the bus's return, as interleaved stereo floats at wm_out()
 */
#define main m2k_jack_cli_main
#include "m2k_jack.c"
#undef main

#define WM_EXPORT(name) __attribute__((export_name(#name)))
#define WM_MAX_FRAMES 1024

static float wm_buf[2 * WM_MAX_FRAMES];
static float wm_gain[NT];
static double wm_rate = 48000.0;
static double wm_frames;

WM_EXPORT(wm_init) int wm_init(unsigned rate)
{
    if (rate < 8000 || rate > 384000) return 0;
    for (int t = 0; t < NT; t++) {
        pp_enabled[t] = 1;
        pp_nrpn_param[t] = -1;
        pp_nrpn_hi[t] = 127;
        pp_amp_note[t] = -1;
        wm_gain[t] = 1.0f;
    }
    pp_set_glide(20.0);                          /* m2k-jack's --glide-ms and --snap-ms defaults */
    pp_snap = (uint32_t)(10.0 * 0.001 * M2K_SR);
    pp_engine_init(-1);
    wm_rate = rate;
    wm_frames = 0;
    pp_resampler_init(rate);
    return 1;
}

WM_EXPORT(wm_midi) void wm_midi(int track, int b0, int b1, int b2, int n)
{
    const uint8_t m[3] = {(uint8_t)b0, (uint8_t)b1, (uint8_t)b2};
    pp_now = wm_frames / wm_rate;
    pp_handle_midi(track, m, (size_t)(n < 1 ? 1 : n > 3 ? 3 : n));
}

WM_EXPORT(wm_set_gain) void wm_set_gain(int track, float gain)
{
    if (track >= 0 && track < NT) wm_gain[track] = gain;
}

WM_EXPORT(wm_out) float *wm_out(void) { return wm_buf; }

WM_EXPORT(wm_max_frames) int wm_max_frames(void) { return WM_MAX_FRAMES; }

WM_EXPORT(wm_render) int wm_render(int frames)
{
    if (frames > WM_MAX_FRAMES) frames = WM_MAX_FRAMES;
    float o[NCH];
    for (int i = 0; i < frames; i++) {
        pp_out_frame(o);
        float l = o[2 * NT], r = o[2 * NT + 1];
        for (int t = 0; t < NT; t++) {
            l += o[2 * t] * wm_gain[t];
            r += o[2 * t + 1] * wm_gain[t];
        }
        wm_buf[2 * i] = l;
        wm_buf[2 * i + 1] = r;
    }
    wm_frames += frames;
    return frames;
}
