/* SPDX-License-Identifier: GPL-3.0-only */
/*
 * m2k-jack: the MONO2K synth core (https://github.com/InigoHernandez/mono2k) as an
 * eight-track JACK synth for pushpin. One process serves every pushpin track:
 * pushpin track n plays MONO2K track n.
 *
 * This file is GPL-3.0-only because it compiles the GPL-3.0-only MONO2K core
 * into itself. It is a separate program that pushpin talks to over MIDI only, so
 * pushpin (MIT) never links against it.
 *
 * Ports (client NAME, default "M2K"):
 *   trackN_midi      MIDI in for track N (1-8); the channel is ignored
 *   trackN_L/_R      track N's own sound: its machine, chain (AMP, FILT, FX, DSTR) and its delay
 *   fx_L / fx_R      the shared bus: the reverb the tracks send to (VERB), then tape, crunch and
 *                    drive on that return. The tracks themselves don't go through the bus.
 * A track's out is its share of MONO2K's own mix: the outs and the return add up to what the stock
 * core plays, as long as the bus's tape, crunch and drive are off (they work on the whole mix there).
 *
 * MIDI, per track:
 *   Notes        note on / note off. Velocity is MONO2K's accent: over 100 the note plays accented (VOL
 *                raised by the pattern's ACNT, 60: about +3.3 dB), any other at the same level (pushpin's
 *                addition: the core's MIDI path plays every note at 100, its sequencer an accent at 127).
 *                A note on while the track's last note is still held (pushpin's Tie, a legato pad) is
 *                MONO2K's slide: the pitch glides to it (at PORT; PORT 0, a quick fixed glide), the amp,
 *                the filter's envelope and the LFOs go on. The slid-from note's note-off is then ignored;
 *                the same note again, held over itself, is a tie: the note goes on (pushpin's addition)
 *                A note off is MONO2K's own sequencer's gate end, not a key let go: AMP HOLD and DECAY play
 *                out their time after it (pushpin's addition: the core's MIDI path cuts them to RELEASE).
 *                HOLD INF and DECAY 127 still end with it; all notes off (CC 120/123) still cuts the note
 *   CC 3         mute (0 = heard)
 *   CC 7         level
 *   CC 48-55     SYN A-H (the machine's own page)
 *   CC 56-63     AMP: ATK HOLD DEC REL DIST VOL PAN PORT
 *   CC 72-79     FILT: BASE WDTH HPQ LPQ FATK FDEC BOF WOF
 *   CC 80-87     FX: EQF EQG SRR DTIM DSND DFB DBAS DWID
 *   CC 88/104/112 + 0..7  LFO 1/2/3: TRCK DEST WAVE TRIG MULT SPD PHAS DPTH
 *   pushpin's own additions:
 *   CC 9         track on (64-127) / off (0-63): an off track ignores notes and falls silent, so a
 *                pushpin track playing Surge can stay connected
 *   CC 14        machine (its number from --list-machines); loads the machine's INIT sound
 *   CC 16-20     DSTR: BITS FOLD XOR, reverb send (VERB), track pitch (PTCH)
 *   CC 120, 123  all sound off / all notes off
 *   NRPN 0:<cc>  (CC 99 = 0, CC 98 = the parameter's CC number, then CC 6 = value, CC 38 = fine): the same
 *                parameter at 14 bits. The core keeps 1/256 of a step, so 7 of those bits reach the sound.
 *   LFO TRCK     (CC 88/104/112, or NRPN): 0 = the track's own, 1-8 = track 1-8 (pushpin's encoding;
 *                MONO2K's own reaches tracks 7-8 only past 127). The arp's MODE is always OFF: pushpin
 *                sequences, and MONO2K's arp would run on its own clock.
 *   NRPN 1:<p>   (CC 99 = 1, CC 98 = MONO2K's parameter number p, 0-70): any track parameter, the ones no CC
 *                reaches too (the MOD effect, the wave bank, the arp, gate). pushpin saves and restores whole
 *                sounds with it.
 *   NRPN 1:71-80 pushpin's own track parameters past MONO2K's, the Monomachine's ASSIGN > VEL and KEY:
 *                71-74 VEL, 75-78 KEY: two rows each of a DEST (the parameter's number + 1, 0 off, as an LFO's
 *                DEST) and an ADD (bipolar about 64). A note adds (ADD - 64) x s / 127 steps to DEST, s its
 *                velocity (VEL) or its note number (KEY), from its note-on to the next. 79, 80: KEY's HPF and
 *                LPF, the high-pass and low-pass following the note (64-127, as MONO2K's always do) or sitting
 *                where BASE and WDTH put them, in Hz (0-63). A machine's INIT turns the rows and the tracking off.
 *   NRPN 1:81-83 the FEEDBACK page: FDBK, the track's own out (after its chain and its delay) back into its chain
 *                before DIST, a sample later, bipolar about 64 (below: inverted), and that feedback's EQ, EQF and
 *                EQG as FX's at half its depth in dB (64 flat). A machine's INIT turns it off.
 *   NRPN 1:84    FX-FM's CARRIER (patches/0005): 0-63 the carrier on the track's own note, 64-127 on the track
 *                before's pitch (its note, glide and PTCH), so the track's PTCH is its interval to the modulator. A
 *                machine's INIT sets it to the track's own note.
 *   NRPN 1:85-86 the FEEDBACK page, where FDBK's feedback is taken from and where it goes: 85 SOURCE, a quarter of
 *                0-127 each: after the machine (OSC), after the filters (FILT), after the amp (AMP), or the track's
 *                whole out, its delay too (OUT, the INIT's); 86 DEST, 0 back into the chain before DIST (AMP IN, the
 *                INIT's), else the number + 1 of a parameter (as an LFO's DEST), which each sample of the tap moves
 *                at the next, 64 steps at full scale and gain 1 (patches/0006 adds the FILT and AMP taps).
 *   NRPN 1:88    the feedback's EQ: 64-127 on (the INIT's), 0-63 off (EQF and EQG kept, unheard).
 *   NRPN 1:87    the feedback's TRACK, the track it's taken from (SOURCE is where on it), in pushpin's TRCK encoding:
 *                0 the track's own (the INIT's), 1-8 track 1-8. DEST 72 (one past the parameters): OSC FM, phase
 *                modulation of the machine's oscillators by the feedback, a sample at a time (patches/0007's
 *                m2k_phase_add): 9.4 rad from a full-scale tap at FDBK's gain 1, 19 rad at its top. DEST is still this track's AMP IN or parameter, so a
 *                track's FEEDBACK page says what comes into it. Every route comes back one sample later: the tracks
 *                a feedback joins render a sample at a time, in step (patches/0007: the core renders any slice of a
 *                block). --sample-step renders every track that way, which with no feedback sounds as whole blocks
 *                do, to the bit (a check), but for FX-DYN's compressor, which then hears the block before.
 *   NRPN 2:<p>   pushpin's MNM Reverb pages: the one reverb every track sends to, so the same on any track's port.
 *                0 DECAY (MONO2K's DCAY; 0 off), 1 DAMPING (DAMP), 2 SIZE, 3 PRE-DELAY, 4 LOW CUT, 5 MODULATION,
 *                6 SHIMMER, 7 RETURN, 8 WIDTH, 9 DUCK, 10 CRUNCH (ADPC), 11 FREEZE (64-127 on), 12 the master
 *                volume's gain. As they start, the return is what it was before there were any, to the bit.
 *   Clock (on any track's port; the first port it comes on, if several send it) sets the tempo
 *                MONO2K times its LFOs, delays and HOLD by: its sequencer stays stopped, pushpin
 *                sequences. Start / Continue put the LFOs on FREE back to their PHAS, so they line
 *                up with pushpin's first step. Stop and other system messages are dropped.
 *
 * The core runs at 44.1 kHz; the outputs are resampled (linear) to the JACK rate.
 *
 * Parameters glide to a new value over --glide-ms (one pole, default 20 ms), at the core's 1/256 of a step
 * (a patch adds trk_t.fine to the core's P8()), so a knob turned through MONO2K's 1/8-octave filter steps
 * sweeps instead of stepping. A change that lands within --snap-ms (default 10 ms) of a note-on on its
 * track, as pushpin's p-locks do, is set at once. Choices (waves, modes, LFO destinations) always snap.
 *
 * Usage:
 *   m2k-jack [--name NAME] [--machine N] [--midi-connect TRACK=SUBSTR ...] [--enable LIST]
 *            [--no-audio-connect] [--glide-ms MS] [--snap-ms MS]
 *   m2k-jack --render OUT.wav [--rate HZ] [--seconds S] [--machine N] [--script FILE]
 *            [--stems PREFIX] [--stock] [--trace-param P] [--sample-step]
 *   m2k-jack --list-machines
 *   m2k-jack --describe          every machine's parameters and INIT sound as JSON
 *                                (engines/m2k/gen_definitions.py builds pushpin's pages from it)
 *
 * --enable takes track numbers ("1,3,8") or "none"; without it every track is on.
 * --render plays a short phrase (or the --script: lines "seconds status d1 d2", decimal; the
 * channel picks the track) through the same MIDI handling and resampler, and writes the tracks and
 * the return summed as a 16-bit WAV; --stems also writes PREFIX_t1.wav ... PREFIX_t8.wav and
 * PREFIX_fx.wav. --stock renders with the core's own m2k_render instead (its mix), to compare.
 * It needs no JACK, so it is what CI and macOS use.
 */
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <math.h>

/* the core's modulation queue: three LFOs a track, pushpin's velocity and key rows (PP_ROWS, below) and the feedback
 * when it goes to a parameter */
#define M2K_MODQ_PER_TRACK 8
#include "m2k_core.c"

#ifdef M2K_WITH_JACK
#include <jack/jack.h>
#include <jack/midiport.h>
#endif

_Static_assert(M2K_TRACKS == 8, "m2k-jack is built with -DM2K_TRACKS=8: a track for each of pushpin's");

#define NT M2K_TRACKS
#define NCH (2 * NT + 2)                 /* the tracks' pairs, then the return's */
#define CC_MACHINE 14
#define CC_ENABLE 9
/* the Monomachine's trig types (MONO2K's ST_NOAMP / ST_NOFLT / ST_NOLFO), a note at a time: 64-127 on one of these
 * keeps the next notes from restarting the amp, the filter's envelope or the LFOs, 0-63 lets them again. pushpin
 * p-locks them on a step and lets go after it, as MONO2K's own sequencer keeps them in its steps */
#define CC_TRIG_AMP 21
#define CC_TRIG_FLT 22
#define CC_TRIG_LFO 23

/* every CC that sets a track parameter: the Monomachine's map, then pushpin's additions */
typedef struct { uint8_t cc, param; const char *page; } pp_ccmap_t;
static const pp_ccmap_t PP_CC[] = {
#define PP_ROW(cc0, p0, pg) {cc0, p0, pg}, {cc0 + 1, p0 + 1, pg}, {cc0 + 2, p0 + 2, pg}, {cc0 + 3, p0 + 3, pg}, \
                            {cc0 + 4, p0 + 4, pg}, {cc0 + 5, p0 + 5, pg}, {cc0 + 6, p0 + 6, pg}, {cc0 + 7, p0 + 7, pg}
    PP_ROW(48, P_SYN, "SYN"), PP_ROW(56, P_ATK, "AMP"), PP_ROW(72, P_BASE, "FILT"), PP_ROW(80, P_EQF, "FX"),
    PP_ROW(88, P_LFO, "LFO1"), PP_ROW(104, P_LFO + 8, "LFO2"), PP_ROW(112, P_LFO + 16, "LFO3"),
#undef PP_ROW
    {16, P_BITS, "DSTR"}, {17, P_FOLD, "DSTR"}, {18, P_XOR, "DSTR"}, {19, P_SPU, "DSTR"}, {20, P_PTCH, "DSTR"},
    {7, P_LEVL, "DSTR"},
};
#define PP_NCC ((int)(sizeof PP_CC / sizeof PP_CC[0]))

/* pushpin's own track parameters, numbered on past MONO2K's (NRPN 1:<p>, saved with a sound), the
 * Monomachine's ASSIGN page: velocity's and the key's modulations, two rows each of a DEST and an ADD, then
 * KEY's HPF and LPF, whether each filter follows the note (MONO2K's always do) */
enum { X_VDST1 = P_COUNT, X_VADD1, X_VDST2, X_VADD2,
       X_KDST1, X_KADD1, X_KDST2, X_KADD2, X_KHPF, X_KLPF,
       X_FDBK, X_FEQF, X_FEQG, X_FMC, X_FSRC, X_FDST, X_FTRK, X_FEQON, X_END };
#define X_COUNT (X_END - P_COUNT)
#define PP_PARAMS X_END                      /* every parameter pushpin can set: MONO2K's and its own */
#define FB_DEST_FM (P_COUNT + 1)             /* the feedback's DEST past the parameters: the oscillator's frequency */
#define PP_ROWS 4                            /* VEL 1, VEL 2, KEY 1, KEY 2: each a DEST, its ADD the one after */
static const uint8_t PP_ROW_DST[PP_ROWS] = {X_VDST1, X_VDST2, X_KDST1, X_KDST2};
_Static_assert(M2K_MODQ_PER_TRACK >= 3 + PP_ROWS + 1, "room in the core's modulation queue for every source");
enum { XK_DEST, XK_ADD, XK_SWITCH, XK_CHOICE, XK_TRACK };
static const uint8_t PP_X_KIND[X_COUNT] = {XK_DEST, XK_ADD, XK_DEST, XK_ADD, XK_DEST, XK_ADD, XK_DEST, XK_ADD,
                                           XK_SWITCH, XK_SWITCH, XK_ADD, XK_ADD, XK_ADD, XK_SWITCH,
                                           XK_CHOICE, XK_DEST, XK_TRACK, XK_SWITCH};
static const char *const PP_X_LABEL[X_COUNT] = {"DEST", "ADD", "DEST", "ADD", "DEST", "ADD", "DEST", "ADD",
                                                "HPF", "LPF", "FDBK", "FEQF", "FEQG", "CARR", "FSRC", "FDST", "FTRK", "FEQ"};
static const char *const PP_X_NAME[X_COUNT] = {"VEL 1 DEST", "VEL 1 ADD", "VEL 2 DEST", "VEL 2 ADD",
                                               "KEY 1 DEST", "KEY 1 ADD", "KEY 2 DEST", "KEY 2 ADD",
                                               "HPF TRACKING", "LPF TRACKING",
                                               "FEEDBACK", "FEEDBACK EQ FREQ", "FEEDBACK EQ GAIN", "FM CARRIER",
                                               "FEEDBACK SOURCE", "FEEDBACK DEST", "FEEDBACK FROM TRACK", "FEEDBACK EQ"};
/* off, nothing added; neither filter tracking (a switch: 0-63 off, 64-127 on). pushpin's default, not MONO2K's,
 * whose filters always track: a sound sits where BASE and WDTH say whatever note plays it. No feedback (64: none,
 * bipolar), its EQ flat at FX's EQ's INIT frequency. FX-FM's carrier on its own note (0-63; 64-127 the track before's
 * pitch). The feedback taken from the track's out (FSRC 96-127) and going back in before DIST (FDST 0), on the track's
 * own sound (FTRK 0; 1-8 track 1-8, as pushpin sends an LFO's TRCK), its EQ switched on (FEQ 64-127; flat at EQG 64
 * whatever, so a sound saved before the switch keeps its EQ) */
static const uint8_t PP_X_INIT[X_COUNT] = {0, 64, 0, 64, 0, 64, 0, 64, 0, 0, 64, 64, 64, 0, 127, 0, 0, 127};
/* the MONO2K parameter whose values (what the screen shows) each of pushpin's own takes, -1 none: the feedback's EQ
 * is FX's EQ's */
static const int8_t PP_X_LIKE[X_COUNT] = {-1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, P_EQF, P_EQG, -1, -1, -1, -1, -1};

static int pp_param_of_cc(int cc)
{
    for (int i = 0; i < PP_NCC; i++)
        if (PP_CC[i].cc == cc) return PP_CC[i].param;
    return -1;
}

/* ------------------------------------------------------- parameters, smoothed */

/* each parameter of each track as 0..127*256 (the core's P8 scale): where it is going and where it is heard.
 * The kit keeps the whole part of the target (a note-on copies the kit into eff), trk_t.fine carries the rest
 * and the glide */
static int32_t pp_target[NT][P_COUNT], pp_cur[NT][P_COUNT];
static uint8_t pp_moving[NT][P_COUNT];
static uint32_t pp_set_at[NT][P_COUNT], pp_note_at[NT];
static uint8_t pp_have_note[NT];
static uint8_t pp_enabled[NT];
static int32_t pp_glide_k = 0;          /* per 16-sample block, Q16; 0: no glide */
static uint32_t pp_snap = M2K_SR / 100;

static void pp_set_glide(double ms)
{
    if (ms <= 0) { pp_glide_k = 0; return; }
    const double k = 1.0 - exp(-(double)M2K_SUB / (ms * 0.001 * M2K_SR));
    pp_glide_k = (int32_t)(k * 65536.0 + 0.5);
    if (pp_glide_k < 1) pp_glide_k = 1;
}

static void pp_params_reset(int t)
{
    const uint8_t *kit = PAT(cur_pat)->kit[t];
    for (int p = 0; p < P_COUNT; p++) {
        pp_target[t][p] = pp_cur[t][p] = kit[p] * 256;
        pp_moving[t][p] = 0;
        trk[t].fine[p] = 0;
    }
}

/* ---------------------------------------- velocity's and the key's modulations */

static int32_t pp_x[NT][X_COUNT];        /* pushpin's own parameters, Q8 (DEST whole) */
static uint8_t pp_vel[NT];               /* the velocity of the track's last note-on (0: none yet) */
static uint8_t pp_key[NT];               /* and its note (the last key pressed) */

/* the switches into the core's: KEY's HPF and LPF (its bits: the filter sits where its knobs say, patches/0009), FX-FM's CARRIER
 * (patches/0005: on, the carrier on the track before's pitch) */
static void pp_apply_tracking(int t)
{
    trk[t].ktrk_off = (uint8_t)((pp_x[t][X_KHPF - P_COUNT] < 64 * 256 ? 1u : 0u) |
                                (pp_x[t][X_KLPF - P_COUNT] < 64 * 256 ? 2u : 0u));
    trk[t].fm_trk = pp_x[t][X_FMC - P_COUNT] >= 64 * 256;
}

static void pp_fb_reset(int t);

static void pp_x_reset(int t)
{
    for (int i = 0; i < X_COUNT; i++) pp_x[t][i] = PP_X_INIT[i] * 256;
    pp_apply_tracking(t);
    pp_fb_reset(t);
}

static void pp_set_x(int t, int param, int32_t q8)
{
    const int i = param - P_COUNT;
    switch (PP_X_KIND[i]) {
    case XK_DEST:                                                    /* a choice, never in between (the feedback's: OSC
                                                                      * FM past the parameters) */
        q8 = CLAMP(q8, 0, (param == X_FDST ? FB_DEST_FM : P_COUNT) * 256) & ~255;
        break;
    case XK_SWITCH: case XK_CHOICE: q8 = CLAMP(q8, 0, 127 * 256) & ~255; break;
    case XK_TRACK: q8 = CLAMP(q8, 0, NT * 256) & ~255; break;
    default: q8 = CLAMP(q8, 0, 127 * 256);
    }
    pp_x[t][i] = q8;
    if (PP_X_KIND[i] == XK_SWITCH) pp_apply_tracking(t);
}

/* every block, with the LFOs': each row adds (ADD - 64) x its source / 127 steps to its DEST on its own track. The
 * sources hold from a note-on to the next: VEL rows the note's velocity, KEY rows its note number (0-127: C-1 adds
 * nothing, the top C nearly all of ADD) */
static void pp_assign_block(int t)
{
    if (!pp_vel[t]) return;                                      /* (no note yet) */
    for (int r = 0; r < PP_ROWS; r++) {
        const int i = PP_ROW_DST[r] - P_COUNT;
        const int dest = pp_x[t][i] >> 8;
        const int32_t add = pp_x[t][i + 1] - 64 * 256;           /* Q8 steps, -64..63 */
        const int32_t src = PP_ROW_DST[r] < X_KDST1 ? pp_vel[t] : pp_key[t];
        if (dest <= 0 || dest > P_COUNT || !add || !src) continue;
        mod_add(t, dest - 1, add * src / 127);
    }
}

/* ---------------------------------------------------------------- feedback */

/* the FEEDBACK page (pushpin's second instrument page), what comes into the track: a tap on a track, its own or another
 * (TRACK: 0 its own, 1-8 track 1-8, as pushpin sends an LFO's TRCK), where on it (SOURCE: after its machine, after its
 * filters, after its amp, or its whole out, its chain and its delay), to a destination on this track (DEST): back into
 * its chain where the machine's sound goes in, before DIST and the filters (AMP IN, 0, the INIT's), or any parameter
 * an LFO reaches (the parameter's number + 1, as an LFO's DEST). Every route comes back one sample later: the tracks a
 * feedback joins (the track it's taken from, its own and any FX machine between them) render a sample at a time, in step (patches/0007: the core renders any slice of a block), and the tap of each
 * sample goes in at the next. FDBK is bipolar about 64: below it the feedback goes back inverted; |FDBK - 64| / 64
 * squared is its gain, up to 2 (so the loop can run away into DIST's clip at the top), ramped across each block, its
 * EQ a band as FX's EQ is (EQF, EQG; 64 flat).
 *
 * Into AMP IN, a tanh is the last thing on the way back in (after the gain too, or FDBK's 2 would lift its ceiling back
 * to full scale): a quiet feedback passes as it was, a loud one is held under PP_FB_SAT, so a loop that screams is
 * tamed. Into a parameter, each sample moves it for the next (64 steps either way from a full-scale tap at gain 1, so
 * FDBK is its depth; no tanh): whatever the track reads of it in its sample is moved at audio rate (a filter's cutoff, a
 * machine's pitch or depth, VOL, PAN); what moves once a block (an envelope's times, an LFO's own settings) is read
 * in the block's first sample. The amp's envelope is in every tap but OSC's, which a silent track (its note over, its
 * release done) doesn't take either: the feedback dies with the note */
#define PP_FB_SAT 12000.0f                /* the tanh's ceiling, in the machine's 16-bit scale: about -8.7 dB of full */
enum { FB_OSC, FB_FILT, FB_AMP, FB_OUT };  /* SOURCE: 0-31, 32-63, 64-95, 96-127 */
static int32_t pp_fb_g[NT];               /* the gain the last block ended on, Q15 (signed): the next ramps from it */
static int32_t pp_fbv[NT];                /* each track's feedback out of its last sample: what its next one hears */
static int32_t pp_tap[NT][3];             /* each track's taps this sample (OSC, FILT, AMP), in the machine's 16-bit
                                           * scale */
static uint8_t pp_tapped[NT];             /* whether the track's chain ran this sample (a silent track's doesn't) */
static zsvf_t pp_fb_eq[NT];
static int32_t pp_fb_eqc[NT], pp_fb_kf[NT] = {-1, -1, -1, -1, -1, -1, -1, -1}, pp_fb_kg[NT];
static int pp_step_all;                   /* --sample-step: every track a sample at a time, with or without feedback
                                           * (a check: with none it sounds as the whole blocks do, to the bit) */

static void pp_fb_reset(int t)
{
    m_set(&pp_fb_eq[t], 0, sizeof pp_fb_eq[t]);
    pp_fb_g[t] = 0;
    pp_fbv[t] = 0;
    pp_fb_kf[t] = -1;
    pp_tapped[t] = 0;
}

static int pp_fb_source(int t) { return (pp_x[t][X_FSRC - P_COUNT] >> 8) * 4 >> 7; }

/* DEST: 0 back into the chain (AMP IN), the parameter's number + 1, or FB_DEST_FM, the oscillator's frequency */
static int pp_fb_dest(int t)
{
    const int d = pp_x[t][X_FDST - P_COUNT] >> 8;
    return d > FB_DEST_FM ? 0 : d;
}

/* OSC FM: phase modulation, as the FM machines' own (FM+, FX-FM): the feedback added to the phase every oscillator of the
 * machine reads its wave at (patches/0007's m2k_phase_add). A full-scale tap at FDBK's gain 1 is 1.5 cycles (9.4 rad),
 * at its top (gain 2) 3 cycles (19 rad, FX-FM's DEP at 127 from a full-scale modulator) */
#define PP_PM_K 196608                    /* 2^32 a cycle: 1.5 cycles for 32768 */
static int64_t pp_fm_phase(int32_t y) { return (int64_t)y * PP_PM_K; }

/* TRACK: the track the feedback is taken from (its own, or track 1-8) */
static int pp_fb_from(int t)
{
    const int sel = pp_x[t][X_FTRK - P_COUNT] >> 8;
    return sel <= 0 || sel > NT ? t : sel - 1;
}

/* FDBK's gain, Q15 signed: d |d| / 2^12, d = FDBK - 64 in 1/256 steps (2^16 at the top: 2) */
static int32_t pp_fb_gain(int t)
{
    const int32_t d = pp_x[t][X_FDBK - P_COUNT] - 64 * 256;
    return (int32_t)(((int64_t)d * (d < 0 ? -d : d)) >> 12);
}

/* the feedback EQ's band gain at EQG (Q8), Q16: FX's EQ's at half its dB */
static uint32_t pp_fb_eq_gain(int32_t eqv)
{
    return (uint32_t)lrint(sqrt((double)tq_u32(T_EQGAIN, eqv) * 65536.0));
}

/* the EQ, as the chain's (track_block): a band added to the signal, a cut the inverse of a boost as deep. Half FX's
 * EQ's depth in dB at every EQG (the band's gain, T_EQGAIN's Q16, square-rooted): +18 / -15.5 dB at the ends, since in
 * the loop a band's boost is heard again on every pass. Whether it is on, its coefficients set for this block */
static int pp_fb_eq_update(int t)
{
    const int32_t eqv = pp_x[t][X_FEQG - P_COUNT], eqf = pp_x[t][X_FEQF - P_COUNT];
    const int eq_on = eqv != 64 * 256 && pp_x[t][X_FEQON - P_COUNT] >= 64 * 256;   /* (FEQ: the EQ's switch) */
    if (eq_on && (eqv != pp_fb_kg[t] || eqf != pp_fb_kf[t])) {
        const uint32_t gb = pp_fb_eq_gain(eqv), ef = tq_u32(T_EQG, eqf);
        const uint32_t k = eqv > 64 * 256 ? EQ_K : mulu_hi(EQ_K, gb, 16);
        zsvf_set(&pp_fb_eq[t], ef, k);
        const int32_t c = (int32_t)mul_sh((int32_t)(gb - 65536), EQ_K, 16);
        pp_fb_eqc[t] = eqv > 64 * 256 ? c : -c;
        pp_fb_kg[t] = eqv;
        pp_fb_kf[t] = eqf;
    }
    return eq_on;
}

/* ------------------------------------------- the feedback's routes this block */

/* each track's feedback that sounds this block (its gain or the last block's not 0), as the block began: the track it's
 * taken from and where on it, where it goes on this track, its gains, its EQ. A track's FEEDBACK page says what comes
 * into it, so every track has one route at most, and any number may take from one track */
static struct {
    uint8_t on, src, dest, from, eq_on;
    int32_t g0, g1;
} pp_rt[NT];
static uint8_t pp_stepped[NT];            /* the tracks rendered a sample at a time this block */
/* a parameter feedback moves: its modulation as the block's LFOs and rows left it, given back after the block */
static int32_t pp_rt_base[NT];

static int pp_fx_input(const uint8_t *mc, int t, int from)   /* does track t's machine hear track from? */
{
    const int m = mc[t];
    return (from == t - 1 && ((m >= M_FXC && m <= M_FXD) || m == M_FXF)) || (from == t - 2 && m == M_FXR);
}

/* which tracks render a sample at a time: every feedback's track and the track it's taken from, and every track an FX
 * machine carries one's sound through from one of them to another (the rest render whole blocks: before them, or after
 * them when they hear one of them) */
static void pp_fb_plan(void)
{
    uint8_t in[NT] = {0};
    for (int t = 0; t < NT; t++) {
        const int32_t g1 = pp_fb_gain(t), g0 = pp_fb_g[t];
        pp_rt[t].on = (uint8_t)(g0 || g1);
        if (!pp_rt[t].on) continue;
        pp_rt[t].src = (uint8_t)pp_fb_source(t);
        pp_rt[t].dest = (uint8_t)pp_fb_dest(t);
        pp_rt[t].from = (uint8_t)pp_fb_from(t);
        pp_rt[t].g0 = g0;
        pp_rt[t].g1 = g1;
        pp_rt[t].eq_on = (uint8_t)pp_fb_eq_update(t);
        in[t] = in[pp_rt[t].from] = 1;
        if (pp_rt[t].dest && pp_rt[t].dest <= P_COUNT) pp_rt_base[t] = trk[t].mod[pp_rt[t].dest - 1];
    }
    const uint8_t *mc = PAT(cur_pat)->machine;
    uint8_t up[NT], down[NT];                 /* a track that hears one of them; one that one of them hears */
    for (int t = 0; t < NT; t++) {
        up[t] = 0;
        for (int f = t - 2; f < t; f++) if (f >= 0 && pp_fx_input(mc, t, f) && (in[f] || up[f])) up[t] = 1;
    }
    for (int t = NT - 1; t >= 0; t--) {
        down[t] = 0;
        for (int u = t + 1; u <= t + 2 && u < NT; u++) if (pp_fx_input(mc, u, t) && (in[u] || down[u])) down[t] = 1;
    }
    for (int t = 0; t < NT; t++) pp_stepped[t] = (uint8_t)(pp_step_all || in[t] || (up[t] && down[t]));
}

/* a feedback's tap at this sample (i of the block) through its EQ, its gain and (into AMP IN) the tanh */
static int32_t pp_fb_sample(int t, int i, int32_t x)
{
    x = CLAMP(x, -(1 << 20), 1 << 20);
    if (pp_rt[t].eq_on) {
        int32_t b;
        zsvf_tick(&pp_fb_eq[t], x, 0, &b, 0);
        x = CLAMP(x + (int32_t)mul_sh(b, pp_fb_eqc[t], 24), -(1 << 20), 1 << 20);
    }
    const int32_t g = pp_rt[t].g0 + (((pp_rt[t].g1 - pp_rt[t].g0) * (i + 1)) >> 4);      /* across the block */
    const int64_t y = ((int64_t)x * g) >> 15;
    if (pp_rt[t].dest == FB_DEST_FM) return (int32_t)CLAMP(y, -65536, 65536);    /* (OSC FM: to 19 rad) */
    if (pp_rt[t].dest) return (int32_t)CLAMP(y, -32768, 32767);
    return (int32_t)lrintf(PP_FB_SAT * tanhf((float)y * (1.0f / PP_FB_SAT)));
}

/* before a sample: every parameter a feedback moves, its block's modulation and the feedback of the sample before (Q8:
 * the sample / 2, 64 steps at full scale) */
static void pp_fb_params(void)
{
    for (int t = 0; t < NT; t++) {
        if (!pp_rt[t].on || !pp_rt[t].dest) continue;
        if (pp_rt[t].dest == FB_DEST_FM) m2k_phase_add[t] = pp_fm_phase(pp_fbv[t]);
        else trk[t].mod[pp_rt[t].dest - 1] = pp_rt_base[t] + pp_fbv[t] / 2;
    }
}

/* after the block: the parameters' own modulation back, for the next block's LFOs and rows */
static void pp_fb_unparams(void)
{
    for (int t = 0; t < NT; t++) {
        m2k_phase_add[t] = 0;
        if (pp_rt[t].on && pp_rt[t].dest && pp_rt[t].dest <= P_COUNT) trk[t].mod[pp_rt[t].dest - 1] = pp_rt_base[t];
    }
}

/* the core's hook (patches/0004): the machine's slice, its OSC tap (at the 16-bit scale: GND-NOIS's and FX-RING's
 * come out of the machine lower, and the chain takes it back), and the track's feedback of the sample before added to
 * it when it goes to AMP IN */
static void pp_track_in(int t, int m, int16_t *blk)
{
    if (!pp_stepped[t]) return;
    const int hr = m == M_GNOI ? GN_HR : m == M_FXR ? RG_HR : 0;
    const int i = m2k_s0;                          /* (a sample at a time) */
    pp_tap[t][FB_OSC] = (int32_t)blk[i] << hr;
    pp_tapped[t] = 1;
    if (pp_rt[t].on && !pp_rt[t].dest && pp_fbv[t]) blk[i] = (int16_t)sat16(blk[i] + (pp_fbv[t] >> hr));
}

/* the core's taps (patches/0006): after the filters (1) and after the amp (2) */
static void pp_track_tap(int t, int stage, const int32_t *x)
{
    if (pp_stepped[t]) pp_tap[t][stage == 1 ? FB_FILT : FB_AMP] = x[m2k_s0];
}

/* a choice (a wave, a mode, a destination): never through the values between (FX-FM's WAVE, K_WAVM: a knob on the
 * Push, but a wave or the next one, so it jumps too) */
static int pp_discrete(int t, int param)
{
    const int kind = pinfo(t, param)->kind;
    return kind_choices(kind) != 0 || kind == K_DEST || kind == K_TRK || kind == K_WBNK || kind == K_WAVM;
}

static void pp_apply(int t, int param)
{
    trk[t].fine[param] = pp_cur[t][param] - trk[t].eff[param] * 256;
}

static void pp_snap_param(int t, int param)
{
    pp_cur[t][param] = pp_target[t][param];
    pp_moving[t][param] = 0;
    pp_apply(t, param);
}

static int pp_is_trck(int param)
{
    return param == P_LFO + L_TRCK || param == P_LFO + 8 + L_TRCK || param == P_LFO + 16 + L_TRCK;
}

/* an LFO's TRCK as pushpin sends it (0: track t's own, 1-8: track 1-8) in MONO2K's encoding */
static uint8_t pp_trck_value(int t, int sel)
{
    int track = sel <= 0 ? t : sel - 1;
    if (track >= NT) track = NT - 1;
    return track < M2K_TRACKS6 ? trck_enc(track) : (uint8_t)(TRCK_PAST + track - M2K_TRACKS6);
}

/* A sound of MONO2K's own (an INIT, the library's) for pushpin, whose filters don't track the note: there BASE is the
 * high-pass's cutoff, 8 Hz-18 kHz over the knob, and WDTH how far over it the low-pass is, in the same steps
 * (patches/0009). MONO2K's BASE is 1/8 octaves about the note, and so is WDTH's distance: the same cutoffs as with every
 * note at 60, except that BASE under 16 reaches down to 8 Hz (two octaves under note 60, 65 Hz, cut every bass). Any other
 * parameter as it is. Q8, in NRPN's 1/128 steps. m2k_state.py's filters_in_hz does the same to the sounds people saved */
static int32_t pp_hz_step(int pos)                           /* pos: 1/96 octaves over note 0 */
{
    const double v = pos * 127.0 / F_TOP;
    return (int32_t)lrint((v < 0 ? 0 : v > 127 ? 127 : v) * 128.0) * 2;
}

static int32_t pp_kit_q8(const uint8_t *k, int param)
{
    const int b = k[P_BASE], hp = b < 16 ? 30 * b : 480 + 12 * (b - 16), lp = 480 + 12 * (b + k[P_WDTH] - 16);
    return param == P_BASE ? pp_hz_step(hp) : param == P_WDTH ? pp_hz_step(lp - hp) : k[param] * 256;
}

/* a parameter as pushpin knows it: TRCK the track's own, the arp off (the --describe export) */
static double pp_export(const uint8_t *kit, int param)
{
    return pp_is_trck(param) || param == P_AMOD ? 0 : pp_kit_q8(kit, param) / 256.0;
}

static void pp_set_param(int t, int param, int32_t q8)
{
    if (param >= P_COUNT) { if (param < PP_PARAMS) pp_set_x(t, param, q8); return; }
    if (pp_is_trck(param)) {               /* (its own encoding; not glided) */
        const uint8_t v = pp_trck_value(t, q8 >> 8);
        PAT(cur_pat)->kit[t][param] = v;
        trk[t].eff[param] = v;
        pp_target[t][param] = pp_cur[t][param] = v * 256;
        pp_moving[t][param] = 0;
        trk[t].fine[param] = 0;
        return;
    }
    if (param == P_AMOD) q8 = 0;           /* the arp stays off */
    const int32_t top = (param == P_LFO + L_DEST || param == P_LFO + 8 + L_DEST || param == P_LFO + 16 + L_DEST)
                            ? P_COUNT * 256 : 127 * 256;
    q8 = CLAMP(q8, 0, top);
    if (pp_discrete(t, param)) q8 &= ~255;
    const uint8_t whole = (uint8_t)(q8 >> 8);
    PAT(cur_pat)->kit[t][param] = whole;
    trk[t].eff[param] = whole;
    pp_target[t][param] = q8;
    pp_set_at[t][param] = m2k_samples();
    if (!pp_glide_k || pp_discrete(t, param) || (pp_have_note[t] && m2k_samples() - pp_note_at[t] <= pp_snap))
        pp_snap_param(t, param);
    else {
        pp_moving[t][param] = 1;
        pp_apply(t, param);             /* (eff moved under it: heard where it was) */
    }
}

/* a note-on: what was set on its track just before it (a p-lock) is heard on it, not glided into */
static void pp_note_on(int t)
{
    const uint32_t now = m2k_samples();
    pp_note_at[t] = now;
    pp_have_note[t] = 1;
    for (int p = 0; p < P_COUNT; p++)
        if (pp_moving[t][p] && now - pp_set_at[t][p] <= pp_snap) pp_snap_param(t, p);
}

/* every block, before the core renders it (a note-on copies the kit into eff, so fine is set again too) */
static void pp_glide_block(void)
{
    for (int t = 0; t < NT; t++)
        for (int p = 0; p < P_COUNT; p++) {
            if (!pp_moving[t][p]) { pp_apply(t, p); continue; }
            const int32_t d = pp_target[t][p] - pp_cur[t][p];
            int32_t step = (int32_t)(((int64_t)d * pp_glide_k) >> 16);
            if (step == 0) step = d > 0 ? 1 : -1;
            if (d > -2 && d < 2) pp_snap_param(t, p);
            else { pp_cur[t][p] += step; pp_apply(t, p); }
        }
}

/* machine m on track t with its whole INIT sound: the same sound whatever was there before, so pushpin,
 * which hears nothing back, knows every parameter's value after a machine change */
static void pp_set_machine(int t, int m)
{
    if (m < 0 || m >= M_COUNT) return;
    m2k_pattern_t *p = PAT(cur_pat);
    kit_init(&pat_tmp, t, m);
    m_cpy(p->kit[t], pat_tmp.kit[t], P_COUNT);
    p->machine[t] = (uint8_t)m;
    p->kit[t][P_AMOD] = 0;                 /* the arp stays off */
    m_cpy(trk[t].eff, p->kit[t], P_COUNT);
    if (t == ui.trk) track_home(t, mach_home(m));
    pp_params_reset(t);
    pp_x_reset(t);
    for (int q = P_BASE; q <= P_WDTH; q++) {
        pp_set_param(t, q, pp_kit_q8(pat_tmp.kit[t], q));
        pp_snap_param(t, q);
    }
}

static void pp_reverb_init(void);

static void pp_engine_init(int machine)
{
    m2k_init(0x50555348u);
    m2k_track_in = pp_track_in;
    m2k_track_tap = pp_track_tap;
    /* no track is the panel keys' (the core's would be track 1): every track's notes take the same path, the
     * core's voice_on, which pushpin's slides and ties build on (the keys' own path slid only with PORT on, and
     * kept a note stack of its own) */
    sq.ktrk = 0xFF;
    /* a blank pattern in place of the factory demo: the default kit, no trigs, no locks */
    m2k_pattern_t *p = PAT(cur_pat);
    pat_init(p, "PUSHPIN");
    lockmap_build();
    pp_reverb_init();
    for (int t = 0; t < NT; t++) m_cpy(trk[t].eff, p->kit[t], P_COUNT);
    seq_tempo();
    for (int t = 0; t < NT; t++) pp_set_machine(t, machine < 0 ? 0 : machine);
}

/* ------------------------------------------------------------------ describe */

static void pp_json_str(const char *s)
{
    putchar('"');
    for (; *s; s++) {
        if (*s == '"' || *s == '\\') putchar('\\');
        putchar(*s);
    }
    putchar('"');
}

static void pp_json_values(const pi_t *pi);

static void pp_json_param(const pi_t *pi)
{
    printf("{\"label\": ");
    pp_json_str(pi->s4);
    printf(", \"name\": ");
    pp_json_str(pi->name);
    printf(", \"max\": %d, \"bipolar\": %s, \"choices\": %d", kind_max(pi->kind),
           pi->kind == K_BI || pi->kind == K_PAN || pi->kind == K_SEMI ? "true" : "false", kind_choices(pi->kind));
    pp_json_values(pi);
    putchar('}');
}

/* one table of what the screen shows for each value 0-127: "text" and "unit" as fmt() writes them */
static void pp_json_text_table(const pi_t *pi)
{
    char out[24];
    const char *unit;
    printf("{\"text\": [");
    for (int v = 0; v < 128; v++) {
        fmt(pi, 0, v, out, &unit);
        if (v) putchar(',');
        pp_json_str(out);
    }
    printf("], \"unit\": [");
    for (int v = 0; v < 128; v++) {
        fmt(pi, 0, v, out, &unit);
        if (v) putchar(',');
        pp_json_str(unit);
    }
    printf("]}");
}

/* the screen's names for a parameter's values: its choice for each value (where it's a choice), and
 * the text; WAVE's and an LFO's SPD hang on another parameter (the bank, its MULT): a table for each */
static void pp_json_values(const pi_t *pi)
{
    const int k = pi->kind;
    /* these pushpin shows its own way (TRCK, DEST), or that hang on the tempo (HOLD) */
    if (k == K_TRK || k == K_DEST || k == K_AHLD || k == K_SSEL) return;
    uint8_t *kit = PAT(cur_pat)->kit[0];
    printf(", \"kind\": %d", k);
    if (kind_choices(k)) {
        printf(", \"choice\": [");
        for (int v = 0; v < 128; v++) printf("%s%d", v ? "," : "", choice_of(k, v));
        putchar(']');
    }
    int by = -1, n = 0, step = 0;
    if (k == K_WAVE) { by = P_WBNK; n = 2; step = 64; }
    else if (k == K_LSPD) { by = P_LFO + 8 * ((int)(pi - PI_LFO) >> 3) + L_MULT; n = kind_choices(K_MULT); step = 128 / n; }
    if (by < 0) {
        printf(", \"values\": ");
        pp_json_text_table(pi);
        return;
    }
    const uint8_t keep = kit[by];
    printf(", \"values_by\": {\"param\": %d, \"tables\": [", by);
    for (int c = 0; c < n; c++) {
        kit[by] = (uint8_t)(c * step + step / 2);         /* the middle of choice c */
        if (c) putchar(',');
        pp_json_text_table(pi);
    }
    printf("]}");
    kit[by] = keep;
}

/* a kit's tail: pushpin's own parameters as an INIT sets them (MONO2K's sounds know nothing of them) */
static void pp_json_x_init(void)
{
    for (int i = 0; i < X_COUNT; i++) printf(", %d", PP_X_INIT[i]);
}

/* the data pushpin's device pages are generated from: no audio, nothing but the core's own tables */
static void pp_describe(void)
{
    printf("{\n  \"machine_cc\": %d,\n  \"params\": [\n", CC_MACHINE);
    int first = 1;
    for (int i = 0; i < PP_NCC; i++) {
        if (PP_CC[i].param < 8) continue;                  /* SYN: the machines' own, below */
        printf("%s    {\"cc\": %d, \"id\": %d, \"page\": \"%s\", \"param\": ", first ? "" : ",\n", PP_CC[i].cc,
               PP_CC[i].param, PP_CC[i].page);
        pp_json_param(pinfo(0, PP_CC[i].param));
        putchar('}');
        first = 0;
    }
    printf("\n  ],\n  \"machines\": [\n");
    for (int m = 0; m < M_COUNT; m++) {
        kit_init(&pat_tmp, 0, m);
        printf("    {\"index\": %d, \"name\": ", m);
        pp_json_str(MI[m].name);
        printf(", \"syn\": [");
        for (int k = 0; k < 8; k++) {
            if (k) printf(", ");
            printf("{\"cc\": %d, \"id\": %d, \"param\": ", 48 + k, P_SYN + k);
            pp_json_param(&MI[m].syn[k]);
            putchar('}');
        }
        printf("],\n     \"init\": {");
        for (int i = 0; i < PP_NCC; i++)
            printf("%s\"%d\": %.10g", i ? ", " : "", PP_CC[i].cc, pp_export(pat_tmp.kit[0], PP_CC[i].param));
        printf("},\n     \"kit\": [");                /* every parameter of its INIT sound, by parameter number */
        for (int p = 0; p < P_COUNT; p++) printf("%s%.10g", p ? ", " : "", pp_export(pat_tmp.kit[0], p));
        pp_json_x_init();
        printf("]}%s\n", m + 1 < M_COUNT ? "," : "");
    }
    printf("  ],\n  \"param_count\": %d,\n  \"params_all\": [\n", PP_PARAMS);
    for (int p = 0; p < P_COUNT; p++) {                  /* (SYN A-H: the first machine's labels) */
        const pi_t *pi = pinfo(0, p);
        printf("    {\"param\": %d, \"label\": ", p);
        pp_json_str(pi->s4);
        printf(", \"name\": ");
        pp_json_str(pi->name);
        if (p >= 8) pp_json_values(pi);                  /* (the machines' own are with them) */
        printf("},\n");
    }
    for (int i = 0; i < X_COUNT; i++) {                  /* pushpin's own: no values of MONO2K's to name */
        printf("    {\"param\": %d, \"label\": ", P_COUNT + i);
        pp_json_str(PP_X_LABEL[i]);
        printf(", \"name\": ");
        pp_json_str(PP_X_NAME[i]);
        printf(", \"pushpin\": true");
        if (PP_X_KIND[i] == XK_ADD) printf(", \"bipolar\": %s", PP_X_LIKE[i] < 0 || PP_X_LIKE[i] == P_EQG ? "true" : "false");
        if (PP_X_LIKE[i] >= 0) pp_json_values(pinfo(0, PP_X_LIKE[i]));
        printf("}%s\n", i + 1 < X_COUNT ? "," : "");
    }
    /* MONO2K's factory sound library (m2k_lib.c): each sound its machine and every parameter */
    printf("  ],\n  \"categories\": [");
    for (int c = 1; c < CAT_COUNT; c++) { if (c > 1) printf(", "); pp_json_str(CAT_N[c]); }
    printf("],\n  \"library\": [\n");
    for (int i = 0; i < LIB_N; i++) {
        m2k_sound_t d;
        char name[9];
        lib_sound(i, &d);
        m_cpy(name, d.name, 8);
        name[8] = 0;
        printf("    {\"index\": %d, \"name\": ", i);
        pp_json_str(name);
        printf(", \"category\": ");
        pp_json_str(LIB[i].cat > 0 && LIB[i].cat < CAT_COUNT ? CAT_N[LIB[i].cat] : "");
        printf(", \"machine\": %d, \"root\": %d, \"what\": ", d.machine, LIB[i].root);
        pp_json_str(LIB[i].what);
        printf(", \"kit\": [");
        for (int p = 0; p < P_COUNT; p++) printf("%s%.10g", p ? ", " : "", pp_export(d.kit, p));
        pp_json_x_init();
        printf("]}%s\n", i + 1 < LIB_N ? "," : "");
    }
    printf("  ]\n}\n");
}

/* ----------------------------------------------------------------------- MIDI */

/* trig types (CC_TRIG_*): what the next notes leave alone, and the notes that left the amp alone */
static unsigned pp_skip[NT];                 /* ST_NOAMP | ST_NOFLT | ST_NOLFO for the track's next notes */
static uint8_t pp_trigless[NT][128];         /* notes played with no amp trig: their note-offs are nobody's */
static int pp_amp_note[NT];                  /* the note the amp was last trigged by (-1: none) */
static uint8_t pp_held_n[NT][128];           /* each note's note-ons with an amp trig not yet let go: a note on
                                              * over a held one slides, and a note tied over itself waits for
                                              * its last note-off */

static void pp_all_notes_off(int t)
{
    for (int i = 0; i < 8 && sq.nkeys[t]; i++) live_off_t(t, sq.keys[t][0]);
    voice_off(t);
    m_set(pp_trigless[t], 0, sizeof pp_trigless[t]);
    m_set(pp_held_n[t], 0, sizeof pp_held_n[t]);
    pp_amp_note[t] = -1;
}

/* ------------------------------------------------------------- trig types */

static void pp_set_skip(int t, int cc, int on)
{
    const unsigned bit = cc == CC_TRIG_AMP ? ST_NOAMP : cc == CC_TRIG_FLT ? ST_NOFLT : ST_NOLFO;
    pp_skip[t] = on ? pp_skip[t] | bit : pp_skip[t] & ~bit;
}

/* a note with no amp trig, as MONO2K's sequencer plays a step of that trig type (play_track_step): the note moves
 * the pitch, the step's locks are heard, the filter and LFOs restart unless masked too; the amp, the machine and the
 * gate go on as they were. Not the core's MIDI path: that is a note played, which always trigs the amp */
static void pp_trigless_on(int t, int note, int vel)
{
    ready_go();
    m_cpy(trk[t].eff, PAT(cur_pat)->kit[t], P_COUNT);
    voice_trig(t, note, vel, 0, pp_skip[t]);    /* (its accent too, as MONO2K's sequencer plays one) */
    pp_trigless[t][note] = 1;
}

/* a note over the track's held one: MONO2K's slide, as its sequencer plays a slide step (fire_track). The pitch
 * glides to the note (at PORT; PORT 0, a quick fixed glide: the DSP's T_GLIDE[40]) and the step's locks are heard;
 * the amp, the machine, the filter's envelope and the LFOs go on as they were, whatever the trig types say. Not the
 * core's MIDI path: a note played there always restarts them */
static void pp_slide_on(int t, int note, int vel)
{
    ready_go();
    m_cpy(trk[t].eff, PAT(cur_pat)->kit[t], P_COUNT);
    voice_trig(t, note, vel, 1, 0);
    trk[t].gate_left = -1;             /* (the gate the player's, as the core's note-on leaves it) */
}

/* the core's MIDI note-on with the filter's envelope and the LFOs kept as they were where masked: the same as not
 * restarting them (voice_trig sets fstage / fenv, lfo_trig the phases, holds and ends alone) */
static void pp_masked_note_on(int t, int status, int note, int vel)
{
    trk_t *k = &trk[t];
    const uint8_t fstage = k->fstage;
    const uint32_t fenv = k->fenv;
    uint32_t lph[3];
    int32_t lhold[3];
    uint8_t ldone[3];
    m_cpy(lph, k->lph, sizeof lph);
    m_cpy(lhold, k->lhold, sizeof lhold);
    m_cpy(ldone, k->ldone, sizeof ldone);
    m2k_midi(status, note, vel);
    if (pp_skip[t] & ST_NOFLT) { k->fstage = fstage; k->fenv = fenv; }
    if (pp_skip[t] & ST_NOLFO) {
        m_cpy(k->lph, lph, sizeof lph);
        m_cpy(k->lhold, lhold, sizeof lhold);
        m_cpy(k->ldone, ldone, sizeof ldone);
    }
}

/* NRPN, per track: the parameter chosen (CC 99, CC 98: 0 and a CC number), its value's coarse part (CC 6) */
static int pp_nrpn_param[NT], pp_nrpn_msb[NT], pp_nrpn_hi[NT];
#define NRPN_REVERB 1000                              /* + p: NRPN 2:<p>, not a track's */
#define PP_REVERB_PARAMS 13
static void pp_set_reverb(int p, int32_t q8);

static void pp_nrpn_set(int t, int param, int32_t q8)
{
    if (param >= NRPN_REVERB) pp_set_reverb(param - NRPN_REVERB, q8);
    else if (param >= 0) pp_set_param(t, param, q8);
}

static void pp_nrpn_cc(int t, int cc, int v)
{
    switch (cc) {
    case 99: pp_nrpn_hi[t] = v; pp_nrpn_param[t] = -1; break;
    case 98:
        pp_nrpn_param[t] = pp_nrpn_hi[t] == 0 ? pp_param_of_cc(v) : pp_nrpn_hi[t] == 1 && v < PP_PARAMS ? v
                          : pp_nrpn_hi[t] == 2 && v < PP_REVERB_PARAMS ? NRPN_REVERB + v : -1;
        break;
    case 101: case 100: pp_nrpn_param[t] = -1; break;        /* an RPN: not ours */
    case 6:
        pp_nrpn_msb[t] = v;
        pp_nrpn_set(t, pp_nrpn_param[t], v * 256);
        break;
    case 38:
        pp_nrpn_set(t, pp_nrpn_param[t], pp_nrpn_msb[t] * 256 + v * 2);
        break;
    }
}

static void pp_set_enabled(int t, int on)
{
    if (pp_enabled[t] && !on) pp_all_notes_off(t);
    pp_enabled[t] = (uint8_t)(on != 0);
}

/* ------------------------------------------------------------------ MIDI clock in */

/* The tempo from the clock's pulses (24 a beat), each stamped in seconds (JACK's frame clock, or a
 * --render script's time). pushpin's clock comes from a Python thread, a few ms either way a pulse: so the
 * period is the average over up to PP_CLK_N pulses, and the core's tempo only changes when that moves by
 * more than PP_CLK_HYST (a delay whose time keeps changing glides, and is heard). A real tempo change, the
 * last beat's PP_CLK_JUMP off the average, starts the average over from that beat. */
#define PP_CLK_N 96                         /* four beats */
#define PP_CLK_BEAT 24
#define PP_CLK_HYST 0.0025
#define PP_CLK_JUMP 0.02
static double pp_now;                       /* the time of the message being handled, in seconds */
static double pp_clk_t[PP_CLK_N], pp_clk_last = -1e9, pp_clk_per;   /* (pp_clk_per: the period the core has, s) */
static int pp_clk_n, pp_clk_i, pp_clk_src = -1;

static double pp_clk_at(int back) { return pp_clk_t[(pp_clk_i - 1 - back + 2 * PP_CLK_N) % PP_CLK_N]; }

static void pp_clock_pulse(int t, double now)
{
    /* the same clock on another port as well: only the first port's counts (another takes over after 1 s) */
    if (pp_clk_src >= 0 && t != pp_clk_src && now - pp_clk_last < 1.0) return;
    pp_clk_src = t;
    if (now - pp_clk_last > 0.5) pp_clk_n = 0;       /* after a stop (or under 5 BPM): the timing starts over */
    pp_clk_last = now;
    pp_clk_t[pp_clk_i] = now;
    pp_clk_i = (pp_clk_i + 1) % PP_CLK_N;
    if (pp_clk_n < PP_CLK_N) pp_clk_n++;
    if (pp_clk_n <= PP_CLK_BEAT) return;              /* a beat at least */
    double per = (pp_clk_at(0) - pp_clk_at(pp_clk_n - 1)) / (pp_clk_n - 1);
    const double beat = (pp_clk_at(0) - pp_clk_at(PP_CLK_BEAT)) / PP_CLK_BEAT;
    if (fabs(beat - per) > per * PP_CLK_JUMP) {      /* the tempo moved: from the last beat on */
        pp_clk_n = PP_CLK_BEAT + 1;
        per = beat;
    }
    if (per <= 0) return;
    if (pp_clk_per > 0 && fabs(per - pp_clk_per) <= pp_clk_per * PP_CLK_HYST) return;
    pp_clk_per = per;
    /* the core's own clock-in tempo (seq_tempo: 24 pulses a beat), its sequencer still stopped */
    mx.per_q8 = (uint32_t)lrint(per * M2K_SR * 256.0);
    mx.ext = 1;
}

/* Start / Continue: the free-running LFOs back to their start phase, as a trig puts the others */
static void pp_clock_start(void)
{
    for (int t = 0; t < NT; t++)
        for (int l = 0; l < 3; l++) {
            const int b = P_LFO + 8 * l;
            if ((trk[t].eff[b + L_TRIG] * 5) >> 7) continue;          /* (not FREE: its notes restart it) */
            trk[t].lph[l] = (uint32_t)trk[t].eff[b + L_PHAS] << 25;
            trk[t].ldone[l] = 0;
        }
}

/* one MIDI message for track t; called from the audio thread only */
static void pp_handle_midi(int t, const uint8_t *m, size_t n)
{
    if (n == 0) return;
    if (m[0] == 0xF8) { pp_clock_pulse(t >= 0 && t < NT ? t : 0, pp_now); return; }
    if (m[0] == 0xFA || m[0] == 0xFB) { pp_clock_start(); return; }
    if (t < 0 || t >= NT) return;
    const int status = m[0];
    if (status < 0x80 || status >= 0xF0) return;      /* running status / system: not ours */
    const int cmd = status & 0xF0;
    const int d1 = n > 1 ? m[1] & 127 : 0, d2 = n > 2 ? m[2] & 127 : 0;
    if (cmd == 0xB0) {
        if (d1 == CC_ENABLE) { pp_set_enabled(t, d2 >= 64); return; }
        if (d1 == CC_TRIG_AMP || d1 == CC_TRIG_FLT || d1 == CC_TRIG_LFO) { pp_set_skip(t, d1, d2 >= 64); return; }
        if (d1 == CC_MACHINE) { pp_set_machine(t, d2); return; }
        if (d1 == 120 || d1 == 123) { pp_all_notes_off(t); return; }
        if (d1 == 99 || d1 == 98 || d1 == 101 || d1 == 100 || d1 == 6 || d1 == 38) { pp_nrpn_cc(t, d1, d2); return; }
        const int param = pp_param_of_cc(d1);
        if (param >= 0) { pp_set_param(t, param, d2 * 256); return; }
    }
    if (!pp_enabled[t] && (cmd == 0x90 || cmd == 0x80)) return;   /* (its notes off went out when it was turned off) */
    const int ch_status = cmd | ((midi_ch() + t) & 15);
    if (cmd == 0x90 && d2) {
        pp_note_on(t);
        pp_vel[t] = (uint8_t)d2;
        pp_key[t] = (uint8_t)d1;
        if (pp_skip[t] & ST_NOAMP) pp_trigless_on(t, d1, d2);
        else {
            const int held = pp_amp_note[t];
            const int slide = held >= 0 && pp_held_n[t][held] && trk[t].gate && trk[t].sounding;
            pp_trigless[t][d1] = 0;
            pp_amp_note[t] = d1;
            if (pp_held_n[t][d1] < 255) pp_held_n[t][d1]++;
            if (slide) pp_slide_on(t, d1, d2);
            else {
                if (pp_skip[t]) pp_masked_note_on(t, ch_status, d1, d2);
                else m2k_midi(ch_status, d1, d2);
                if (trk[t].note == d1) trk[t].vel = (uint8_t)d2;   /* the accent: the core's note-on played it at 100 */
            }
        }
        for (int p = 0; p < P_COUNT; p++) pp_apply(t, p);              /* (the note copied the kit into eff) */
        return;
    }
    if (cmd == 0x80 || cmd == 0x90) {
        if (pp_trigless[t][d1]) { pp_trigless[t][d1] = 0; return; }  /* (it never opened the amp) */
        if (pp_held_n[t][d1]) pp_held_n[t][d1]--;
        if (d1 != pp_amp_note[t]) return;   /* a note since slid from (or one long let go): the amp isn't its */
        if (pp_held_n[t][d1]) return;       /* tied over itself: its later note-on still holds it */
        m2k_midi(ch_status, d1, d2);
        /* a trigless note since moved the core's note away from the one holding the amp: the core no longer knows
         * this note-off is that one's (with no other key held, as the core's own path would have let go) */
        if (trk[t].note != d1 && trk[t].gate && !sq.nheld[t]) voice_off(t);
        /* pushpin's note-off is MONO2K's sequencer's gate end, not a key let go: the gate shuts but HOLD and
         * DECAY play out (HOLD INF and DECAY 127 still end with the gate). All notes off still cuts them */
        if (!trk[t].gate) trk[t].let_go = 0;
        pp_amp_note[t] = -1;
        return;
    }
    if (cmd == 0xB0) m2k_midi(ch_status, d1, d2);
}

/* ------------------------------------------------------------- the render */

/* m2k_render's block (m2k_fx.c), one core, with each track rendered into its own buffer: the tracks come out on
 * their own and the bus hears only their reverb sends. The bus plays a block behind the tracks (it runs on the
 * record of the block before), so the tracks are let out a block late too, in step with it. Off tracks still
 * render: a note let go rings out its release, and the CPU is no concern (eight tracks are a few percent of a
 * Pi's core) */
static int16_t pp_fx16[2 * M2K_SUB];
static float pp_tout[2][NT][2][M2K_SUB];            /* [this block, the one before][track][L, R] */
static int pp_tcur;
static int pp_trace_param = -1;         /* --trace-param: that parameter of track 1 as the DSP reads it, a line a block */
static int32_t pp_trace_v;              /* (as its last sample read it: a feedback may move it a sample at a time) */

/* a track's block whole, or one sample of it (m2k_s0 .. m2k_s1, patches/0007) */
static void pp_run(int t, int s0, int s1, int32_t (*tL)[M2K_SUB], int32_t (*tR)[M2K_SUB], int32_t (*ds)[M2K_SUB],
                   int32_t *rs)
{
    m2k_s0 = s0;
    m2k_s1 = s1;
    pp_tapped[t] = 0;
    run_track(t, tL[t], tR[t], rs, ds[t]);      /* (L and R stay empty: the bus gets the sends alone) */
    m2k_s0 = 0;
    m2k_s1 = M2K_SUB;
}

/* ---------------------------------------------------------------- the MNM Reverb pages (NRPN 2:<p>) */

enum { R_DCAY, R_DAMP, R_SIZE, R_PRE, R_LCUT, R_MOD, R_SHIM, R_RET, R_WIDE, R_DUCK, R_CRSH, R_FRZ, R_MSTR, R_COUNT };
/* MONO2K's own reverb as pushpin has always had it (its 1 s, a little dark): SIZE 49 and MODULATION 41 are exactly what
 * DCAY 38 sets them to on its own */
static const uint8_t PP_R_INIT[R_COUNT] = {38, 92, 49, 0, 0, 41, 0, 100, 64, 0, 0, 0, 127};
_Static_assert(R_COUNT == PP_REVERB_PARAMS, "NRPN 2 reaches every one");
static int32_t pp_r[R_COUNT];                        /* 0..127*256 */
#define PRE_N 16384u                                  /* PRE-DELAY's line: 371 ms, 250 used */
static float pp_pre[PRE_N], pp_pre_d;                 /* and how far back it reads, gliding */
static uint32_t pp_pre_w;
static float pp_hp1, pp_hp2, pp_in_g = 1.0f;          /* LOW CUT's state; the input's gain, shut while frozen */
static float pp_env, pp_ret_g = 1.0f, pp_wide_g = 1.0f;
static float pp_fx[2 * M2K_SUB];                      /* the return, as it goes out */

static void pp_set_reverb(int p, int32_t q8)
{
    q8 = CLAMP(q8, 0, 127 * 256);
    pp_r[p] = q8;
    uint8_t *g = PAT(cur_pat)->glob;
    switch (p) {
    case R_DCAY: g[G_VERB] = (uint8_t)(q8 >> 8); break;
    case R_DAMP: g[G_DAMP] = (uint8_t)(q8 >> 8); break;
    case R_CRSH: g[G_ADPC] = (uint8_t)(q8 >> 8); break;
    case R_SIZE: m2k_rv_size = 77 + (int32_t)((int64_t)q8 * 179 / (127 * 256)); break;    /* T_RV_SZ's 0.3 .. 1 */
    case R_MOD: m2k_rv_swing = q8 * 26 / 256; break;                              /* (127: 0.16 rad, the most it may) */
    case R_SHIM: m2k_rv_octave = (int32_t)((int64_t)q8 * 32768 / (127 * 256)); break;
    case R_FRZ: m2k_rv_hold = q8 >= 64 * 256; break;
    }
}

static void pp_reverb_init(void)
{
    for (int p = 0; p < R_COUNT; p++) pp_set_reverb(p, PP_R_INIT[p] * 256);
}

/* a block of the tracks' sends on its way into the reverb: PRE-DELAY, LOW CUT (12 dB an octave, 20 Hz .. 1 kHz), and
 * shut while FREEZE holds the tail. All as they start, it isn't touched */
static void pp_reverb_in(int32_t *rs)
{
    const float want = (float)pp_r[R_PRE] * (0.25f * M2K_SR / (127.0f * 256.0f)), shut = m2k_rv_hold ? 0.0f : 1.0f;
    const int cut = pp_r[R_LCUT] > 0, late = want > 0.0f || pp_pre_d > 0.0f;
    float g = 0.0f, a1 = 1.0f;
    if (cut) {
        g = tanf(3.14159265f * 20.0f * powf(50.0f, (float)pp_r[R_LCUT] / (127.0f * 256.0f)) / M2K_SR);
        a1 = 1.0f / (1.0f + g * (1.41421356f + g));
    } else pp_hp1 = pp_hp2 = 0.0f;
    for (int i = 0; i < M2K_SUB; i++) {
        float x = (float)rs[i];
        pp_pre[pp_pre_w & (PRE_N - 1)] = x;
        if (late) {
            const float d = want - pp_pre_d;
            pp_pre_d = fabsf(d) < 0.01f ? want : pp_pre_d + d * 0.0005f;     /* (45 ms: a turn bends the pitch, no click) */
            const uint32_t n = (uint32_t)pp_pre_d;
            const float f = pp_pre_d - (float)n, y0 = pp_pre[(pp_pre_w - n) & (PRE_N - 1)];
            x = y0 + (pp_pre[(pp_pre_w - n - 1) & (PRE_N - 1)] - y0) * f;
        }
        pp_pre_w++;
        if (cut) {
            const float hp = (x - (1.41421356f + g) * pp_hp1 - pp_hp2) * a1, v1 = g * hp, bp = v1 + pp_hp1;
            pp_hp1 = v1 + bp;
            const float v2 = g * bp;
            pp_hp2 += 2.0f * v2;
            x = hp;
        }
        if (pp_in_g != shut) {
            pp_in_g += (shut - pp_in_g) * 0.005f;
            if (fabsf(shut - pp_in_g) < 0.0005f) pp_in_g = shut;
        }
        if (late || cut || pp_in_g != 1.0f) rs[i] = (int32_t)lrintf(x * pp_in_g);
    }
}

/* and a block of the return on its way out: RETURN, the master volume, WIDTH, and DUCK: down while the tracks (those
 * going out with it) play, back up over a quarter of a second */
static void pp_reverb_out(void)
{
    const int prev = pp_tcur ^ 1;
    float peak = 0.0f;
    for (int i = 0; i < M2K_SUB; i++) {
        float l = 0.0f, r = 0.0f;
        for (int t = 0; t < NT; t++) { l += pp_tout[prev][t][0][i]; r += pp_tout[prev][t][1][i]; }
        peak = fmaxf(peak, fmaxf(fabsf(l), fabsf(r)));
    }
    pp_env += (peak - pp_env) * (peak > pp_env ? 0.07f : 0.00145f);
    const float ret = (float)pp_r[R_RET] / 25600.0f, duck = (float)pp_r[R_DUCK] / (127.0f * 256.0f);
    const float to = ret * ret * ((float)pp_r[R_MSTR] / (127.0f * 256.0f)) * (1.0f - duck * fminf(1.0f, 1.2f * pp_env / (pp_env + 0.05f)));
    const float wide = (float)pp_r[R_WIDE] / (64.0f * 256.0f);
    const float dg = (to - pp_ret_g) / M2K_SUB, dw = (wide - pp_wide_g) / M2K_SUB;
    for (int i = 0; i < M2K_SUB; i++) {
        const float l = pp_fx16[2 * i] * (1.0f / 32768.0f), r = pp_fx16[2 * i + 1] * (1.0f / 32768.0f);
        const float g = pp_ret_g + dg * (float)(i + 1), w = pp_wide_g + dw * (float)(i + 1);
        const float m = (l + r) * 0.5f, s = (l - r) * 0.5f * w;
        pp_fx[2 * i] = (m + s) * g;
        pp_fx[2 * i + 1] = (m - s) * g;
    }
    pp_ret_g = to;
    pp_wide_g = wide;
}

static void pp_render_split(void)
{
    static int32_t ds[NT][M2K_SUB], tL[NT][M2K_SUB], tR[NT][M2K_SUB];
    brec_t *rc = &brec[bcur];
    rc->nstep = 0;
    rc->dt = 0;
    seq_block();
    for (int t = 0; t < NT; t++) { lfo_block(t); pp_assign_block(t); }
    mod_apply();
    brec_take(rc);
    m_set(rc->L, 0, sizeof rc->L);
    m_set(rc->R, 0, sizeof rc->R);
    m_set(rc->rs, 0, sizeof rc->rs);
    hold_bpm = ext_bpm ? ext_bpm : 30u + PAT(cur_pat)->glob[G_TMPO];
    dub_snap = bus.dub_t;
    if (brec[bcur ^ 1].valid) pp_reverb_in(brec[bcur ^ 1].rs);
    bus_run(&brec[bcur ^ 1], pp_fx16);
    /* what the bus would scale the mix by on its way out (master and drive; its soft limit is the identity
     * below -6 dB), so a track's out is its share of MONO2K's mix */
    const float g = (float)T_MVOL[rc->mvol] * (float)T_DRIV[rc->glob[G_DRIV]] / (256.0f * 32768.0f * 32768.0f);
    pp_tcur ^= 1;
    m_set(tL, 0, sizeof tL);
    m_set(tR, 0, sizeof tR);
    pp_fb_plan();
    /* the tracks no feedback joins, whole: those none of the stepped ones' sound reaches first, then the stepped ones a
     * sample at a time in step (each sample's taps the next one's feedback), then the rest */
    uint8_t after[NT] = {0};
    const uint8_t *mc = PAT(cur_pat)->machine;
    for (int t = 0; t < NT; t++)
        for (int f = t - 2; f < t; f++) if (f >= 0 && pp_fx_input(mc, t, f) && (pp_stepped[f] || after[f])) after[t] = 1;
    for (int t = 0; t < NT; t++) if (!pp_stepped[t] && !after[t]) pp_run(t, 0, M2K_SUB, tL, tR, ds, rc->rs);
    int any = 0;
    for (int t = 0; t < NT; t++) any |= pp_stepped[t];
    for (int i = 0; any && i < M2K_SUB; i++) {
        pp_fb_params();
        for (int t = 0; t < NT; t++) if (pp_stepped[t]) pp_run(t, i, i + 1, tL, tR, ds, rc->rs);
        for (int t = 0; t < NT; t++) {
            if (!pp_rt[t].on) continue;
            const int f = pp_rt[t].from;
            const int32_t x = pp_rt[t].src == FB_OUT ? (tL[f][i] + tR[f][i]) >> 1
                            : pp_tapped[f] ? pp_tap[f][pp_rt[t].src] : 0;
            pp_fbv[t] = pp_fb_sample(t, i, x);
        }
    }
    if (pp_trace_param >= 0) pp_trace_v = P8(&trk[0], pp_trace_param);
    pp_fb_unparams();
    for (int t = 0; t < NT; t++) if (after[t] && !pp_stepped[t]) pp_run(t, 0, M2K_SUB, tL, tR, ds, rc->rs);
    for (int t = 0; t < NT; t++) {
        pp_fb_g[t] = pp_fb_gain(t);
        if (!pp_rt[t].on) pp_fbv[t] = 0;
        for (int i = 0; i < M2K_SUB; i++) {
            pp_tout[pp_tcur][t][0][i] = tL[t][i] * g;
            pp_tout[pp_tcur][t][1][i] = tR[t][i] * g;
        }
    }
    pp_reverb_out();
    mx_gates_out();
    rc->valid = 1;
    bcur ^= 1;
}

/* ------------------------------------------------- 44.1 kHz -> host rate */

static int pp_stock;                    /* --stock: the core's own render, its mix on the return's channels */
static int16_t pp_stock16[2 * M2K_SUB];
static int pp_pos = M2K_SUB;
static float pp_s0[NCH], pp_s1[NCH];
static double pp_ph, pp_step;

static void pp_next_in(float out[NCH])
{
    if (pp_pos >= M2K_SUB) {
        pp_glide_block();
        if (pp_trace_param >= 0)
            fprintf(stderr, "%u %d\n", m2k_samples(), pp_stock ? P8(&trk[0], pp_trace_param) : pp_trace_v);
        if (pp_stock) m2k_render(pp_stock16, M2K_SUB);
        else pp_render_split();
        pp_pos = 0;
    }
    const int prev = pp_tcur ^ 1;
    for (int t = 0; t < NT; t++) {
        out[2 * t] = pp_stock ? 0.0f : pp_tout[prev][t][0][pp_pos];
        out[2 * t + 1] = pp_stock ? 0.0f : pp_tout[prev][t][1][pp_pos];
    }
    out[2 * NT] = pp_stock ? pp_stock16[2 * pp_pos] * (1.0f / 32768.0f) : pp_fx[2 * pp_pos];
    out[2 * NT + 1] = pp_stock ? pp_stock16[2 * pp_pos + 1] * (1.0f / 32768.0f) : pp_fx[2 * pp_pos + 1];
    pp_pos++;
}

static void pp_resampler_init(unsigned rate)
{
    pp_step = (double)M2K_SR / (double)rate;
    pp_ph = 0.0;
    pp_next_in(pp_s0);
    pp_next_in(pp_s1);
}

static void pp_out_frame(float out[NCH])
{
    while (pp_ph >= 1.0) {
        pp_ph -= 1.0;
        memcpy(pp_s0, pp_s1, sizeof pp_s0);
        pp_next_in(pp_s1);
    }
    const float f = (float)pp_ph;
    for (int c = 0; c < NCH; c++) out[c] = pp_s0[c] + (pp_s1[c] - pp_s0[c]) * f;
    pp_ph += pp_step;
}

/* ------------------------------------------------------------ offline render */

typedef struct { double t; uint8_t m[3]; } pp_ev_t;

static const pp_ev_t PP_DEMO[] = {
    {0.00, {0x90, 48, 100}}, {0.40, {0x80, 48, 0}},
    {0.50, {0x90, 55, 100}}, {0.90, {0x80, 55, 0}},
    {1.00, {0xB0, 72, 0}},   {1.00, {0x90, 60, 100}},  /* FILT BASE (the high-pass's): swept up, then back */
    {1.20, {0xB0, 72, 30}},  {1.40, {0xB0, 72, 60}},
    {1.80, {0x80, 60, 0}},   {1.90, {0xB0, 72, 0}},
    {2.00, {0xB1, CC_MACHINE, M_SAW}}, {2.00, {0x91, 36, 100}}, {2.60, {0x81, 36, 0}},   /* track 2 */
    {2.70, {0xF8, 0, 0}}, {2.70, {0xFA, 0, 0}},          /* a pulse and start: no tempo yet, no sequencer */
};

static void pp_put_le(FILE *f, uint32_t v, int bytes)
{
    for (int i = 0; i < bytes; i++) fputc((int)((v >> (8 * i)) & 0xFF), f);
}

static FILE *pp_wav_open(const char *path, unsigned rate, uint32_t frames)
{
    FILE *f = fopen(path, "wb");
    if (!f) { perror(path); return NULL; }
    fwrite("RIFF", 1, 4, f); pp_put_le(f, 36 + frames * 4, 4);
    fwrite("WAVEfmt ", 1, 8, f); pp_put_le(f, 16, 4); pp_put_le(f, 1, 2); pp_put_le(f, 2, 2);
    pp_put_le(f, rate, 4); pp_put_le(f, rate * 4, 4); pp_put_le(f, 4, 2); pp_put_le(f, 16, 2);
    fwrite("data", 1, 4, f); pp_put_le(f, frames * 4, 4);
    return f;
}

static void pp_wav_frame(FILE *f, float l, float r)
{
    int32_t li = (int32_t)lrintf(l * 32767.0f), ri = (int32_t)lrintf(r * 32767.0f);
    li = CLAMP(li, -32767, 32767);
    ri = CLAMP(ri, -32767, 32767);
    pp_put_le(f, (uint32_t)(uint16_t)(int16_t)li, 2);
    pp_put_le(f, (uint32_t)(uint16_t)(int16_t)ri, 2);
}

static int pp_render(const char *path, unsigned rate, double seconds, const char *script, const char *stems)
{
    pp_ev_t *ev = NULL;
    size_t nev = 0;
    if (script) {
        FILE *s = fopen(script, "r");
        if (!s) { perror(script); return 1; }
        double t;
        int a, b, c;
        while (fscanf(s, "%lf %d %d %d", &t, &a, &b, &c) == 4) {
            ev = realloc(ev, (nev + 1) * sizeof *ev);
            ev[nev++] = (pp_ev_t){t, {(uint8_t)a, (uint8_t)b, (uint8_t)c}};
        }
        fclose(s);
    } else {
        nev = sizeof PP_DEMO / sizeof PP_DEMO[0];
        ev = malloc(sizeof PP_DEMO);
        memcpy(ev, PP_DEMO, sizeof PP_DEMO);
    }

    const uint32_t frames = (uint32_t)(seconds * rate);
    FILE *mix = pp_wav_open(path, rate, frames);
    FILE *stem[NT + 1] = {0};
    int ok = mix != NULL;
    if (ok && stems) {
        char p[4096];
        for (int t = 0; t <= NT && ok; t++) {
            if (t < NT) snprintf(p, sizeof p, "%s_t%d.wav", stems, t + 1);
            else snprintf(p, sizeof p, "%s_fx.wav", stems);
            ok = (stem[t] = pp_wav_open(p, rate, frames)) != NULL;
        }
    }
    if (ok) {
        pp_resampler_init(rate);
        size_t next = 0;
        float o[NCH];
        for (uint32_t i = 0; i < frames; i++) {
            const double now = (double)i / rate;
            while (next < nev && ev[next].t <= now) {
                pp_now = ev[next].t;
                pp_handle_midi(ev[next].m[0] & 15, ev[next].m, 3);   /* (the channel is the track) */
                next++;
            }
            pp_out_frame(o);
            float l = o[2 * NT], r = o[2 * NT + 1];
            for (int t = 0; t < NT; t++) { l += o[2 * t]; r += o[2 * t + 1]; }
            pp_wav_frame(mix, l, r);
            if (stems)
                for (int t = 0; t <= NT; t++) pp_wav_frame(stem[t], o[2 * t], o[2 * t + 1]);
        }
    }
    if (mix) fclose(mix);
    for (int t = 0; t <= NT; t++) if (stem[t]) fclose(stem[t]);
    free(ev);
    return ok ? 0 : 1;
}

/* ---------------------------------------------------------------------- JACK */

#ifdef M2K_WITH_JACK
static jack_port_t *pp_midi_in[NT], *pp_out[NCH];
static volatile sig_atomic_t pp_quit;

/* the MIDI of every track, in time order, applied at the frame each falls on */
static int pp_process(jack_nframes_t nframes, void *arg)
{
    jack_client_t *client = arg;
    const jack_nframes_t start = jack_last_frame_time(client);
    const double rate = (double)jack_get_sample_rate(client);
    void *mbuf[NT];
    jack_nframes_t nev[NT], ei[NT];
    jack_midi_event_t ev[NT];
    int have[NT];
    for (int t = 0; t < NT; t++) {
        mbuf[t] = jack_port_get_buffer(pp_midi_in[t], nframes);
        nev[t] = jack_midi_get_event_count(mbuf[t]);
        ei[t] = 0;
        have[t] = nev[t] && jack_midi_event_get(&ev[t], mbuf[t], 0) == 0;
    }
    float *out[NCH];
    for (int c = 0; c < NCH; c++) out[c] = jack_port_get_buffer(pp_out[c], nframes);
    float o[NCH];
    for (jack_nframes_t i = 0; i <= nframes; i++) {
        for (int t = 0; t < NT; t++)
            while (have[t] && (i == nframes || ev[t].time <= i)) {   /* (at the end: those stamped past the period) */
                pp_now = (double)(start + ev[t].time) / rate;
                pp_handle_midi(t, ev[t].buffer, ev[t].size);
                have[t] = ++ei[t] < nev[t] && jack_midi_event_get(&ev[t], mbuf[t], ei[t]) == 0;
            }
        if (i == nframes) break;
        pp_out_frame(o);
        for (int c = 0; c < NCH; c++) out[c][i] = o[c];
    }
    return 0;
}

static void on_signal(int sig) { (void)sig; pp_quit = 1; }
static void on_shutdown(void *arg) { (void)arg; pp_quit = 1; }

static void connect_midi(jack_client_t *c, int t, const char *substr)
{
    const char **ports = jack_get_ports(c, NULL, JACK_DEFAULT_MIDI_TYPE, JackPortIsOutput);
    int found = 0;
    for (int i = 0; ports && ports[i]; i++) {
        if (!strstr(ports[i], substr)) continue;
        if (jack_connect(c, ports[i], jack_port_name(pp_midi_in[t])) == 0) {
            fprintf(stderr, "m2k-jack: track %d MIDI from %s\n", t + 1, ports[i]);
            found = 1;
        }
    }
    if (!found) fprintf(stderr, "m2k-jack: track %d: no MIDI output port matches \"%s\"\n", t + 1, substr);
    jack_free(ports);
}

/* every pair to the first two physical playback ports, as Surge's are: pushpin moves the tracks it uses onto
 * its volume node from there */
static void connect_audio(jack_client_t *c)
{
    const char **ports = jack_get_ports(c, NULL, JACK_DEFAULT_AUDIO_TYPE, JackPortIsPhysical | JackPortIsInput);
    for (int ch = 0; ch < NCH && ports && ports[0]; ch += 2) {
        jack_connect(c, jack_port_name(pp_out[ch]), ports[0]);
        if (ports[1]) jack_connect(c, jack_port_name(pp_out[ch + 1]), ports[1]);
    }
    jack_free(ports);
}

static int run_jack(const char *name, const char *const midi_substr[NT], int audio_connect)
{
    jack_status_t st;
    jack_client_t *c = jack_client_open(name, JackNoStartServer, &st);
    if (!c) { fprintf(stderr, "m2k-jack: no JACK server (status 0x%x)\n", (unsigned)st); return 1; }
    char pn[32];
    for (int t = 0; t < NT; t++) {
        snprintf(pn, sizeof pn, "track%d_midi", t + 1);
        pp_midi_in[t] = jack_port_register(c, pn, JACK_DEFAULT_MIDI_TYPE, JackPortIsInput, 0);
        snprintf(pn, sizeof pn, "track%d_L", t + 1);
        pp_out[2 * t] = jack_port_register(c, pn, JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);
        snprintf(pn, sizeof pn, "track%d_R", t + 1);
        pp_out[2 * t + 1] = jack_port_register(c, pn, JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);
    }
    pp_out[2 * NT] = jack_port_register(c, "fx_L", JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);
    pp_out[2 * NT + 1] = jack_port_register(c, "fx_R", JACK_DEFAULT_AUDIO_TYPE, JackPortIsOutput, 0);
    for (int t = 0; t < NT; t++) if (!pp_midi_in[t]) { fprintf(stderr, "m2k-jack: could not register ports\n"); return 1; }
    for (int ch = 0; ch < NCH; ch++) if (!pp_out[ch]) { fprintf(stderr, "m2k-jack: could not register ports\n"); return 1; }
    pp_resampler_init(jack_get_sample_rate(c));
    jack_set_process_callback(c, pp_process, c);
    jack_on_shutdown(c, on_shutdown, NULL);
    if (jack_activate(c)) { fprintf(stderr, "m2k-jack: could not activate\n"); return 1; }
    fprintf(stderr, "m2k-jack: \"%s\" at %u Hz (core %d Hz), tracks on:", jack_get_client_name(c),
            (unsigned)jack_get_sample_rate(c), M2K_SR);
    for (int t = 0; t < NT; t++) if (pp_enabled[t]) fprintf(stderr, " %d", t + 1);
    fprintf(stderr, "\n");
    if (audio_connect) connect_audio(c);
    for (int t = 0; t < NT; t++) if (midi_substr[t]) connect_midi(c, t, midi_substr[t]);

    signal(SIGINT, on_signal);
    signal(SIGTERM, on_signal);
    while (!pp_quit) usleep(100000);
    jack_client_close(c);
    return 0;
}
#endif

/* ---------------------------------------------------------------------- main */

static void pp_usage(void)
{
    fprintf(stderr,
            "usage: m2k-jack [--name NAME] [--machine N] [--midi-connect TRACK=SUBSTR ...] [--enable 1,2,..|none]\n"
            "                [--no-audio-connect] [--glide-ms MS (20)] [--snap-ms MS (10)]\n"
            "       m2k-jack --render OUT.wav [--rate HZ] [--seconds S] [--machine N] [--script FILE]\n"
            "                [--stems PREFIX] [--stock]\n"
            "                [--trace-param P]   (stderr: samples and track 1's parameter P as the DSP reads it, Q8)\n"
            "                [--sample-step]     (every track a sample at a time: with no feedback it sounds the same)\n"
            "       m2k-jack --list-machines | --describe\n");
}

/* "1,3,8" or "none" into pp_enabled; 0 when it isn't either */
static int pp_parse_enable(const char *s)
{
    for (int t = 0; t < NT; t++) pp_enabled[t] = 0;
    if (!strcmp(s, "none")) return 1;
    while (*s) {
        char *end;
        long t = strtol(s, &end, 10);
        if (end == s || t < 1 || t > NT) return 0;
        pp_enabled[t - 1] = 1;
        s = *end == ',' ? end + 1 : end;
        if (*end && *end != ',') return 0;
    }
    return 1;
}

int main(int argc, char **argv)
{
    const char *name = "M2K", *render_path = NULL, *script = NULL, *stems = NULL;
    const char *midi_substr[NT] = {0};
    unsigned rate = 48000;
    double seconds = 3.0;
    int machine = -1, audio_connect = 1;
    double glide_ms = 20.0, snap_ms = 10.0;
    for (int t = 0; t < NT; t++) { pp_enabled[t] = 1; pp_nrpn_param[t] = -1; pp_nrpn_hi[t] = 127; pp_amp_note[t] = -1; }
    for (int i = 1; i < argc; i++) {
        const char *a = argv[i];
        const int more = i + 1 < argc;
        if (!strcmp(a, "--list-machines")) {
            for (int m = 0; m < M_COUNT; m++) printf("%d\t%s\n", m, MI[m].name);
            return 0;
        } else if (!strcmp(a, "--describe")) {
            pp_engine_init(0);
            pp_describe();
            return 0;
        } else if (!strcmp(a, "--name") && more) name = argv[++i];
        else if (!strcmp(a, "--machine") && more) machine = atoi(argv[++i]);
        else if (!strcmp(a, "--midi-connect") && more) {
            const char *v = argv[++i];
            char *end;
            long t = strtol(v, &end, 10);
            if (end == v || *end != '=' || t < 1 || t > NT || !end[1]) {
                fprintf(stderr, "m2k-jack: --midi-connect takes TRACK=SUBSTR, TRACK 1-%d\n", NT);
                return 2;
            }
            midi_substr[t - 1] = end + 1;
        } else if (!strcmp(a, "--enable") && more) {
            if (!pp_parse_enable(argv[++i])) { fprintf(stderr, "m2k-jack: --enable takes 1-%d, comma separated, or none\n", NT); return 2; }
        } else if (!strcmp(a, "--no-audio-connect")) audio_connect = 0;
        else if (!strcmp(a, "--glide-ms") && more) glide_ms = atof(argv[++i]);
        else if (!strcmp(a, "--snap-ms") && more) snap_ms = atof(argv[++i]);
        else if (!strcmp(a, "--render") && more) render_path = argv[++i];
        else if (!strcmp(a, "--rate") && more) rate = (unsigned)atoi(argv[++i]);
        else if (!strcmp(a, "--seconds") && more) seconds = atof(argv[++i]);
        else if (!strcmp(a, "--script") && more) script = argv[++i];
        else if (!strcmp(a, "--stems") && more) stems = argv[++i];
        else if (!strcmp(a, "--stock")) pp_stock = 1;
        else if (!strcmp(a, "--trace-param") && more) pp_trace_param = atoi(argv[++i]);
        else if (!strcmp(a, "--sample-step")) pp_step_all = 1;
        else { pp_usage(); return 2; }
    }
    if (machine >= M_COUNT) { fprintf(stderr, "m2k-jack: machine %d out of range (0-%d)\n", machine, M_COUNT - 1); return 2; }
    if (rate < 8000 || rate > 384000) { fprintf(stderr, "m2k-jack: bad rate %u\n", rate); return 2; }
    if (glide_ms < 0 || snap_ms < 0) { fprintf(stderr, "m2k-jack: --glide-ms and --snap-ms are 0 or more\n"); return 2; }
    if (pp_trace_param >= P_COUNT) { fprintf(stderr, "m2k-jack: --trace-param is 0-%d\n", P_COUNT - 1); return 2; }

    pp_set_glide(glide_ms);
    pp_snap = (uint32_t)(snap_ms * 0.001 * M2K_SR);
    pp_engine_init(machine);
    if (render_path) return pp_render(render_path, rate, seconds, script, stems);
#ifdef M2K_WITH_JACK
    return run_jack(name, midi_substr, audio_connect);
#else
    (void)name; (void)midi_substr; (void)audio_connect;
    fprintf(stderr, "m2k-jack: built without JACK; only --render, --list-machines and --describe work\n");
    return 1;
#endif
}
