"""The Wi-Fi menu (Setup -> About -> WI-FI): pick a network, type its password.

Up/Down or the first knob move through the list, SELECT joins, SETUP goes back.
A fresh image's Wi-Fi is blocked until it knows which country it's in (the law
on radio channels differs), so without one the menu opens on the countries.

The commands behind it (wifi.py) take seconds: each runs in a thread, one at a
time, and the buttons that start one do nothing until it's done.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable

import push2_python

import definitions
import wifi
from modes.rename_mode import PASSWORD_KEYBOARD
from user_interface.display_utils import draw_text_at, show_title

logger = logging.getLogger(__name__)

B = push2_python.constants
ROWS = 5                          # list rows on the display
LIST_WIDTH = 590
FIRST_COUNTRY = "GB"              # where the country list opens


class WifiMode(definitions.PyshaMode):
    networks: list[wifi.Network] = []
    countries: list[tuple[str, str]] = []
    status = wifi.Status()
    country = ""
    ssh = False
    message = ""
    picking_country = False
    cursor = 0
    _thread: threading.Thread | None = None

    def get_settings_to_save(self) -> dict[str, Any]:
        return {}

    # ------------------------------------------------------- opening, closing

    def open(self) -> None:
        self.message = ""
        self.picking_country = False
        self.cursor = 0
        if not self.app.is_mode_active(self):
            self.app.active_modes = self.app.active_modes + [self]
        self.work("Looking for networks", self.look)

    def close(self) -> None:
        if self.app.is_mode_active(self):
            self.app.active_modes = [m for m in self.app.active_modes if m != self]

    # ---------------------------------------------------------------- the work

    @property
    def busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def work(self, message: str, job: Callable[[], str | None]) -> None:
        """Run ``job`` in a thread; what it returns, or its error, is then the message."""
        if self.busy:
            return
        self.message = message

        def run() -> None:
            try:
                self.message = job() or ""
            except wifi.WifiError as e:
                self.message = str(e)
            except Exception as e:
                logger.warning('Wi-Fi menu: %s', repr(e))
                self.message = "That didn't work"

        self._thread = threading.Thread(target=run, name="Wifi", daemon=True)
        try:
            self._thread.start()
        except RuntimeError:      # the browser demo has no threads
            self._thread = None
            self.message = wifi.NOT_HERE

    def look(self) -> str | None:
        """Everything the menu shows."""
        self.country = wifi.country()
        self.status = wifi.status()
        self.ssh = wifi.ssh_on()
        if not self.country:
            self.show_countries()
            return "Wi-Fi is off until it knows which country this Pi is in"
        if wifi.wifi_device()[1] == "unavailable":
            wifi.turn_on()
        networks = wifi.scan()
        if not networks:          # just turned on: the first scan can come too early
            time.sleep(3)
            networks = wifi.scan()
        self.show_networks(networks)
        return None if networks else "No networks found"

    def show_networks(self, networks: list[wifi.Network]) -> None:
        """Replace the list, keeping the highlight on the same network."""
        was = self.networks[self.cursor].ssid if not self.picking_country and self.cursor < len(self.networks) else None
        self.networks, self.picking_country = networks, False
        self.cursor = next((i for i, n in enumerate(networks) if n.ssid == was), 0)

    def show_countries(self) -> None:
        self.countries = wifi.countries()
        codes = [code for code, _ in self.countries]
        start = self.country or FIRST_COUNTRY
        self.cursor = codes.index(start) if start in codes else 0
        self.picking_country = True

    def set_country(self, code: str) -> str | None:
        wifi.set_country(code)
        self.picking_country = False
        self.cursor = 0
        return self.look()

    def join(self, network: wifi.Network, password: str | None = None) -> str:
        try:
            wifi.join(network, password)
        except wifi.WrongPassword as e:
            # Back to typing it, on the main loop
            self.app.queue.append(self.ask_again(network, password or "", str(e)))
            raise
        self.status = wifi.status_once_connected()
        self.show_networks(wifi.scan())
        return f"Connected to {network.ssid}"

    async def ask_again(self, network: wifi.Network, password: str, message: str) -> None:
        if self.app.is_mode_active(self):
            self.ask_password(network, password, message)

    def ask_password(self, network: wifi.Network, password: str = "", message: str = "") -> None:
        def confirm(text: str) -> str | None:
            problem = wifi.check_password(text)
            if problem is None:
                self.work(f"Connecting to {network.ssid}", lambda: self.join(network, text))
            return problem

        self.app.rename_mode.start(
            f"Password for {network.ssid}", password, confirm, cancel_button=B.BUTTON_SETUP,
            keyboard=PASSWORD_KEYBOARD, max_length=64)
        self.app.rename_mode.message = message

    # ------------------------------------------------------------- the buttons

    def select(self) -> None:
        if self.picking_country:
            if self.countries:
                code, name = self.countries[self.cursor]
                self.work(f"Setting up Wi-Fi for {name}", lambda: self.set_country(code))
            return
        network = self.networks[self.cursor]
        if network.uuid or not network.secured:
            self.work(f"Connecting to {network.ssid}", lambda: self.join(network))
        else:
            self.ask_password(network)

    def forget(self) -> None:
        network = self.networks[self.cursor]

        def job() -> str:
            wifi.forget(network.uuid)
            self.status = wifi.status()
            self.show_networks(wifi.scan())
            return f"Forgot {network.ssid}"

        self.work(f"Forgetting {network.ssid}", job)

    def toggle_ssh(self) -> None:
        on = not self.ssh

        def job() -> str:
            wifi.set_ssh(on)
            self.ssh = wifi.ssh_on()
            return "SSH is on: people on this network can log in" if self.ssh else "SSH is off"

        self.work("Turning SSH " + ("on" if on else "off"), job)

    def pick_country(self) -> str | None:
        self.show_countries()
        return "Choose the country this Pi is in"

    def move(self, step: int) -> None:
        length = len(self.countries if self.picking_country else self.networks)
        if length:
            self.cursor = min(max(self.cursor + step, 0), length - 1)

    # Playback carries on while you're here
    KEEP_LIGHTS = (B.BUTTON_PLAY, B.BUTTON_STOP)

    def lit(self) -> dict[str, str]:
        """The buttons that do something right now, with their colors. Only these
        light up, and only these work."""
        lit = {B.BUTTON_SETUP: definitions.RED}
        if self.busy:
            return lit
        usable = [B.BUTTON_UPPER_ROW_4]
        length = len(self.countries if self.picking_country else self.networks)
        if self.cursor > 0:
            usable.append(B.BUTTON_UP)
        if self.cursor < length - 1:
            usable.append(B.BUTTON_DOWN)
        if self.picking_country:
            if length:
                usable.append(B.BUTTON_SELECT)
        else:
            usable += [B.BUTTON_UPPER_ROW_1, B.BUTTON_UPPER_ROW_3]
            network = self.networks[self.cursor] if self.cursor < length else None
            if network and network.uuid:
                usable.append(B.BUTTON_UPPER_ROW_2)
            if network and network.supported and not network.active:
                usable.append(B.BUTTON_SELECT)
        return {**lit, **dict.fromkeys(usable, definitions.WHITE)}

    def on_button_pressed(self, button_name: str) -> bool | None:
        if button_name in self.KEEP_LIGHTS:
            return None
        if button_name not in self.lit():
            return True
        if button_name == B.BUTTON_SETUP:
            if self.picking_country and self.country and not self.busy:
                self.picking_country, self.cursor, self.message = False, 0, ""
            else:
                self.close()
        elif button_name == B.BUTTON_UP:
            self.move(-1)
        elif button_name == B.BUTTON_DOWN:
            self.move(1)
        elif button_name == B.BUTTON_SELECT:
            self.select()
        elif button_name == B.BUTTON_UPPER_ROW_1:
            self.work("Looking for networks", self.look)
        elif button_name == B.BUTTON_UPPER_ROW_2:
            self.forget()
        elif button_name == B.BUTTON_UPPER_ROW_3:
            self.work("", self.pick_country)
        elif button_name == B.BUTTON_UPPER_ROW_4:
            self.toggle_ssh()
        return True

    def on_button_released(self, button_name: str) -> bool | None:
        return None if button_name in self.KEEP_LIGHTS else True

    def on_encoder_rotated(self, encoder_name: str, increment: int) -> bool:
        if encoder_name == B.ENCODER_TRACK1_ENCODER and not self.busy:
            self.move(increment)
        return True

    # ----------------------------------------------------------------- drawing

    def rows(self) -> list[tuple[str, str]]:
        """(text, note on its right) of every line in the list."""
        if self.picking_country:
            return [(name, code) for code, name in self.countries]
        return [(n.ssid, "connected" if n.active else "not supported" if not n.supported else
                 f"{'saved' if n.uuid else 'password' if n.secured else 'open'}   {n.signal}%")
                for n in self.networks]

    def update_display(self, ctx: Any, w: int, h: int) -> None:
        ctx.set_source_rgb(0, 0, 0)
        ctx.rectangle(0, 0, w, h)
        ctx.fill()
        part = w // 8
        white, black = (1, 1, 1), (0, 0, 0)
        gray = definitions.get_color_rgb_float(definitions.GRAY_LIGHT)
        dark = definitions.get_color_rgb_float(definitions.GRAY_DARK)
        lit = self.lit()
        for i, (button, title) in enumerate((
                (B.BUTTON_UPPER_ROW_1, "RESCAN"), (B.BUTTON_UPPER_ROW_2, "FORGET"),
                (B.BUTTON_UPPER_ROW_3, f"COUNTRY: {self.country or '?'}"),
                (B.BUTTON_UPPER_ROW_4, f"SSH: {'ON' if self.ssh else 'OFF'}"))):
            show_title(ctx, i * part, h, title, white if button in lit else dark)

        rows = self.rows()
        first = min(max(self.cursor - ROWS // 2, 0), max(len(rows) - ROWS, 0))
        for line, (text, note) in enumerate(rows[first:first + ROWS]):
            y = 30 + line * 20
            selected = first + line == self.cursor
            if selected:
                ctx.set_source_rgb(*definitions.get_color_rgb_float(definitions.YELLOW))
                ctx.rectangle(0, y, LIST_WIDTH, 19)
                ctx.fill()
            draw_text_at(ctx, 3, y + 15, text[:34], 16, black if selected else white)
            draw_text_at(ctx, 410, y + 15, note, 14, black if selected else gray)

        x = LIST_WIDTH + 20
        if self.picking_country:
            for line, text in enumerate(("Find your country: turn the first knob", "(the quickest), or press Up and Down.",
                                         "Then press SELECT to go on.")):
                draw_text_at(ctx, x, 50 + line * 22, text, 16, white)
        elif self.status.ssid:
            draw_text_at(ctx, x, 45, f"Connected to {self.status.ssid}"[:36], 16, white)
            draw_text_at(ctx, x, 65, self.status.address, 16, gray)
        else:
            draw_text_at(ctx, x, 45, "Not connected", 16, white)
        if self.ssh and not self.picking_country:
            draw_text_at(ctx, x, 95, "SSH on: anyone on your network who knows", 13, gray)
            draw_text_at(ctx, x, 111, "this Pi's password can control it", 13, gray)
        draw_text_at(ctx, 3, 150, self.message or "First knob or Up/Down choose   SELECT join   SETUP back", 16,
                     white if self.message else gray)
