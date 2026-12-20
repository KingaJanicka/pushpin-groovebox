"""Stopping the app cleanly however it's stopped.

On the Pi, systemd stops the pushpin service with SIGTERM, which Python
otherwise answers by exiting on the spot: none of app.py's exit handling (which
catches KeyboardInterrupt, i.e. Ctrl-C) ran, so sequences and the SCALE page
weren't saved. ``install_sigterm_handler`` makes SIGTERM take that same path.
"""
from __future__ import annotations

import logging
import os
import signal
import sys

logger = logging.getLogger(__name__)


def _raise_keyboard_interrupt(signum, frame):
    # A second SIGTERM while we save would interrupt the save; ignore it
    # (systemd still SIGKILLs after its stop timeout if exiting hangs).
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    raise KeyboardInterrupt


def install_sigterm_handler() -> None:
    """SIGTERM stops the app the way Ctrl-C does. Call from the main thread."""
    signal.signal(signal.SIGTERM, _raise_keyboard_interrupt)


def save_on_exit(app) -> None:
    """Keep each track's sequence (in the clip it's on), the SCALE page, and each
    mono2k track's sound (autosaved only every few seconds while running, so a
    sound changed just before stopping was lost), the master bus's and the MNM
    Reverb's knobs, and the clips, presets, volumes and mutes it was left on."""
    try:
        app.metro_sequencer_mode.save_state()
    except Exception as e:
        logger.warning('Could not save state on exit: %s', e)
    try:
        app.preset_selection_mode.autosave_m2k(force=True)
    except Exception as e:
        logger.warning('Could not save the mono2k sounds on exit: %s', e)
    try:
        app.master_bus.save()
    except Exception as e:
        logger.warning('Could not save the master bus on exit: %s', e)
    try:
        app.m2k_reverb.save()
    except Exception as e:
        logger.warning('Could not save the MNM Reverb on exit: %s', e)
    try:
        app.session.save()
    except Exception as e:
        logger.warning('Could not save the session on exit: %s', e)


def exit_after_crash() -> None:
    """Exit with an error even though other threads are still running. systemd
    then stops the synths started with the app, and starts it again
    (Restart=on-failure)."""
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(1)
