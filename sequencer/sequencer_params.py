from __future__ import annotations

from dataclasses import dataclass

# Seq Steps / Main Steps value meaning "INF": that loop never resets.
INF_STEPS = 0

# An empty clip's timing (SequencerMetro.timing): how many pages it plays, Seq
# Time Scale in 32nds, Seq Steps, and whether Main Steps starts the clip over.
DEFAULT_TIMING = {"pages": 1, "seq_time_scale": 4, "seq_steps": INF_STEPS, "main_reset": True}


@dataclass(frozen=True)
class SequencerParams:
    """Immutable snapshot of UI-owned state consumed by the sequencer.

    The asyncio event loop writes a fresh instance each frame via
    MetroSequencerMode.refresh_sequencer_params().  The MIDI clock thread
    reads self.params once per tick and holds the reference for the
    duration of that tick — CPython reference assignment is atomic under
    the GIL, so no explicit lock is required.

    Keeping this frozen (immutable) means the MIDI clock thread can never
    accidentally write back through it.
    """

    sequencer_is_playing: bool = False
    gate_track_active: bool = True
    # Muted pitch track: the note keeps the last played pitch (octave still moves).
    pitch_track_active: bool = True
    # Muted octave track: the note keeps the last played octave (pitch still moves).
    octave_track_active: bool = True
    # Muted velocity track: the note keeps the last played velocity.
    velocity_track_active: bool = True
    # Muted mutes/skips track: every step plays, nothing is skipped.
    mutes_skips_track_active: bool = True
    # Muted lock-scale track: p-locks keep the last scaling used.
    lock_scale_track_active: bool = True

    # Gate length in beats (controls[0].value)
    gate_len: float = 1.0

    # The clip's time subdivision (controls[3] menu value)
    seq_time_scale: int = 1

    # Number of steps in the clip's pattern (controls[4]);
    # INF_STEPS = the track never jumps back to its first step
    pattern_len: int = 16

    # Whether the main pattern resets this clip (controls[5])
    main_reset: bool = True

    # SequencerMetro.clip_loads when these were read: a new number means the
    # timing above is another clip's
    clip_loads: int = 0

    # Global pattern time subdivision (controls[6])
    main_seq_time_scale: int = 1

    # Global pattern length in steps (controls[7]); INF_STEPS = the main
    # pattern never resets any track
    main_pattern_len: int = 64
