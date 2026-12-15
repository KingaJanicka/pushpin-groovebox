"""The Push's display while the app starts, and on a fresh image's first boot."""
import threading
from unittest.mock import MagicMock

import numpy
import pytest

import startup_screen
from app import PyshaApp
from startup_screen import (
    FIRST_BOOT_TIMEOUT,
    RESTART_TIMEOUT,
    SKIP_FIRST_BOOT_ENV,
    FirstBootScreen,
    StartupScreen,
    draw_first_boot,
    draw_progress,
    first_boot_pending,
    run_first_boot,
    wait_for_first_boot,
)
from user_interface.recording_context import RecordingContext

W, H = 960, 160


def texts(commands):
    return [c[1] for c in commands if c[0] == "show_text"]


def boxes(commands):
    return [c[1:] for c in commands if c[0] == "rectangle"]


def progress(fraction, elapsed=0.0):
    ctx = RecordingContext()
    draw_progress(ctx, W, H, "Loading", fraction, elapsed)
    return ctx.commands


# --------------------------------------------------------------- the pictures

def test_progress_shows_the_stage_and_fills_the_bar():
    assert "Loading" in texts(progress(0.5))
    _, track, bar = boxes(progress(0.5))
    assert bar[2] == pytest.approx(track[2] / 2)


@pytest.mark.parametrize("fraction,filled", [(-1, 0.0), (2, 1.0)])
def test_progress_bar_stays_inside_its_track(fraction, filled):
    _, track, bar = boxes(progress(fraction))
    assert bar[2] == pytest.approx(track[2] * filled)


def test_a_slow_start_says_so():
    assert not any("longer than usual" in t for t in texts(progress(0.5, elapsed=59)))
    assert any("longer than usual" in t for t in texts(progress(0.5, elapsed=61)))


@pytest.mark.parametrize("elapsed", [0, 1.5, 2.99, 3, 125])
def test_first_boot_says_not_to_unplug_and_its_block_stays_on_the_bar(elapsed):
    ctx = RecordingContext()
    draw_first_boot(ctx, W, H, False, elapsed)
    assert any("Don't unplug" in t for t in texts(ctx.commands))
    _, track, block = boxes(ctx.commands)
    assert track[0] <= block[0] and block[0] + block[2] <= track[0] + track[2] + 0.01


def test_first_boot_shows_the_time_so_far_and_the_restart():
    ctx = RecordingContext()
    draw_first_boot(ctx, W, H, True, 125)
    assert "2:05" in texts(ctx.commands)
    assert "Restarting..." in texts(ctx.commands)


# ---------------------------------------------------------------- the thread

def test_frames_go_to_the_push_from_a_thread_until_stopped():
    display, push, drawn = MagicMock(), MagicMock(), threading.Event()
    frame = numpy.zeros((W, H), dtype=numpy.uint16)
    display.get_frame.return_value = frame
    threads = set()

    def display_frame(*args, **kwargs):
        threads.add(threading.current_thread())
        drawn.set()

    push.display.display_frame.side_effect = display_frame
    screen = StartupScreen(display, push)
    screen.stage("Starting the synths", 0.3)
    screen.start()
    assert drawn.wait(5)
    screen.stop()

    assert "Starting the synths" in texts(display.submit.call_args[0][0])
    assert threading.current_thread() not in threads
    count = push.display.display_frame.call_count
    assert not any(t.is_alive() for t in threads)      # nothing left that could draw
    assert push.display.display_frame.call_count == count


def test_no_frame_rendered_yet_sends_nothing():
    display, push = MagicMock(), MagicMock()
    display.get_frame.return_value = None
    StartupScreen(display, push).show_frame()
    push.display.display_frame.assert_not_called()


def test_a_drawing_error_does_not_stop_the_app_starting():
    display = MagicMock()
    display.submit.side_effect = RuntimeError("no display")
    screen = StartupScreen(display, MagicMock())
    screen.start()
    screen.stop()      # doesn't raise or hang


def test_stop_without_start():
    StartupScreen(MagicMock(), MagicMock()).stop()


# ------------------------------------------------------------------- the app

def test_app_without_a_startup_screen_ignores_stages():
    """The browser demo, which has no threads, builds the app without one."""
    app = PyshaApp.__new__(PyshaApp)
    app.startup_stage("Loading", 0.1)
    app.finish_startup()


def test_finish_startup_stops_the_screen_once():
    app = PyshaApp.__new__(PyshaApp)
    screen = app.startup_screen = MagicMock()
    app.startup_stage("Connecting audio", 0.6)
    screen.stage.assert_called_once_with("Connecting audio", 0.6)
    app.finish_startup()
    app.finish_startup()      # run_loop is entered again if it ever returns
    screen.stop.assert_called_once_with()


# ---------------------------------------------------------------- first boot

class Clock:
    """Time that only passes in sleep(); ``events`` run when it reaches them."""

    def __init__(self, events=None):
        self.now, self.events = 0.0, dict(events or {})

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        for at in [t for t in self.events if t <= self.now]:
            self.events.pop(at)()


@pytest.fixture
def marker(tmp_path, monkeypatch):
    monkeypatch.delenv(SKIP_FIRST_BOOT_ENV, raising=False)
    path = tmp_path / "sdm-firstboot.service"
    path.touch()
    return path


def test_first_boot_pending_until_the_restart(marker, tmp_path, monkeypatch):
    running = tmp_path / "pushpin-first-boot"
    assert first_boot_pending(str(marker), str(running))
    running.touch()
    marker.unlink()                  # setup done, the restart still to come
    assert first_boot_pending(str(marker), str(running))
    monkeypatch.setenv(SKIP_FIRST_BOOT_ENV, "1")
    assert not first_boot_pending(str(marker), str(running))
    monkeypatch.delenv(SKIP_FIRST_BOOT_ENV)
    running.unlink()                 # /run is empty after the restart
    assert not first_boot_pending(str(marker), str(running))


def test_says_restarting_once_the_setup_is_done(marker):
    screen = FirstBootScreen(MagicMock(), MagicMock())
    clock = Clock({30: marker.unlink})
    wait_for_first_boot(screen, str(marker), clock, clock.sleep)
    assert screen.restarting
    assert clock.now == pytest.approx(30 + RESTART_TIMEOUT)


def test_gives_up_on_a_setup_that_never_finishes(marker):
    screen = FirstBootScreen(MagicMock(), MagicMock())
    clock = Clock()
    wait_for_first_boot(screen, str(marker), clock, clock.sleep)
    assert not screen.restarting
    assert clock.now == pytest.approx(FIRST_BOOT_TIMEOUT)


def test_starts_the_app_afresh_if_the_restart_never_comes(monkeypatch):
    monkeypatch.setenv(SKIP_FIRST_BOOT_ENV, "")
    monkeypatch.setattr(startup_screen, "wait_for_first_boot", lambda screen: None)
    display, push, execv = MagicMock(), MagicMock(), MagicMock()
    display.get_frame.return_value = None
    monkeypatch.setattr(startup_screen.os, "execv", execv)
    run_first_boot(lambda: display, lambda: push)
    display.stop.assert_called_once_with()
    push.f_stop.set.assert_called_once_with()
    execv.assert_called_once()
    assert not first_boot_pending(__file__, __file__)      # the new process won't wait again


def test_the_restart_stops_the_first_boot_screen(monkeypatch):
    """SIGTERM arrives as KeyboardInterrupt (shutdown.py)."""
    def restart(screen):
        raise KeyboardInterrupt

    monkeypatch.setattr(startup_screen, "wait_for_first_boot", restart)
    display, push, execv = MagicMock(), MagicMock(), MagicMock()
    display.get_frame.return_value = None
    monkeypatch.setattr(startup_screen.os, "execv", execv)
    with pytest.raises(KeyboardInterrupt):
        run_first_boot(lambda: display, lambda: push)
    display.stop.assert_called_once_with()
    execv.assert_not_called()
