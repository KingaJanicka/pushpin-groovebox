"""Just enough HTTP/1.1 for the web page, on the app's own asyncio loop.

The page's actions change the same modes the Push's buttons do, so they run on
the loop that runs those, between frames. Flask (in requirements.txt) would
need a thread of its own and a way back onto the loop for every action. One
request a connection, then the connection closes.
"""
from __future__ import annotations

import asyncio
import json
import logging
import socket
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable
from urllib.parse import parse_qs, urlsplit

log = logging.getLogger(__name__)

MAX_HEADER_BYTES = 16 * 1024
MAX_HEADERS = 64
READ_TIMEOUT_SECONDS = 120.0       # (a big backup, over slow Wi-Fi)

REASONS = {
    200: "OK", 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden",
    404: "Not Found", 405: "Method Not Allowed", 409: "Conflict",
    413: "Payload Too Large", 429: "Too Many Requests", 500: "Internal Server Error",
}


class HTTPError(Exception):
    def __init__(self, status: int, message: str = "") -> None:
        super().__init__(message or REASONS.get(status, ""))
        self.status = status


@dataclass
class Request:
    method: str
    path: str
    query: dict[str, list[str]]
    headers: dict[str, str]           # (names in lower case)
    body: bytes = b""

    def json(self) -> Any:
        try:
            return json.loads(self.body or b"null")
        except ValueError as e:
            raise HTTPError(400, "That isn't JSON") from e

    def cookie(self, name: str) -> str | None:
        for part in self.headers.get("cookie", "").split(";"):
            key, _, value = part.strip().partition("=")
            if key == name:
                return value
        return None


@dataclass
class Response:
    status: int = 200
    body: bytes = b""
    content_type: str = "application/json"
    headers: dict[str, str] = field(default_factory=dict)

    @classmethod
    def json(cls, data: Any, status: int = 200, **headers: str) -> "Response":
        return cls(status, json.dumps(data).encode(), headers=dict(headers))

    def encode(self) -> bytes:
        lines = [
            f"HTTP/1.1 {self.status} {REASONS.get(self.status, '')}",
            f"Content-Type: {self.content_type}",
            f"Content-Length: {len(self.body)}",
            "Connection: close",
            "Cache-Control: no-store",
            "X-Content-Type-Options: nosniff",
            "X-Frame-Options: DENY",
            "Referrer-Policy: no-referrer",
        ]
        lines += [f"{name}: {value}" for name, value in self.headers.items()]
        return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + self.body


Handler = Callable[[Request], Awaitable[Response]]


async def read_request(reader: asyncio.StreamReader, max_body: int) -> Request:
    try:
        head = await reader.readuntil(b"\r\n\r\n")
    except asyncio.LimitOverrunError as e:
        raise HTTPError(413, "Headers too long") from e
    except asyncio.IncompleteReadError as e:
        raise HTTPError(400, "Incomplete request") from e
    lines = head.decode("latin-1").split("\r\n")
    try:
        method, target, _version = lines[0].split(" ")
    except ValueError as e:
        raise HTTPError(400, "Bad request line") from e
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if not line:
            continue
        name, sep, value = line.partition(":")
        if not sep:
            raise HTTPError(400, "Bad header")
        headers[name.strip().lower()] = value.strip()
    if len(headers) > MAX_HEADERS:
        raise HTTPError(400, "Too many headers")
    if "transfer-encoding" in headers:
        raise HTTPError(400, "Send a Content-Length")
    try:
        length = int(headers.get("content-length", "0"))
    except ValueError as e:
        raise HTTPError(400, "Bad Content-Length") from e
    if length < 0:
        raise HTTPError(400, "Bad Content-Length")
    if length > max_body:
        raise HTTPError(413, "That's too big")
    try:
        body = await reader.readexactly(length) if length else b""
    except asyncio.IncompleteReadError as e:
        raise HTTPError(400, "Incomplete body") from e
    url = urlsplit(target)
    return Request(method.upper(), url.path, parse_qs(url.query), headers, body)


class Server:
    """Serves ``handler`` on ``port``, every address. start() raises OSError
    when the port can't be had."""

    def __init__(self, handler: Handler, port: int, max_body: int) -> None:
        self.handler = handler
        self.port = port
        self.max_body = max_body
        self._server: asyncio.base_events.Server | None = None

    async def start(self) -> None:
        self._server = await asyncio.start_server(
            self._connection, host=None, port=self.port, limit=MAX_HEADER_BYTES)

    def close(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None

    @property
    def bound_port(self) -> int | None:
        """The port it listens on (``port`` 0: the one the system picked)."""
        if self._server is None or not self._server.sockets:
            return None
        # (port 0 gives IPv4 and IPv6 a port each: IPv4's)
        sockets = sorted(self._server.sockets, key=lambda s: s.family != socket.AF_INET)
        return sockets[0].getsockname()[1]

    @property
    def running(self) -> bool:
        return self._server is not None

    async def _connection(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            try:
                request = await asyncio.wait_for(read_request(reader, self.max_body), READ_TIMEOUT_SECONDS)
                response = await self.handler(request)
            except HTTPError as e:
                response = Response.json({"error": str(e)}, e.status)
            except asyncio.TimeoutError:
                return
            except Exception:
                log.exception("the web page's request failed")
                response = Response.json({"error": "Something went wrong on the Pushpin"}, 500)
            writer.write(response.encode())
            await writer.drain()
        except (ConnectionError, OSError):
            pass
        finally:
            try:
                writer.close()
            except Exception as e:
                log.debug("closing a web page connection: %s", e)
