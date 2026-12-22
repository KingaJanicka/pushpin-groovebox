"""The web page: manage the set from a browser on the same network (#180).

Off until WEB PAGE is pressed on Settings' About page, and off again after a
restart. Every Pushpin image has the same login, so being on the network isn't
enough: the page asks once for the code the Push shows, and each time the page
is turned on there's a new code and every browser has to ask again.
"""
from __future__ import annotations

import asyncio
import logging
import math
import os
import secrets
import socket
import time
from typing import Any, Callable

import definitions
import shutdown
import updater
from web_page import actions, backup, sequence, sound
from web_page.http_server import HTTPError, Request, Response, Server

log = logging.getLogger(__name__)

PORT = 8080
CODE_DIGITS = 6
COOKIE = "pushpin_web"
# Wrong codes: this many, then no more tries for LOCKOUT_SECONDS
MAX_WRONG_CODES = 5
LOCKOUT_SECONDS = 60.0
MAX_UPLOAD_BYTES = 64 * 1024 * 1024
PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")


def local_address() -> str | None:
    """This machine's address on the network: the one it would reach the
    internet from (a UDP "connect" sends nothing)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except OSError:
        return None


def restart_app() -> None:
    """As SW UPDATE does: under systemd exit and be started again, else exec."""
    if os.environ.get("INVOCATION_ID"):
        shutdown.exit_after_crash()
    from modes.settings_mode import restart_program
    restart_program()


class WebPage:
    def __init__(self, app: Any, port: int = PORT, clock: Callable[[], float] = time.monotonic,
                 areas: Callable[[], list[backup.Area]] = backup.areas,
                 restart: Callable[[], None] = restart_app) -> None:
        self.app = app
        self.port = port
        self.clock = clock
        self.areas = areas
        self.restart = restart
        self.server: Server | None = None
        self.code: str | None = None
        self.sessions: set[str] = set()
        self.wrong_codes = 0
        self.locked_until = 0.0
        self.problem: str | None = None       # why it couldn't start
        self.address: str | None = None
        self.restoring = False
        self._starting = False
        self._version: str | None = None

    # ------------------------------------------------------------- on and off

    @property
    def on(self) -> bool:
        return self.server is not None and self.server.running

    def toggle(self) -> None:
        """WEB PAGE on the About page."""
        if self.on:
            self.stop()
            self.app.add_display_notification("Web page off")
        elif not self._starting:
            self._starting = True
            self.app.queue.append(self.start())

    async def start(self) -> None:
        self.problem = None
        server = Server(self.handle, self.port, MAX_UPLOAD_BYTES)
        try:
            await server.start()
        except OSError as e:
            log.warning("could not start the web page on port %s: %s", self.port, e)
            self.problem = f"Port {self.port} is busy" if getattr(e, "errno", None) in (48, 98) else "Couldn't start"
            self.app.add_display_notification(f"Web page: {self.problem}")
            return
        finally:
            self._starting = False
        self.server = server
        self.address = f"http://{local_address() or 'pushpin.local'}:{self.port}"
        self.app.buttons_need_update = True
        self.code = "".join(secrets.choice("0123456789") for _ in range(CODE_DIGITS))
        self.sessions = set()
        self.wrong_codes, self.locked_until = 0, 0.0
        log.info("web page on at %s", self.address)
        self.app.add_display_notification(f"Web page on: {self.address}")

    def stop(self) -> None:
        if self.server is not None:
            self.server.close()
        self.server, self.code, self.sessions = None, None, set()
        self.app.buttons_need_update = True

    # ---------------------------------------------------------------- requests

    async def handle(self, request: Request) -> Response:
        if request.path in ("/", "/index.html"):
            if request.method != "GET":
                raise HTTPError(405)
            with open(PAGE, "rb") as f:
                return Response(200, f.read(), "text/html; charset=utf-8", {
                    "Content-Security-Policy":
                        "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                        "img-src 'self' data:; frame-ancestors 'none'",
                })
        if not request.path.startswith("/api/"):
            raise HTTPError(404)
        if request.method == "POST" and request.headers.get("x-pushpin") != "1":
            # (a form or a page elsewhere can't send this header without asking first)
            raise HTTPError(403, "Use the Pushpin page")
        if request.path == "/api/login":
            return self.login(request)
        if request.cookie(COOKIE) not in self.sessions:
            raise HTTPError(401, "Type the code the Push shows")
        if self.restoring:
            raise HTTPError(409, "Restoring a backup: Pushpin restarts in a moment")
        route = {
            ("GET", "/api/state"): self.get_state,
            ("POST", "/api/action"): self.action,
            ("GET", "/api/backup"): self.download_backup,
            ("POST", "/api/restore"): self.upload_backup,
            ("POST", "/api/logout"): self.logout,
            ("GET", "/api/clip"): self.get_clip,
            ("POST", "/api/clip"): self.edit_clip,
            ("GET", "/api/sound"): self.get_sound,
            ("POST", "/api/sound"): self.edit_sound,
        }.get((request.method, request.path))
        if route is None:
            raise HTTPError(404)
        return await route(request)

    def login(self, request: Request) -> Response:
        if request.method != "POST":
            raise HTTPError(405)
        now = self.clock()
        if now < self.locked_until:
            raise HTTPError(429, f"Too many wrong codes: wait {math.ceil(self.locked_until - now)} s")
        body = request.json()
        code = body.get("code") if isinstance(body, dict) else None
        if not isinstance(code, str) or self.code is None or not secrets.compare_digest(code.strip(), self.code):
            self.wrong_codes += 1
            if self.wrong_codes >= MAX_WRONG_CODES:
                self.wrong_codes, self.locked_until = 0, now + LOCKOUT_SECONDS
            raise HTTPError(401, "That's not the code on the Push")
        self.wrong_codes = 0
        session = secrets.token_urlsafe(32)
        self.sessions.add(session)
        return Response.json({"ok": True}, **{
            "Set-Cookie": f"{COOKIE}={session}; Path=/; HttpOnly; SameSite=Strict"})

    async def logout(self, request: Request) -> Response:
        self.sessions.discard(request.cookie(COOKIE))
        return Response.json({"ok": True}, **{"Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0"})

    async def get_state(self, request: Request) -> Response:
        return Response.json(self.state())

    def state(self) -> dict[str, Any]:
        if self._version is None:
            self._version = _version()
        return {**actions.state(self.app), "version": self._version}

    async def action(self, request: Request) -> Response:
        try:
            message = await actions.run(self.app, request.json())
        except definitions.ActionRefused as e:
            return Response.json({"error": str(e), "state": self.state()}, 409)
        except (OSError, ValueError, KeyError, TypeError) as e:     # (a disk or file problem)
            log.warning("web page action %r failed: %s", request.body[:200], e)
            return Response.json({"error": "That didn't work", "state": self.state()}, 500)
        return Response.json({"message": message, "state": self.state()})

    # -------------------------------------------------------------- editors

    def _place(self, track: Any, clip: Any) -> tuple[str, int]:
        try:
            return actions.place(self.app, [track, clip])
        except definitions.ActionRefused as e:
            raise HTTPError(404, str(e)) from e

    def _query(self, request: Request, name: str) -> str:
        values = request.query.get(name)
        if not values:
            raise HTTPError(400, f"Say which {name}")
        return values[0]

    async def get_clip(self, request: Request) -> Response:
        clip = self._query(request, "clip")
        track, clip = self._place(self._query(request, "track"), int(clip) if clip.isdigit() else -1)
        try:
            return Response.json(sequence.table(self.app, track, clip))
        except definitions.ActionRefused as e:
            raise HTTPError(409, str(e)) from e

    async def edit_clip(self, request: Request) -> Response:
        body = request.json()
        if not isinstance(body, dict):
            raise HTTPError(400, "That isn't an edit")
        track, clip = self._place(body.get("track"), body.get("clip"))
        try:
            message = sequence.edit(self.app, track, clip, body.get("change"))
            status = 200
        except definitions.ActionRefused as e:
            message, status = str(e), 409
        data = {"clip": sequence.table(self.app, track, clip)}
        data["message" if status == 200 else "error"] = message
        return Response.json(data, status)

    async def get_sound(self, request: Request) -> Response:
        track, _ = self._place(self._query(request, "track"), 0)
        return Response.json(sound.describe(self.app, track, refresh=request.query.get("refresh") == ["1"]))

    async def edit_sound(self, request: Request) -> Response:
        body = request.json()
        if not isinstance(body, dict):
            raise HTTPError(400, "That isn't an edit")
        track, _ = self._place(body.get("track"), 0)
        try:
            message = sound.set_control(self.app, track, body.get("path"), body.get("label"), body.get("value"))
            status = 200
        except definitions.ActionRefused as e:
            message, status = str(e), 409
        data = {"sound": sound.describe(self.app, track)}
        data["message" if status == 200 else "error"] = message
        return Response.json(data, status)

    # ---------------------------------------------------------- backup/restore

    async def save_everything(self) -> None:
        """Everything playing into its files, Surge's live sounds included."""
        shutdown.save_on_exit(self.app)
        presets = self.app.preset_selection_mode
        playing = [(t, presets.current_slot(t)) for t in self.app.instruments if presets.slot_kind(t) == "surge"]
        if not await presets._save_surge_slots(playing):
            log.warning("web page backup: Surge didn't save every track's sound in time")

    async def download_backup(self, request: Request) -> Response:
        await self.save_everything()
        # (in a thread: compressing a big set of presets mustn't hold up the Push)
        data = await asyncio.to_thread(backup.as_bytes, self.areas(), {"version": _version()})
        name = time.strftime("pushpin-backup-%Y%m%d-%H%M.tar.gz")
        return Response(200, data, "application/gzip", {
            "Content-Disposition": f'attachment; filename="{name}"'})

    async def upload_backup(self, request: Request) -> Response:
        try:
            manifest, contents = await asyncio.to_thread(backup.read, request.body, self.areas())
        except backup.BackupError as e:
            return Response.json({"error": str(e)}, 400)
        self.restoring = True
        # After this answer has gone: the restart ends the connection
        asyncio.get_running_loop().call_later(0.5, lambda: self.app.queue.append(self.finish_restore(contents)))
        return Response.json({
            "message": f"Restoring the backup of {manifest.get('created', 'an unknown date')}. "
                       "Pushpin restarts: this page comes back off, turn it on again on the Push.",
        })

    async def finish_restore(self, contents: dict[str, bytes]) -> None:
        """Save the set as it is (kept in the state folder's backups), put the
        backup's files in, and restart into them. Nothing is saved over them in
        between: there's no await after the safety copy."""
        self.app.add_display_notification("Restoring a backup...")
        try:
            await self.save_everything()
            safety = backup.keep_safety_copy(self.areas(), about={"version": _version()})
            log.info("web page restore: the set before it is in %s", safety)
        except Exception:
            log.exception("web page restore: couldn't keep a copy of the set first")
            self.app.add_display_notification("Restore stopped: couldn't back up the set first")
            self.restoring = False
            return
        try:
            backup.restore(contents, self.areas())
        except OSError:
            log.exception("web page restore failed part way; the set before it is in %s", safety)
            try:
                _, before = backup.read(open(safety, "rb").read(), self.areas())
                backup.restore(before, self.areas())
            except Exception:
                log.exception("web page restore: couldn't put the set back either")
        log.info("web page restore: restarting")
        self.stop()
        self.restart()


def _version() -> str:
    try:
        return updater.version_name()
    except Exception:
        return "unknown"
