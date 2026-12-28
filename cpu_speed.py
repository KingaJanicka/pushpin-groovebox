"""Keeps the Pi's CPU at full speed while Pushpin runs.

The image's default, ondemand, slows the cores down when the load is light and
speeds them up again when it grows. Each change can hold up a block of audio
for a moment, and a late block is a click. "performance" keeps every core at
its top speed: on a Pi 5 that's 2.4 GHz, which it holds anyway while a set
plays, at about 50 °C.

Changing it needs root, which the image's pushpin user has through sudo
without a password (as wifi.py uses). Anywhere else, such as a computer used
for development, nothing changes and Pushpin runs as before.
"""
from __future__ import annotations

import glob
import logging
import os
import subprocess

logger = logging.getLogger(__name__)

POLICIES = "/sys/devices/system/cpu/cpufreq/policy*"
WANTED = "performance"


def read(path: str) -> str:
    with open(path) as f:
        return f.read().strip()


def hold_full_speed(policies: str = POLICIES) -> bool:
    """Sets every CPU policy to "performance". Returns whether all of them are."""
    found = sorted(glob.glob(policies))
    if not found:
        return False                       # not a Linux with cpufreq: nothing to do
    ok = True
    for policy in found:
        governor = os.path.join(policy, "scaling_governor")
        try:
            if read(governor) == WANTED:
                continue
            if WANTED not in read(os.path.join(policy, "scaling_available_governors")).split():
                logger.warning("%s can't run at a fixed full speed: it stays as it is", policy)
                ok = False
                continue
            done = subprocess.run(["sudo", "-n", "tee", governor], input=WANTED, capture_output=True,
                                  text=True, timeout=10)
            if done.returncode or read(governor) != WANTED:
                logger.warning("Couldn't keep %s at full speed: %s", policy,
                               (done.stderr or done.stdout).strip() or "it didn't change")
                ok = False
            else:
                logger.info("%s now runs at full speed (%s)", policy, WANTED)
        except (OSError, subprocess.SubprocessError) as e:
            logger.warning("Couldn't keep %s at full speed: %s", policy, e)
            ok = False
    return ok
