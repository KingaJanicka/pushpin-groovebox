"""The Wi-Fi commands (wifi.py) and their menu (modes/wifi_mode.py)."""
import asyncio
import configparser
import string
from unittest.mock import MagicMock

import push2_python
import pytest

import wifi
from modes import wifi_mode
from modes.rename_mode import CHARSET, KEYBOARD, PASSWORD_KEYBOARD, NameEditor, RenameMode
from modes.wifi_mode import WifiMode
from user_interface.recording_context import RecordingContext
from wifi import Network, Status, WifiError, WrongPassword

B = push2_python.constants
HOME = Network("Home", 80, "WPA2")


@pytest.fixture
def commands(monkeypatch):
    """Records wifi.run's calls; ``answers`` maps the start of a command to its output or error."""
    calls, answers = [], {}

    def run(*args, root=False, stdin=None, timeout=30):
        calls.append((args, root, stdin))
        for start, answer in answers.items():
            if " ".join(args).startswith(start):
                if isinstance(answer, Exception):
                    raise answer
                return answer
        return ""

    monkeypatch.setattr(wifi, "run", run)
    run.calls, run.answers = calls, answers
    return run


# ------------------------------------------------------------------- wifi.py

def test_fields_of_a_terse_line():
    assert wifi.fields(r"*:70:WPA2:My\:Net\\1") == ["*", "70", "WPA2", r"My:Net\1"]


def test_scan_joins_access_points_and_sorts(commands):
    commands.answers.update({
        "nmcli -t -f UUID,TYPE": "u1:802-11-wireless\nu2:802-3-ethernet\n",
        "nmcli -g 802-11-wireless.ssid connection show u1": "Home\n",
        "nmcli -t -f IN-USE": " :90:WPA2:Cafe\n :30:WPA2:Home\n*:50:WPA2:Home\n :99::\n :20::Open\n",
    })
    assert wifi.scan() == [
        Network("Home", 50, "WPA2", active=True, uuid="u1"), Network("Cafe", 90, "WPA2"), Network("Open", 20, "")]


@pytest.mark.parametrize("security,secured,supported", [
    ("", False, True), ("--", False, True), ("WPA2", True, True), ("WPA2 WPA3", True, True),
    ("WPA3", True, True), ("WPA2 802.1X", True, False), ("WEP", True, False)])
def test_kinds_of_network(security, secured, supported):
    assert (Network("x", security=security).secured, Network("x", security=security).supported) == (secured, supported)


def test_status(commands):
    commands.answers.update({
        "nmcli -t -f DEVICE,TYPE,STATE": "eth0:ethernet:unavailable\nwlan0:wifi:connected\n",
        "nmcli -t -f GENERAL.CON-UUID": "GENERAL.CON-UUID:u1\nIP4.ADDRESS[1]:192.168.1.7/24\n",
        "nmcli -g 802-11-wireless.ssid connection show u1": "My\\:Net\n"})
    assert wifi.status() == Status("My:Net", "192.168.1.7")
    commands.answers["nmcli -t -f DEVICE,TYPE,STATE"] = "wlan0:wifi:disconnected\n"
    assert wifi.status() == Status()
    commands.answers["nmcli -t -f DEVICE,TYPE,STATE"] = "eth0:ethernet:connected\n"
    with pytest.raises(WifiError, match="no Wi-Fi"):
        wifi.status()


def test_country(tmp_path):
    path = tmp_path / "cmdline.txt"
    path.write_text("console=tty1 rootwait cfg80211.ieee80211_regdom=GB\n")
    assert wifi.country(str(path)) == "GB"
    path.write_text("console=tty1 rootwait\n")
    assert wifi.country(str(path)) == ""
    assert wifi.country(str(tmp_path / "none")) == ""


def test_countries_by_name(tmp_path):
    path = tmp_path / "iso3166.tab"
    path.write_text("# comment\nGB\tBritain (UK)\nAD\tAndorra\n", encoding="utf-8")
    assert wifi.countries(str(path)) == [("AD", "Andorra"), ("GB", "Britain (UK)")]


@pytest.mark.parametrize("password,fine", [
    ("1234567", False), ("12345678", True), ("x" * 63, True), ("x" * 64, False), ("a" * 64, True)])
def test_password_rules(password, fine):
    assert (wifi.check_password(password) is None) == fine


def test_keyfile_holds_any_ssid_and_password():
    text = wifi.keyfile(Network("Café; [x]", security="WPA2"), r" a\b;#=c", "0123456789")
    parsed = configparser.RawConfigParser(strict=True)
    parsed.read_string(text)
    ssid = bytes(int(b) for b in parsed["wifi"]["ssid"].rstrip(";").split(";"))
    assert ssid.decode() == "Café; [x]"
    assert parsed["wifi-security"]["psk"] == r"\sa\\b;#=c"
    assert parsed["wifi-security"]["key-mgmt"] == "wpa-psk"
    assert "key-mgmt=sae" in wifi.keyfile(Network("x", security="WPA3"), "12345678", "0")
    assert "key-mgmt=wpa-psk" in wifi.keyfile(Network("x", security="WPA2 WPA3"), "12345678", "0")
    assert "wifi-security" not in wifi.keyfile(Network("x"), None, "0")


def test_the_password_is_never_on_a_command_line(commands):
    wifi.join(HOME, "hunter2hunter2")
    assert not any("hunter2" in " ".join(args) for args, _, _ in commands.calls)
    (args, root, stdin), = [c for c in commands.calls if c[2]]
    assert args[:3] == ("install", "-m", "600") and root and "psk=hunter2hunter2" in stdin


def test_a_wrong_password_is_told_apart_and_not_kept(commands):
    commands.answers["nmcli --wait"] = WifiError("Error: Secrets were required, but not provided")
    with pytest.raises(WrongPassword):
        wifi.join(HOME, "12345678")
    assert commands.calls[-1][0][:3] == ("nmcli", "connection", "delete")


def test_a_new_password_replaces_the_old_network_only_once_it_works(commands):
    known = Network("Home", 80, "WPA2", uuid="old")
    commands.answers["nmcli --wait"] = WifiError("Error: Secrets were required")
    with pytest.raises(WrongPassword):
        wifi.join(known, "12345678")
    assert "old" not in commands.calls[-1][0]
    del commands.answers["nmcli --wait"]
    wifi.join(known, "12345678")
    assert commands.calls[-1][0] == ("nmcli", "connection", "delete", "uuid", "old")


def test_nmclis_error_not_its_hint(monkeypatch):
    done = MagicMock(returncode=4, stdout="", stderr="Error: Connection activation failed: Secrets were required\nHint: use journalctl\n")
    monkeypatch.setattr(wifi.subprocess, "run", lambda *a, **k: done)
    with pytest.raises(WrongPassword):
        wifi.connect("u1")


def test_waits_for_the_address(monkeypatch):
    seen = iter([Status("Home", ""), Status("Home", "10.0.0.2")])
    monkeypatch.setattr(wifi, "status", lambda: next(seen))
    monkeypatch.setattr(wifi.time, "sleep", lambda s: None)
    assert wifi.status_once_connected().address == "10.0.0.2"


def test_not_on_a_pi():
    with pytest.raises(WifiError, match="only work on the Raspberry Pi"):
        wifi.run("no-such-command-here")


# ------------------------------------------------------------ typing passwords

def test_password_keyboard_has_every_printable_character():
    keys = [ch for row in PASSWORD_KEYBOARD for ch in row if ch]
    assert sorted(keys) == sorted(string.digits + string.ascii_letters + string.punctuation + " ")
    assert len({len(row) for row in PASSWORD_KEYBOARD}) == 1


@pytest.fixture
def rename(app):
    app.active_modes = []
    app.is_mode_active = lambda mode: mode in app.active_modes
    return RenameMode(app, settings=None)


def test_typing_a_password(rename):
    got = []
    rename.start("Password", "", got.append, B.BUTTON_SETUP, keyboard=PASSWORD_KEYBOARD, max_length=64)
    for ch in "Pa$$ w0rd!":
        rename.on_button_pressed(B.BUTTON_SHIFT)
        rename.keyboard.go_to(ch)
        rename.on_button_released(B.BUTTON_SHIFT)
    rename.on_button_pressed(B.BUTTON_SELECT)
    assert got == ["Pa$$ w0rd!"]


def test_knob_moves_over_the_keyboard_and_changes_the_character(rename):
    rename.start("Password", "a", lambda text: None, B.BUTTON_SETUP, keyboard=PASSWORD_KEYBOARD)
    rename.on_encoder_rotated(B.ENCODER_TRACK1_ENCODER, 1)
    assert rename.editor.text == "b"
    rename.on_button_pressed(B.BUTTON_SHIFT)
    rename.on_encoder_rotated(B.ENCODER_TRACK1_ENCODER, 12)
    assert rename.keyboard.char == "n"
    for _ in range(95):
        rename.on_encoder_rotated(B.ENCODER_TRACK1_ENCODER, 1)      # all the way round, never on the empty cell
        assert rename.keyboard.char
    assert rename.keyboard.char == "n"


def test_renaming_a_preset_still_has_only_file_name_characters(rename):
    rename.start("Password", "", lambda text: None, B.BUTTON_SETUP, keyboard=PASSWORD_KEYBOARD, max_length=64)
    rename.start("Rename", "Bass", lambda text: None, B.BUTTON_UPPER_ROW_3)
    assert rename.layout is KEYBOARD
    assert (rename.editor.charset, rename.editor.max_length) == (CHARSET, 24)


def test_a_long_password_is_drawn_around_the_cursor(rename):
    rename.start("Password", "x" * 60 + "END", lambda text: None, B.BUTTON_SETUP, keyboard=PASSWORD_KEYBOARD, max_length=64)
    rename.editor.cursor = 62
    ctx = RecordingContext()
    rename._draw_name(ctx, 12, 40, 32, 50, 34)
    shown = "".join(c[1] for c in ctx.commands if c[0] == "show_text")
    assert shown.endswith("END") and len(shown) == 24


# ------------------------------------------------------------------- the menu

@pytest.fixture
def menu(app, monkeypatch):
    app.active_modes, app.queue = [], []
    app.is_mode_active = lambda mode: mode in app.active_modes
    app.rename_mode = RenameMode(app, settings=None)
    fake = MagicMock(Status=Status, Network=Network, WifiError=WifiError, WrongPassword=WrongPassword,
                     NOT_HERE=wifi.NOT_HERE, check_password=wifi.check_password)
    fake.country.return_value = "GB"
    fake.status.return_value = Status()
    fake.status_once_connected.side_effect = lambda: fake.status()
    fake.ssh_on.return_value = True
    fake.wifi_device.return_value = ("wlan0", "disconnected")
    fake.scan.return_value = [HOME, Network("Cafe", 60, "")]
    fake.countries.return_value = [("AD", "Andorra"), ("GB", "Britain (UK)"), ("PL", "Poland")]
    monkeypatch.setattr(wifi_mode, "wifi", fake)
    monkeypatch.setattr(wifi_mode.time, "sleep", lambda s: None)
    mode = WifiMode(app, settings=None)
    mode.fake = fake
    return mode


def press(menu, *buttons):
    for button in buttons:
        menu.on_button_pressed(button)
        if menu._thread:
            menu._thread.join(5)


def opened(menu):
    menu.open()
    menu._thread.join(5)
    return menu


def test_opens_on_the_networks(menu, app):
    opened(menu)
    assert [row[0] for row in menu.rows()] == ["Home", "Cafe"]
    assert app.active_modes == [menu]
    press(menu, B.BUTTON_SETUP)
    assert app.active_modes == []


def test_a_fresh_image_asks_for_the_country_first(menu):
    menu.fake.country.return_value = ""
    opened(menu)
    menu.fake.scan.assert_not_called()
    assert menu.picking_country and menu.rows()[menu.cursor] == ("Britain (UK)", "GB")
    menu.fake.set_country.side_effect = lambda code: setattr(menu.fake.country, "return_value", code)
    press(menu, B.BUTTON_DOWN, B.BUTTON_SELECT)
    menu.fake.set_country.assert_called_once_with("PL")
    assert not menu.picking_country and menu.country == "PL" and menu.rows()[0][0] == "Home"


def test_joining_with_a_password(menu, app):
    opened(menu)
    press(menu, B.BUTTON_SELECT)
    editor = app.rename_mode
    assert app.active_modes == [menu, editor] and editor.title == "Password for Home"
    editor.editor = NameEditor("short", 64)
    editor.confirm()
    assert "at least 8" in editor.message
    editor.editor = NameEditor("long enough", 64)
    menu.fake.status.return_value = Status("Home", "10.0.0.2")
    editor.confirm()
    menu._thread.join(5)
    menu.fake.join.assert_called_once_with(HOME, "long enough")
    assert app.active_modes == [menu]
    assert (menu.message, menu.status.address) == ("Connected to Home", "10.0.0.2")


def test_a_wrong_password_comes_back_to_be_corrected(menu, app):
    opened(menu)
    menu.fake.join.side_effect = WrongPassword("The password didn't work")
    menu.work("", lambda: menu.join(HOME, "almost right"))
    menu._thread.join(5)
    asyncio.run(app.queue.pop())
    assert app.rename_mode.editor.text == "almost right"
    assert app.rename_mode.message == "The password didn't work"


def test_open_and_known_networks_join_at_once(menu, app):
    menu.fake.scan.return_value = [Network("Home", 80, "WPA2", uuid="u1"), Network("Cafe", 60, "")]
    opened(menu)
    press(menu, B.BUTTON_SELECT, B.BUTTON_DOWN, B.BUTTON_SELECT)
    assert [c.args[0].ssid for c in menu.fake.join.call_args_list] == ["Home", "Cafe"]
    assert app.active_modes == [menu]


def test_an_unsupported_network_says_so(menu):
    menu.fake.scan.return_value = [Network("Work", 80, "WPA2 802.1X")]
    opened(menu)
    assert menu.rows() == [("Work", "not supported")]
    press(menu, B.BUTTON_SELECT)
    menu.fake.join.assert_not_called()


UP, DOWN, SELECT, SETUP = B.BUTTON_UP, B.BUTTON_DOWN, B.BUTTON_SELECT, B.BUTTON_SETUP
RESCAN, FORGET, COUNTRY, SSH = (getattr(B, f"BUTTON_UPPER_ROW_{i}") for i in (1, 2, 3, 4))


def test_lit_for_each_kind_of_network(menu):
    menu.fake.scan.return_value = [
        Network("On", 90, "WPA2", active=True, uuid="u1"), Network("New", 80, "WPA2"),
        Network("Saved", 70, "WPA2", uuid="u2"), Network("Work", 60, "WPA2 802.1X")]
    opened(menu)
    always = {RESCAN, COUNTRY, SSH, SETUP}
    for extra in ({DOWN, FORGET}, {UP, DOWN, SELECT}, {UP, DOWN, SELECT, FORGET}, {UP}):
        assert set(menu.lit()) == always | extra
        menu.move(1)


def test_lit_while_choosing_the_country(menu):
    menu.fake.country.return_value = ""
    opened(menu)
    assert set(menu.lit()) == {UP, DOWN, SELECT, SETUP, SSH}
    menu.move(-10)
    assert set(menu.lit()) == {DOWN, SELECT, SETUP, SSH}


def test_lit_without_networks_and_while_busy(menu, monkeypatch):
    menu.fake.scan.return_value = []
    opened(menu)
    assert set(menu.lit()) == {RESCAN, COUNTRY, SSH, SETUP}
    monkeypatch.setattr(WifiMode, "busy", True)
    assert set(menu.lit()) == {SETUP}


def test_dark_buttons_do_nothing(menu, app):
    """What isn't lit can't start anything, in any of the menu's states."""
    buttons = {UP, DOWN, SELECT, RESCAN, FORGET, COUNTRY, SSH, B.BUTTON_MIX, B.BUTTON_BROWSE}
    for networks, country in (([], "GB"), ([Network("On", 9, "WPA2", active=True)], "GB"), ([HOME], "")):
        menu.fake.scan.return_value, menu.fake.country.return_value = networks, country
        opened(menu)
        before = (menu.cursor, menu.picking_country, menu.message, list(app.active_modes))
        thread = menu._thread
        for button in buttons - set(menu.lit()):
            assert menu.on_button_pressed(button) is True
        assert (menu.cursor, menu.picking_country, menu.message, app.active_modes) == before
        assert menu._thread is thread


def test_country_list_explains_itself(menu):
    menu.fake.country.return_value = ""
    opened(menu)
    ctx = RecordingContext()
    menu.update_display(ctx, 960, 160)
    shown = " ".join(c[1] for c in ctx.commands if c[0] == "show_text")
    assert "first knob" in shown and "Up and Down" in shown and "SELECT to go on" in shown


def test_lit_in_the_password_editor(rename):
    rename.start("Password", "", lambda text: None, SETUP, keyboard=PASSWORD_KEYBOARD, max_length=3)
    assert set(rename.lit()) == {UP, DOWN, B.BUTTON_RIGHT, B.BUTTON_SHIFT, SETUP}      # nothing to delete or join with
    rename.editor = NameEditor("abc", 3)
    assert set(rename.lit()) == {UP, DOWN, B.BUTTON_RIGHT, B.BUTTON_SHIFT, SETUP, SELECT, B.BUTTON_DELETE}
    rename.editor.cursor = 2
    assert B.BUTTON_RIGHT not in rename.lit() and B.BUTTON_LEFT in rename.lit()
    rename.on_button_pressed(B.BUTTON_SHIFT)
    assert SELECT not in rename.lit() and B.BUTTON_RIGHT in rename.lit()


def test_forget_and_ssh(menu):
    menu.fake.scan.return_value = [Network("Home", 80, "WPA2", uuid="u1")]
    opened(menu)
    press(menu, B.BUTTON_UPPER_ROW_2)
    menu.fake.forget.assert_called_once_with("u1")
    menu.fake.ssh_on.return_value = False
    press(menu, B.BUTTON_UPPER_ROW_4)
    menu.fake.set_ssh.assert_called_once_with(False)
    assert (menu.ssh, menu.message) == (False, "SSH is off")


def test_errors_are_shown(menu):
    menu.fake.status.side_effect = WifiError("This Pi has no Wi-Fi")
    opened(menu)
    assert menu.message == "This Pi has no Wi-Fi"


def test_without_threads_it_says_where_wifi_works(menu, monkeypatch):
    thread = MagicMock()
    thread.return_value.start.side_effect = RuntimeError("can't start new thread")
    monkeypatch.setattr(wifi_mode.threading, "Thread", thread)
    menu.open()
    assert menu.message == wifi.NOT_HERE


def test_play_and_stop_still_work(menu):
    opened(menu)
    assert menu.on_button_pressed(B.BUTTON_PLAY) is None
    assert menu.on_button_pressed(B.BUTTON_MIX) is True


def test_list_scrolls_with_the_highlight(menu):
    menu.fake.scan.return_value = [Network(f"N{i}", 99 - i, "WPA2") for i in range(12)]
    opened(menu)
    menu.on_encoder_rotated(B.ENCODER_TRACK1_ENCODER, 50)
    ctx = RecordingContext()
    menu.update_display(ctx, 960, 160)
    shown = [c[1] for c in ctx.commands if c[0] == "show_text"]
    assert "N11" in shown and "N7" in shown and "N6" not in shown
