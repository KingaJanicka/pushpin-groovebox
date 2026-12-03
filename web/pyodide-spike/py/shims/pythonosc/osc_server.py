from __future__ import annotations

from . import _servers


class _Transport:
    def __init__(self, port):
        self.port = port

    def close(self):
        _servers.pop(self.port, None)


class AsyncIOOSCUDPServer:
    def __init__(self, server_address, dispatcher, loop=None):
        self.port = int(server_address[1])
        self.dispatcher = dispatcher

    async def create_serve_endpoint(self):
        _servers[self.port] = self.dispatcher
        return _Transport(self.port), None

    def serve(self):
        _servers[self.port] = self.dispatcher
