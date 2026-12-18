"""What the Push 2's display shows before the app's main loop is drawing.

* ``StartupScreen``: a progress bar with the stage the app is at, on every start.
* ``run_first_boot``: on a freshly flashed Pi, sdm's first-boot service sets the
  system up and then restarts it. Starting the synths just to be killed by that
  restart only slows it down, so the app shows a "setting up" page instead.

The Push blanks its display when no frames arrive for a couple of seconds, and
loading blocks the main thread for longer than that, so frames are sent from a
thread. Only one thread may talk to the display: ``stop()`` (which waits for the
thread) comes before the main loop draws its first frame.
"""
from __future__ import annotations

import logging
import os
import sys
import threading
import time
from typing import Any, Callable

import cairo
import push2_python.constants

import definitions
from user_interface.recording_context import RecordingContext

logger = logging.getLogger("startup_screen")

# sdm's first-boot service is enabled by this link; it removes it when its setup is
# done, seconds before it restarts the Pi. (sdm has a marker file of its own, but
# in a folder that only root can read.)
FIRST_BOOT_SERVICE = "/etc/systemd/system/multi-user.target.wants/sdm-firstboot.service"
# Made during that setup (scripts/image/setup_full_with_backports.sh) and gone with
# the restart: it still says "first boot" if the setup is done before we look
FIRST_BOOT_RUNNING = "/run/pushpin-first-boot"
# Set when the app is started again after giving up on the first-boot restart
SKIP_FIRST_BOOT_ENV = "PUSHPIN_SKIP_FIRST_BOOT"
# If the first-boot service hangs, start the app anyway after this long...
FIRST_BOOT_TIMEOUT = 600.0
# ...or this long after it finished, if the restart never comes
RESTART_TIMEOUT = 120.0

FRAME_INTERVAL = 0.1
SLOW_START_SECONDS = 60.0

MARGIN = 40
BAR_Y, BAR_H = 112, 10


def _text(ctx: Any, y: float, text: str, size: float, color: str) -> None:
    ctx.set_source_rgb(*definitions.get_color_rgb_float(color))
    ctx.select_font_face("Arial", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
    ctx.set_font_size(size)
    ctx.move_to(MARGIN, y)
    ctx.show_text(text)


def _box(ctx: Any, x: float, y: float, w: float, h: float, color: str) -> None:
    ctx.set_source_rgb(*definitions.get_color_rgb_float(color))
    ctx.rectangle(x, y, w, h)
    ctx.fill()


def draw_progress(ctx: Any, w: int, h: int, stage: str, fraction: float, elapsed: float) -> None:
    """The app is starting: the stage it's at and how far along that is."""
    _box(ctx, 0, 0, w, h, definitions.BLACK)
    _text(ctx, 52, "Pushpin", 30, definitions.WHITE)
    _text(ctx, 88, stage, 20, definitions.WHITE)
    bar_w = w - 2 * MARGIN
    _box(ctx, MARGIN, BAR_Y, bar_w, BAR_H, definitions.GRAY_DARK)
    _box(ctx, MARGIN, BAR_Y, bar_w * min(max(fraction, 0.0), 1.0), BAR_H, definitions.GREEN)
    if elapsed >= SLOW_START_SECONDS:
        _text(ctx, 146, "This is taking longer than usual", 16, definitions.GRAY_LIGHT)


def draw_first_boot(ctx: Any, w: int, h: int, restarting: bool, elapsed: float) -> None:
    """A fresh image's one-time setup. How long it takes isn't known, so a block
    moves along the bar, which also shows that the Pi hasn't frozen."""
    _box(ctx, 0, 0, w, h, definitions.BLACK)
    _text(ctx, 52, "Restarting..." if restarting else "Setting up for the first time", 30, definitions.WHITE)
    _text(ctx, 88, "Don't unplug. Pushpin will restart by itself.", 20, definitions.WHITE)
    bar_w = w - 2 * MARGIN
    block_w = bar_w / 6
    _box(ctx, MARGIN, BAR_Y, bar_w, BAR_H, definitions.GRAY_DARK)
    _box(ctx, MARGIN + (bar_w - block_w) * (elapsed / 3 % 1.0), BAR_Y, block_w, BAR_H, definitions.GREEN)
    _text(ctx, 146, f"{int(elapsed) // 60}:{int(elapsed) % 60:02d}", 16, definitions.GRAY_LIGHT)


class Screen:
    """Sends what ``draw(ctx, w, h, elapsed)`` draws to the Push from a thread."""

    def __init__(self, display_process: Any, push: Any, clock: Callable[[], float] = time.monotonic) -> None:
        self._display_process = display_process
        self._push = push
        self._clock = clock
        self._started = clock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def draw(self, ctx: Any, w: int, h: int, elapsed: float) -> None:
        raise NotImplementedError

    def show_frame(self) -> None:
        ctx = RecordingContext()
        self.draw(ctx, push2_python.constants.DISPLAY_LINE_PIXELS,
                  push2_python.constants.DISPLAY_N_LINES, self._clock() - self._started)
        self._display_process.submit(ctx.commands)
        frame = self._display_process.get_frame()
        if frame is not None:
            # Looks for the Push itself while there is none (rate limited)
            self._push.display.display_frame(
                frame, input_format=push2_python.constants.FRAME_FORMAT_RGB565
            )

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.show_frame()
            except Exception:
                # Only a picture: never let it get in the way of starting
                logger.exception("Could not draw the startup screen")
                return
            self._stop.wait(FRAME_INTERVAL)

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="StartupScreen", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
            self._thread = None


class StartupScreen(Screen):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._progress = ("Loading", 0.0)

    def stage(self, text: str, fraction: float) -> None:
        self._progress = (text, fraction)

    def draw(self, ctx: Any, w: int, h: int, elapsed: float) -> None:
        draw_progress(ctx, w, h, *self._progress, elapsed)


class FirstBootScreen(Screen):
    restarting = False

    def draw(self, ctx: Any, w: int, h: int, elapsed: float) -> None:
        draw_first_boot(ctx, w, h, self.restarting, elapsed)


def first_boot_pending(service: str = FIRST_BOOT_SERVICE, running: str = FIRST_BOOT_RUNNING) -> bool:
    """Is this the first boot of a fresh image, about to end in a restart?"""
    return not os.environ.get(SKIP_FIRST_BOOT_ENV) and (
        os.path.lexists(service) or os.path.exists(running))


def wait_for_first_boot(
    screen: Any,
    service: str = FIRST_BOOT_SERVICE,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Wait for the first-boot service to finish and restart the Pi. Normally the
    restart ends this (SIGTERM); it only returns if that never comes."""
    deadline = clock() + FIRST_BOOT_TIMEOUT
    while os.path.lexists(service):
        if clock() >= deadline:
            logger.warning("First-boot setup still not done after %.0f s; starting anyway", FIRST_BOOT_TIMEOUT)
            return
        sleep(0.5)
    screen.restarting = True
    sleep(RESTART_TIMEOUT)
    logger.warning("The Pi did not restart after its first-boot setup; starting anyway")


def run_first_boot(make_display_process: Callable[[], Any], make_push: Callable[[], Any]) -> None:
    """Show the first-boot page until the Pi restarts, or else start the app."""
    logger.info('First boot: waiting for the system to finish its setup and restart')
    display_process = make_display_process()
    display_process.start()
    push = make_push()
    screen = FirstBootScreen(display_process, push)
    screen.start()
    try:
        wait_for_first_boot(screen)
    finally:
        screen.stop()
        push.f_stop.set()
        display_process.stop()
    # A new process, so that this one's hold on the Push is gone
    os.environ[SKIP_FIRST_BOOT_ENV] = "1"
    os.execv(sys.executable, [sys.executable, *sys.argv])
