"""Serve the web page (web_page/) on a made-up set, to work on it without a Push.

    PYENV_VERSION=pushpin python tools/web_page_preview.py [port]

The code is 123456. Actions change the made-up set in memory; backup and
restore are answered but touch no files.
"""
from __future__ import annotations

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import definitions  # noqa: E402
from web_page import WebPage  # noqa: E402
from web_page.http_server import Response, Server  # noqa: E402
from modes.rename_mode import CHARSET, MAX_LENGTH  # noqa: E402

COLORS = ["#e81123", "#ff8c00", "#fff100", "#bad80a", "#009e49", "#00b294", "#00bcf2", "#ec008c"]


def made_up_set():
    tracks = []
    for t in range(8):
        mono2k = t in (2, 5)
        tracks.append({
            "name": f"Pushpin {t}", "color": COLORS[t], "engine": "mono2k" if mono2k else "Surge",
            "clip": 0, "slot": 0,
            "clips": [{"name": "Verse" if (t, n) == (0, 1) else None, "full": (t + n) % 3 == 0 or n == 0,
                       "restorable": False} for n in range(8)],
            "slots": [{"label": ("ACID" if mono2k else ["Init Saw", "Deep Bass", "Glass Pad", "Lead 1"][(t + n) % 4]),
                       "empty": n > 3, "renamable": n == 1 and not mono2k,
                       "kind": "mono2k" if mono2k else "surge"} for n in range(8)],
        })
    return {"tracks": tracks, "playing": True, "name_length": MAX_LENGTH, "name_characters": CHARSET}


class Preview(WebPage):
    def __init__(self):
        super().__init__(app=None, port=0)
        self.set = made_up_set()
        self.code = "123456"
        self._version = "preview"

    def state(self):
        return {**self.set, "version": self._version}

    def where(self, p):
        return next(t for t in self.set["tracks"] if t["name"] == p[0]), p[1]

    async def action(self, request):
        r = request.json()
        a = r.get("action")
        if a == "play_clip":
            t, n = self.where(r["place"]); t["clip"] = n
        elif a == "play_sound":
            t, n = self.where(r["place"]); t["slot"] = n
        elif a == "rename_clip":
            t, n = self.where(r["place"]); t["clips"][n]["name"] = r["name"].strip() or None
        elif a == "delete_clip":
            t, n = self.where(r["place"]); c = t["clips"][n]
            c["restorable"], c["full"], c["name"] = not c["restorable"] and c["full"], c["restorable"], None
        elif a in ("copy_clip", "swap_clips", "copy_sound", "swap_sounds", "swap_sound_and_clip"):
            key = "slots" if "sound" in a and a != "swap_sound_and_clip" else "clips"
            (ta, na), (tb, nb) = self.where(r.get("from") or r["a"]), self.where(r.get("to") or r["b"])
            for k in (("clips", "slots") if a == "swap_sound_and_clip" else (key,)):
                if a.startswith("copy"):
                    tb[k][nb] = dict(ta[k][na])
                else:
                    ta[k][na], tb[k][nb] = tb[k][nb], ta[k][na]
        elif a == "reset_sound":
            t, n = self.where(r["place"]); t["slots"][n].update(label="Init Saw", empty=True)
        elif a == "rename_sound":
            t, n = self.where(r["place"]); t["slots"][n]["label"] = r["name"].strip()
        else:
            return Response.json({"error": "No such action", "state": self.state()}, 409)
        return Response.json({"message": f"Done: {a}", "state": self.state()})

    async def download_backup(self, request):
        return Response.json({"error": "The preview has no files to back up"}, 409)

    async def upload_backup(self, request):
        return Response.json({"message": f"The preview got {len(request.body)} bytes and restores nothing"})


async def main(port):
    page = Preview()
    server = Server(page.handle, port, 64 * 1024 * 1024)
    page.server = server
    await server.start()
    print(f"http://127.0.0.1:{port}  code 123456", flush=True)
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 8414))
