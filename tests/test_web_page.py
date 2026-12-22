"""The web page (#180): its HTTP server, the code it asks for, what it shows of
the set and does to it, backup and restore, and WEB PAGE on the About page."""
import asyncio
import io
import json
import os
import tarfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import push2_python.constants as B
import pytest

import definitions
import web_page
from tests.test_clip_copy_paste import TRACKS, clips, octave, seq  # noqa: F401  (fixture)
from tests.test_seq_state_saving import in_tmp_dir  # noqa: F401  (autouse fixture)
from web_page import WebPage, actions, backup
from web_page.http_server import HTTPError, Request, Response, Server, read_request


def run(coroutine):
    return asyncio.run(coroutine)


# --------------------------------------------------------------- HTTP server

def parse(raw, max_body=1000):
    async def go():
        reader = asyncio.StreamReader()
        reader.feed_data(raw)
        reader.feed_eof()
        return await read_request(reader, max_body)
    return run(go())


def test_a_request_is_read_with_its_headers_query_and_body():
    request = parse(b"POST /api/action?x=1 HTTP/1.1\r\nHost: p\r\nContent-Length: 2\r\nCookie: a=1; pushpin_web=t\r\n\r\n{}")
    assert (request.method, request.path, request.query) == ("POST", "/api/action", {"x": ["1"]})
    assert request.body == b"{}" and request.json() == {}
    assert request.cookie("pushpin_web") == "t" and request.cookie("nope") is None


@pytest.mark.parametrize("raw, status", [
    (b"GET /\r\n\r\n", 400),                                                         # no version
    (b"GET / HTTP/1.1\r\nbad header\r\n\r\n", 400),
    (b"POST / HTTP/1.1\r\nContent-Length: 5000\r\n\r\n", 413),
    (b"POST / HTTP/1.1\r\nContent-Length: -1\r\n\r\n", 400),
    (b"POST / HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n", 400),
    (b"POST / HTTP/1.1\r\nContent-Length: 9\r\n\r\nshort", 400),
    (b"GET / HTTP/1.1\r\n", 400),                                                    # cut off
])
def test_bad_requests_are_refused(raw, status):
    with pytest.raises(HTTPError) as e:
        parse(raw)
    assert e.value.status == status


def test_bad_json_is_a_400():
    with pytest.raises(HTTPError) as e:
        Request("POST", "/", {}, {}, b"{nope").json()
    assert e.value.status == 400


def test_responses_close_and_are_never_cached():
    raw = Response.json({"a": 1}, **{"Set-Cookie": "x=1"}).encode()
    head, body = raw.split(b"\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 200 OK") and b"Connection: close" in head
    assert b"Cache-Control: no-store" in head and b"Set-Cookie: x=1" in head
    assert b"Content-Length: 8" in head and json.loads(body) == {"a": 1}


def test_the_server_answers_over_a_socket_and_survives_a_failing_handler():
    async def go():
        async def handler(request):
            if request.path == "/boom":
                raise RuntimeError("boom")
            return Response.json({"path": request.path})
        server = Server(handler, 0, 1000)
        await server.start()
        answers = []
        for path in ("/hello", "/boom"):
            reader, writer = await asyncio.open_connection("127.0.0.1", server.bound_port)
            writer.write(f"GET {path} HTTP/1.1\r\nHost: x\r\n\r\n".encode())
            answers.append(await reader.read())
            writer.close()
        server.close()
        return answers, server.running
    (ok, boom), running = run(go())
    assert ok.startswith(b"HTTP/1.1 200") and ok.endswith(b'{"path": "/hello"}')
    assert boom.startswith(b"HTTP/1.1 500") and not running


# ---------------------------------------------------- turning on, and the code

@pytest.fixture
def page(app, tmp_path):
    clock = SimpleNamespace(now=1000.0)
    app.queue = []
    restart = MagicMock()
    page = WebPage(app, port=0, clock=lambda: clock.now, restart=restart,
                   areas=lambda: [backup.Area("checkout/", str(tmp_path / "set"), ("*.json",))])
    page.clock_value = clock
    page.code = "123456"
    page.server = MagicMock(running=True)
    yield page


def call(page, method, path, body=None, cookie=None, header=True, raw=None):
    headers = {"x-pushpin": "1"} if header else {}
    if cookie:
        headers["cookie"] = f"pushpin_web={cookie}"
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else b"")
    try:
        return run(page.handle(Request(method, path, {}, headers, data)))
    except HTTPError as e:
        return Response.json({"error": str(e)}, e.status)


def login(page, code="123456"):
    response = call(page, "POST", "/api/login", {"code": code})
    cookie = response.headers.get("Set-Cookie", "")
    return response, cookie.split(";")[0].split("=", 1)[1] if cookie else None


def test_toggle_starts_it_with_a_new_code_and_stops_it(app):
    app.queue = []
    page = WebPage(app, port=0)
    page.toggle()
    page.toggle()                             # (a second press while it starts does nothing)
    assert len(app.queue) == 1
    run(app.queue.pop())
    try:
        assert page.on and len(page.code) == 6 and page.code.isdigit()
        assert page.address.startswith("http://") and page.address.endswith(f":{page.port}")
        assert "Web page on" in app.add_display_notification.call_args.args[0]
    finally:
        page.toggle()
    assert not page.on and page.code is None
    assert app.add_display_notification.call_args.args[0] == "Web page off"


def test_a_busy_port_says_so(app, mocker):
    page = WebPage(app, port=0)
    mocker.patch.object(Server, "start", side_effect=OSError(48, "in use"))
    run(page.start())
    assert not page.on and page.problem == "Port 0 is busy"
    assert not page._starting


def test_the_page_itself_needs_no_code(page):
    response = call(page, "GET", "/", header=False)
    assert response.status == 200 and response.content_type.startswith("text/html")
    assert b"Type the code the Push shows" in response.body
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
    assert call(page, "POST", "/").status == 405
    assert call(page, "GET", "/nothing").status == 404


def test_the_api_needs_the_code(page):
    assert call(page, "GET", "/api/state").status == 401
    assert call(page, "GET", "/api/state", cookie="made-up").status == 401
    response, cookie = login(page, "000000")
    assert response.status == 401 and cookie is None
    response, cookie = login(page)
    assert response.status == 200 and cookie
    assert "HttpOnly" in response.headers["Set-Cookie"] and "SameSite=Strict" in response.headers["Set-Cookie"]
    page.state = lambda: {"tracks": []}
    assert call(page, "GET", "/api/state", cookie=cookie).status == 200


def test_posts_need_the_pages_own_header(page):
    _, cookie = login(page)
    assert call(page, "POST", "/api/login", {"code": "123456"}, header=False).status == 403
    assert call(page, "POST", "/api/action", {"action": "x"}, cookie=cookie, header=False).status == 403


def test_wrong_codes_lock_the_login_for_a_while(page):
    for _ in range(web_page.MAX_WRONG_CODES):
        assert login(page, "999999")[0].status == 401
    response, _ = login(page)                                  # the right one, too soon
    assert response.status == 429 and b"wait 60 s" in response.body
    page.clock_value.now += web_page.LOCKOUT_SECONDS
    assert login(page)[0].status == 200


@pytest.mark.parametrize("body", [{"code": 123456}, {}, [], None])
def test_a_code_that_isnt_text_is_wrong(page, body):
    assert call(page, "POST", "/api/login", body).status == 401


def test_turning_it_off_and_on_forgets_every_browser(page):
    _, cookie = login(page)
    page.stop()
    assert page.sessions == set() and page.code is None
    assert login(page)[0].status == 401                        # (no code while it's off)


def test_logout_forgets_the_browser(page):
    _, cookie = login(page)
    assert call(page, "POST", "/api/logout", cookie=cookie).status == 200
    assert call(page, "GET", "/api/state", cookie=cookie).status == 401


def test_actions_answer_with_the_message_and_the_state(page, mocker):
    _, cookie = login(page)
    page.state = lambda: {"tracks": "now"}
    mocker.patch.object(actions, "run", AsyncMock(return_value="Done it"))
    response = call(page, "POST", "/api/action", {"action": "play_clip"}, cookie=cookie)
    assert response.status == 200 and json.loads(response.body) == {"message": "Done it", "state": {"tracks": "now"}}
    actions.run.side_effect = definitions.ActionRefused("Can't")
    response = call(page, "POST", "/api/action", {"action": "play_clip"}, cookie=cookie)
    assert response.status == 409 and json.loads(response.body)["error"] == "Can't"
    actions.run.side_effect = OSError("disk")
    response = call(page, "POST", "/api/action", {"action": "play_clip"}, cookie=cookie)
    assert response.status == 500 and json.loads(response.body)["error"] == "That didn't work"


# ------------------------------------------------------------ backup, restore

def make_set(root, names):
    root.mkdir(parents=True, exist_ok=True)
    for name, text in names.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def two_areas(tmp_path):
    return [
        backup.Area("checkout/", str(tmp_path / "set"), ("seq_*.json", "presets.json")),
        backup.Area("patches/", str(tmp_path / "patches"), ("*.fxp",), recursive=True, replace=False),
    ]


def tar_of(files, manifest=True):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        if manifest:
            files = {backup.MANIFEST: json.dumps({"pushpin_backup": 1}), **files}
        for name, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return out.getvalue()


def test_a_backup_has_the_areas_files_and_a_manifest(tmp_path):
    make_set(tmp_path / "set", {"seq_a.json": "A", "presets.json": "P", "other.txt": "no", "sub/seq_b.json": "no"})
    make_set(tmp_path / "patches", {"Mine/Bass.fxp": "bass", "notes.txt": "no"})
    manifest, contents = backup.read(backup.as_bytes(two_areas(tmp_path), {"version": "v9"}), two_areas(tmp_path))
    assert manifest["version"] == "v9" and manifest["pushpin_backup"] == 1 and "created" in manifest
    assert contents == {"checkout/presets.json": b"P", "checkout/seq_a.json": b"A", "patches/Mine/Bass.fxp": b"bass"}


def test_restoring_replaces_the_set_but_only_adds_to_the_presets(tmp_path):
    areas = two_areas(tmp_path)
    make_set(tmp_path / "set", {"seq_a.json": "A", "seq_b.json": "B"})
    make_set(tmp_path / "patches", {"Old.fxp": "old"})
    _, contents = backup.read(tar_of({"checkout/seq_a.json": "A2", "patches/New/One.fxp": "new"}), areas)
    backup.restore(contents, areas)
    assert (tmp_path / "set" / "seq_a.json").read_text() == "A2"
    assert not (tmp_path / "set" / "seq_b.json").exists()                  # not in the backup: gone
    assert (tmp_path / "patches" / "Old.fxp").read_text() == "old"         # kept
    assert (tmp_path / "patches" / "New" / "One.fxp").read_text() == "new"


@pytest.mark.parametrize("files, why", [
    ({"checkout/../../etc/passwd": "x"}, "wrong place"),
    ({"/checkout/seq_a.json": "x"}, "wrong place"),
    ({"checkout/run.sh": "x"}, "doesn't keep"),
    ({"checkout/sub/seq_a.json": "x"}, "doesn't keep"),         # (not recursive)
    ({"elsewhere/seq_a.json": "x"}, "doesn't keep"),
])
def test_a_backup_with_files_pushpin_doesnt_keep_is_refused(tmp_path, files, why):
    with pytest.raises(backup.BackupError, match=why):
        backup.read(tar_of(files), two_areas(tmp_path))


def test_links_and_other_archives_are_refused(tmp_path):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        link = tarfile.TarInfo("checkout/seq_a.json")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
        tar.addfile(link)
    with pytest.raises(backup.BackupError, match="isn't a file"):
        backup.read(out.getvalue(), two_areas(tmp_path))
    with pytest.raises(backup.BackupError, match="not a .tar.gz"):
        backup.read(b"hello", two_areas(tmp_path))
    with pytest.raises(backup.BackupError, match="no manifest"):
        backup.read(tar_of({"checkout/seq_a.json": "x"}, manifest=False), two_areas(tmp_path))
    with pytest.raises(backup.BackupError, match="can restore"):
        backup.read(tar_of({backup.MANIFEST: json.dumps({"pushpin_backup": 99})}, manifest=False), two_areas(tmp_path))


def test_too_big_a_backup_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "MAX_BYTES", 5)
    with pytest.raises(backup.BackupError, match="too big"):
        backup.read(tar_of({"checkout/seq_a.json": "123456"}), two_areas(tmp_path))


def test_only_the_newest_safety_copies_are_kept(tmp_path, monkeypatch):
    make_set(tmp_path / "set", {"seq_a.json": "A"})
    folder = tmp_path / "backups"
    folder.mkdir()
    for n in range(4):
        (folder / f"before-restore-2020010{n}-000000.tar.gz").write_bytes(b"")
    path = backup.keep_safety_copy(two_areas(tmp_path), str(folder), keep=2)
    assert sorted(os.listdir(folder)) == ["before-restore-20200103-000000.tar.gz", os.path.basename(path)]
    assert backup.read(open(path, "rb").read(), two_areas(tmp_path))[1] == {"checkout/seq_a.json": b"A"}


def test_the_real_areas_are_where_the_app_keeps_things():
    by_prefix = {a.prefix: a for a in backup.areas()}
    assert by_prefix["surge_state/"].root == definitions.SURGE_STATE_FOLDER
    assert by_prefix["checkout/"].wants("seq_metro_Pushpin 0_3.json") and by_prefix["checkout/"].wants("presets.json")
    assert not by_prefix["checkout/"].wants("app.py")
    assert by_prefix["surge_state/"].wants("Pushpin 0_3.fxp") and not by_prefix["surge_state/"].wants("_clipboard.fxp")
    assert not by_prefix["surge_patches/"].replace and not by_prefix["m2k_presets/"].replace


def test_download_saves_everything_first(page, tmp_path, mocker):
    _, cookie = login(page)
    make_set(tmp_path / "set", {"seq_a.json": "A"})
    save = mocker.patch.object(page, "save_everything", AsyncMock())
    response = call(page, "GET", "/api/backup", cookie=cookie)
    save.assert_awaited_once()
    assert response.status == 200 and response.content_type == "application/gzip"
    assert 'filename="pushpin-backup-' in response.headers["Content-Disposition"]
    assert backup.read(response.body, page.areas())[1] == {"checkout/seq_a.json": b"A"}


def test_restore_checks_the_file_then_restarts_into_it(page, tmp_path, mocker, monkeypatch):
    _, cookie = login(page)
    make_set(tmp_path / "set", {"seq_a.json": "now", "seq_b.json": "B"})
    monkeypatch.setattr(backup, "keep_safety_copy",
                        lambda areas, about=None: str(tmp_path / "safety.tar.gz"))
    mocker.patch.object(page, "save_everything", AsyncMock())
    assert call(page, "POST", "/api/restore", raw=b"junk", cookie=cookie).status == 400
    assert not page.restoring

    async def go():
        response = await page.handle(Request("POST", "/api/restore", {}, {"x-pushpin": "1", "cookie": f"pushpin_web={cookie}"},
                                             tar_of({"checkout/seq_a.json": "then"})))
        await asyncio.sleep(0.6)
        return response
    response = run(go())
    assert response.status == 200 and b"Pushpin restarts" in response.body
    assert call(page, "GET", "/api/state", cookie=cookie).status == 409          # (busy restoring)
    run(page.app.queue.pop())
    assert (tmp_path / "set" / "seq_a.json").read_text() == "then"
    assert not (tmp_path / "set" / "seq_b.json").exists()
    page.restart.assert_called_once()
    assert page.server is None


def test_restore_stops_if_the_set_cant_be_backed_up_first(page, tmp_path, mocker, monkeypatch):
    make_set(tmp_path / "set", {"seq_a.json": "now"})
    mocker.patch.object(page, "save_everything", AsyncMock())
    monkeypatch.setattr(backup, "keep_safety_copy", MagicMock(side_effect=OSError("full")))
    page.restoring = True
    run(page.finish_restore({"checkout/seq_a.json": b"then"}))
    assert (tmp_path / "set" / "seq_a.json").read_text() == "now"
    assert not page.restoring and not page.restart.called
    assert "couldn't back up" in page.app.add_display_notification.call_args.args[0]


def test_a_restore_that_fails_part_way_puts_the_set_back(page, tmp_path, mocker, monkeypatch):
    make_set(tmp_path / "set", {"seq_a.json": "now"})
    mocker.patch.object(page, "save_everything", AsyncMock())
    real_restore = backup.restore
    calls = []

    def restore(contents, areas):
        calls.append(contents)
        if len(calls) == 1:
            raise OSError("disk full")
        real_restore(contents, areas)
    monkeypatch.setattr(backup, "restore", restore)
    monkeypatch.setattr(backup, "keep_safety_copy", lambda areas, about=None: _keep(areas, tmp_path))
    run(page.finish_restore({"checkout/seq_a.json": b"then"}))
    assert calls[1] == {"checkout/seq_a.json": b"now"}
    page.restart.assert_called_once()


def _keep(areas, tmp_path):
    path = str(tmp_path / "safety.tar.gz")
    with open(path, "wb") as f:
        backup.write(f, areas)
    return path


def test_save_everything_saves_surge_live_sounds(page, mocker):
    app = page.app
    save_on_exit = mocker.patch("shutdown.save_on_exit")
    app.instruments = {"A": None, "B": None}
    presets = app.preset_selection_mode
    presets.current_slot.side_effect = lambda t: {"A": 2, "B": 5}[t]
    presets.slot_kind.side_effect = lambda t: {"A": "surge", "B": "mono2k"}[t]
    presets._save_surge_slots = AsyncMock(return_value=True)
    run(page.save_everything())
    save_on_exit.assert_called_once_with(app)
    presets._save_surge_slots.assert_awaited_once_with([("A", 2)])


# ------------------------------------------------------------ state, actions

def act(app, **request):
    return run(actions.run(app, request))


@pytest.fixture
def web_set(clips):  # noqa: F811
    """The clip page on real clip files, with the preset page a mock."""
    app = clips.app
    app.clip_selection_mode = clips
    clips.initialize()
    presets = app.preset_selection_mode
    presets.slot_kind.return_value = "surge"
    presets.current_slot.return_value = 0
    presets.slot_label.side_effect = lambda t, n: f"{t} sound {n}"
    presets.slot_is_empty.return_value = False
    presets.rename_target.side_effect = lambda t, n: ("surge", "x") if n == 3 else None
    presets._places_problem.return_value = None
    presets.swap_slots = AsyncMock(return_value="ok")
    app.metro_sequencer_mode.sequencer_is_playing = False
    return clips


def test_the_state_has_every_tracks_clips_and_slots(web_set):
    seq(web_set).octave[0] = 2
    seq(web_set).save_state(clip=0)
    web_set.set_clip_name("INST1", 4, "Verse")
    state = actions.state(web_set.app)
    web_set.app.metro_sequencer_mode.save_sequences.assert_called_once()   # (as the Clips page does)
    first = state["tracks"][0]
    assert [t["name"] for t in state["tracks"]] == TRACKS
    assert first["color"] == "#00bcf2" and first["engine"] == "Surge"
    assert first["clips"][0]["full"]
    assert first["clips"][4] == {"name": "Verse", "full": False, "restorable": False}
    assert first["slots"][3] == {"label": "INST1 sound 3", "empty": False, "renamable": True, "kind": "surge"}
    assert not first["slots"][2]["renamable"]
    assert state["name_length"] == 24 and not state["playing"]


@pytest.mark.parametrize("request_", [
    {"action": "nope"}, "play_clip", {"action": "play_clip"}, {"action": "play_clip", "place": ["INST9", 0]},
    {"action": "play_clip", "place": ["INST1", 8]}, {"action": "play_clip", "place": ["INST1", "1"]},
    {"action": "play_clip", "place": ["INST1", True]}, {"action": "rename_clip", "place": ["INST1", 0], "name": 5},
    {"action": "rename_clip", "place": ["INST1", 0], "name": "x" * 25},
    {"action": "rename_clip", "place": ["INST1", 0], "name": "a/b"},
    {"action": "rename_sound", "place": ["INST1", 0], "name": "  "},
])
def test_what_makes_no_sense_is_refused(web_set, request_):
    with pytest.raises(definitions.ActionRefused):
        run(actions.run(web_set.app, request_))


def test_play_clip_switches_the_track_and_says_so_on_the_push(web_set):
    assert act(web_set.app, action="play_clip", place=["INST2", 3]) == "INST2 plays clip 4"
    assert web_set.last_pad_in_column_pressed["INST2"] == (3, 1)
    assert web_set.app.add_display_notification.call_args.args[0] == "INST2 plays clip 4"
    assert web_set.app.pads_need_update is True                # (the Clips page isn't showing)


def test_rename_clip_and_take_the_name_away(web_set):
    act(web_set.app, action="rename_clip", place=["INST1", 2], name="  Chorus ")
    assert web_set.clip_name("INST1", 2) == "Chorus"
    assert act(web_set.app, action="rename_clip", place=["INST1", 2], name="") == "INST1 clip 3 has no name now"
    assert web_set.clip_name("INST1", 2) is None


def test_copy_and_swap_clips_between_tracks(web_set):
    seq(web_set).octave[0] = 2
    web_set.set_clip_name("INST1", 0, "Bass")
    assert act(web_set.app, action="copy_clip", **{"from": ["INST1", 0], "to": ["INST3", 5]}) == "Pasted into INST3 clip 6"
    assert octave(web_set, 5, "INST3") == 2 and web_set.clip_name("INST3", 5) == "Bass"
    seq(web_set, "INST2").octave[0] = 1
    act(web_set.app, action="swap_clips", a=["INST1", 0], b=["INST2", 0])
    assert octave(web_set, 0, "INST1") == 1 and octave(web_set, 0, "INST2") == 2
    with pytest.raises(definitions.ActionRefused, match="same clip"):
        act(web_set.app, action="copy_clip", **{"from": ["INST1", 0], "to": ["INST1", 0]})


def test_delete_clip_and_bring_it_back(web_set):
    seq(web_set).octave[0] = 2
    message = act(web_set.app, action="delete_clip", place=["INST1", 0])
    assert message == "Deleted INST1 clip 1. Delete again to undo"
    assert actions.state(web_set.app)["tracks"][0]["clips"][0]["restorable"]
    assert act(web_set.app, action="delete_clip", place=["INST1", 0]) == "Restored INST1 clip 1"
    assert octave(web_set, 0) == 2


def test_swap_sound_and_clip_moves_both(web_set):
    seq(web_set).octave[0] = 2
    message = act(web_set.app, action="swap_sound_and_clip", a=["INST1", 0], b=["INST4", 6])
    assert message == "Swapped INST1 1 with INST4 7: sounds and clips"
    assert octave(web_set, 6, "INST4") == 2 and octave(web_set, 0) is None
    web_set.app.preset_selection_mode.swap_slots.assert_awaited_once_with(("INST1", 0), ("INST4", 6))


def test_swap_sound_and_clip_moves_neither_if_the_sounds_cant(web_set):
    seq(web_set).octave[0] = 2
    web_set.app.preset_selection_mode.swap_slots.side_effect = definitions.ActionRefused("Surge didn't save")
    with pytest.raises(definitions.ActionRefused, match="Surge didn't save"):
        act(web_set.app, action="swap_sound_and_clip", a=["INST1", 0], b=["INST4", 6])
    assert octave(web_set, 0) == 2 and octave(web_set, 6, "INST4") is None


def test_swap_sound_and_clip_checks_before_moving_anything(web_set):
    presets = web_set.app.preset_selection_mode
    presets._places_problem.return_value = "Can't mix Surge and mono2k slots"
    with pytest.raises(definitions.ActionRefused, match="Can't mix"):
        act(web_set.app, action="swap_sound_and_clip", a=["INST1", 0], b=["INST4", 6])
    presets.swap_slots.assert_not_awaited()
    with pytest.raises(definitions.ActionRefused, match="same place"):
        act(web_set.app, action="swap_sound_and_clip", a=["INST1", 0], b=["INST1", 0])


def test_locks_dont_swap_between_synths(web_set, monkeypatch):
    web_set.app.instruments["INST2"] = SimpleNamespace(active_engine_name="mono2k")
    monkeypatch.setattr(actions, "has_locks", lambda text: True)
    with pytest.raises(definitions.ActionRefused, match="locks"):
        act(web_set.app, action="swap_sound_and_clip", a=["INST1", 0], b=["INST2", 0])


def test_sound_actions_go_to_the_preset_page(web_set):
    presets = web_set.app.preset_selection_mode
    presets.select_slot.return_value = "INST1 plays slot 3"
    presets.reset_slot_at.return_value = "Reset"
    presets.rename_slot_preset.return_value = "Renamed to Lead"
    presets.copy_slot_to = AsyncMock(return_value="Copied")
    assert act(web_set.app, action="play_sound", place=["INST1", 2]) == "INST1 plays slot 3"
    assert act(web_set.app, action="reset_sound", place=["INST1", 2]) == "Reset"
    assert act(web_set.app, action="rename_sound", place=["INST1", 2], name=" Lead ") == "Renamed to Lead"
    presets.rename_slot_preset.assert_called_with("INST1", 2, "Lead")
    assert act(web_set.app, action="copy_sound", **{"from": ["INST1", 2], "to": ["INST2", 2]}) == "Copied"
    assert act(web_set.app, action="swap_sounds", a=["INST1", 2], b=["INST2", 2]) == "ok"
    presets.swap_slots.assert_awaited_with(("INST1", 2), ("INST2", 2))


def test_the_page_state_works_through_the_handler(page, web_set):
    page.app = web_set.app
    _, cookie = login(page)
    response = call(page, "GET", "/api/state", cookie=cookie)
    state = json.loads(response.body)
    assert response.status == 200 and len(state["tracks"]) == 8 and state["version"]


# --------------------------------------------------- the clip page, by place

def test_select_clip_repaints_the_grid_only_when_it_shows(web_set):
    web_set.update_pads = MagicMock()
    web_set.select_clip("INST1", 2)
    assert not web_set.update_pads.called
    web_set.app.active_modes.append(web_set)
    web_set.select_clip("INST1", 3)
    web_set.update_pads.assert_called_once()
    assert web_set.last_pad_in_column_pressed["INST1"] == (3, 0)


def test_swap_clips_refusals(web_set):
    with pytest.raises(definitions.ActionRefused, match="copied clip"):
        web_set.swap_clips(("INST1", 0), ("INST1", 0))


# ------------------------------------------------------ WEB PAGE in Settings

@pytest.fixture
def settings(app):
    from modes.settings_mode import SettingsMode
    mode = SettingsMode(app, settings=None)
    mode.current_page = 2
    app.web_page = MagicMock(on=False, address="http://10.0.0.2:8080", code="424242")
    return mode


def test_web_page_button_turns_it_on_and_off(settings):
    assert settings.on_button_pressed(B.BUTTON_UPPER_ROW_6) is True
    settings.app.web_page.toggle.assert_called_once()
    assert settings.app.buttons_need_update is True


@pytest.mark.parametrize("on, light", [(False, definitions.WHITE), (True, definitions.GREEN)])
def test_web_page_button_is_lit_green_while_on(settings, on, light):
    settings.app.web_page.on = on
    settings.update_buttons()
    settings.push.buttons.set_button_color.assert_any_call(B.BUTTON_UPPER_ROW_6, light)


def test_the_about_page_shows_the_address_and_code_while_on(settings, mocker):
    settings.update_button = None
    settings.app.update_note = ""
    settings.app.web_page.on = True
    drawn = mocker.patch("modes.settings_mode.draw_text_at")
    mocker.patch("modes.settings_mode.show_title")
    mocker.patch("modes.settings_mode.show_value")
    settings.update_display(MagicMock(), 960, 160)
    assert any("http://10.0.0.2:8080" in str(c.args[3]) and "424242" in str(c.args[3]) for c in drawn.call_args_list)
