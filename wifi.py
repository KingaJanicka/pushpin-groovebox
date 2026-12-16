"""Wi-Fi settings on the Pi, for modes/wifi_mode.py: what's around, joining it,
the country, and SSH. Everything here blocks: call it from a thread.

NetworkManager keeps the networks (nmcli). Changing them needs root, which the
image's pushpin user has through sudo without a password.

A password never goes on a command line: sudo logs those to the journal, which
pushpin-diag copies into its reports. It goes to NetworkManager in a file that
only root can read.
"""
from __future__ import annotations

import re
import subprocess
import time
import uuid as uuid_module
from dataclasses import dataclass

CONNECTIONS = "/etc/NetworkManager/system-connections"
KERNEL_COMMAND_LINE = "/boot/firmware/cmdline.txt"      # where raspi-config keeps the country
COUNTRIES = "/usr/share/zoneinfo/iso3166.tab"
NOT_HERE = "Wi-Fi settings only work on the Raspberry Pi"


class WifiError(Exception):
    """What went wrong, in words for the Push's display."""


class WrongPassword(WifiError):
    pass


@dataclass(frozen=True)
class Network:
    ssid: str
    signal: int = 0              # percent; 0: a known network that's out of reach
    security: str = ""           # as nmcli has it: "WPA2", "WPA1 WPA2", "WPA3", "WPA2 802.1X"
    active: bool = False
    uuid: str | None = None      # its NetworkManager connection, if it was joined before

    @property
    def secured(self) -> bool:
        return self.security not in ("", "--")

    @property
    def supported(self) -> bool:
        """Open or with one password. Not: a login per user (802.1X), or WEP."""
        return not self.secured or ("WPA" in self.security and "802.1X" not in self.security)


@dataclass(frozen=True)
class Status:
    ssid: str = ""               # "" when not connected
    address: str = ""


def run(*args: str, root: bool = False, stdin: str | None = None, timeout: float = 30) -> str:
    """Run a command and return its output. Raises WifiError with what it said."""
    command = ["sudo", "-n", *args] if root else list(args)
    try:
        done = subprocess.run(command, input=stdin, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise WifiError("That took too long. Try again") from e
    except OSError as e:
        raise WifiError(NOT_HERE) from e
    if done.returncode:
        said = (done.stderr or done.stdout).strip().splitlines() or [f"{args[0]} failed"]
        # nmcli puts a hint about the journal after its error
        raise WifiError(next((line for line in said if line.startswith("Error")), said[-1]))
    return done.stdout


def fields(line: str) -> list[str]:
    """One line of ``nmcli --terse``: fields between colons, with \\: and \\\\ in them."""
    found, current, escaped = [], "", False
    for ch in line:
        if escaped:
            current, escaped = current + ch, False
        elif ch == "\\":
            escaped = True
        elif ch == ":":
            found.append(current)
            current = ""
        else:
            current += ch
    return found + [current]


def known_networks() -> dict[str, str]:
    """SSID -> connection UUID of every network joined before."""
    known = {}
    for line in run("nmcli", "-t", "-f", "UUID,TYPE", "connection", "show").splitlines():
        uuid, kind = fields(line)[:2]
        if kind == "802-11-wireless":
            ssid = run("nmcli", "-g", "802-11-wireless.ssid", "connection", "show", uuid).rstrip("\n")
            known[fields(ssid)[0]] = uuid
    return known


def scan() -> list[Network]:
    """The networks around, the connected one first and then by signal."""
    known = known_networks()
    found: dict[str, Network] = {}
    listing = run("nmcli", "-t", "-f", "IN-USE,SIGNAL,SECURITY,SSID", "device", "wifi", "list", "--rescan", "yes",
                  root=True, timeout=60)
    for line in listing.splitlines():
        in_use, signal, security, ssid = (fields(line) + [""] * 4)[:4]
        if not ssid:
            continue             # hidden
        network = Network(ssid, int(signal or 0), security, in_use == "*", known.get(ssid))
        old = found.get(ssid)    # (one name, several access points)
        if old is None or (network.active, network.signal) > (old.active, old.signal):
            found[ssid] = network
    return sorted(found.values(), key=lambda n: (not n.active, -n.signal, n.ssid))


def wifi_device() -> tuple[str, str]:
    """(name, state) of the Wi-Fi device. Raises WifiError if there's none."""
    for line in run("nmcli", "-t", "-f", "DEVICE,TYPE,STATE", "device").splitlines():
        device, kind, state = (fields(line) + [""] * 3)[:3]
        if kind == "wifi":
            return device, state
    raise WifiError("This Pi has no Wi-Fi")


def status() -> Status:
    device, state = wifi_device()
    if not state.startswith("connected"):
        return Status()
    uuid = address = ""
    for line in run("nmcli", "-t", "-f", "GENERAL.CON-UUID,IP4.ADDRESS", "device", "show", device).splitlines():
        key, _, value = line.partition(":")
        if key == "GENERAL.CON-UUID":
            uuid = value
        elif key.startswith("IP4.ADDRESS") and not address:
            address = value.split("/")[0]
    ssid = run("nmcli", "-g", "802-11-wireless.ssid", "connection", "show", uuid)
    return Status(fields(ssid.rstrip("\n"))[0], address)


def status_once_connected() -> Status:
    """The status right after joining: the address can come a moment later."""
    for _ in range(10):
        now = status()
        if now.address:
            break
        time.sleep(0.5)
    return now


# ----------------------------------------------------------------- the country

def country(path: str = KERNEL_COMMAND_LINE) -> str:
    """The country Wi-Fi is set up for ("GB"), or "" while it's blocked for lack of one."""
    try:
        with open(path) as f:
            m = re.search(r"cfg80211\.ieee80211_regdom=([A-Z]{2})\b", f.read())
    except OSError:
        return ""
    return m.group(1) if m else ""


def countries(path: str = COUNTRIES) -> list[tuple[str, str]]:
    """(code, name) of every country, by name."""
    try:
        with open(path, encoding="utf-8") as f:
            rows = [line.rstrip("\n").split("\t") for line in f if line.strip() and not line.startswith("#")]
    except OSError as e:
        raise WifiError(NOT_HERE) from e
    return sorted(((code, name) for code, name in rows), key=lambda row: row[1])


def set_country(code: str) -> None:
    """Set the country, which also turns Wi-Fi on."""
    run("raspi-config", "nonint", "do_wifi_country", code, root=True, timeout=60)
    turn_on()


def turn_on() -> None:
    run("nmcli", "radio", "wifi", "on", root=True)
    for _ in range(20):          # the device takes a moment
        if wifi_device()[1] != "unavailable":
            return
        time.sleep(0.5)
    raise WifiError("Wi-Fi didn't turn on")


# --------------------------------------------------------------------- joining

def check_password(password: str) -> str | None:
    """What's wrong with it, or None. (WPA's own rules.)"""
    if re.fullmatch(r"[0-9A-Fa-f]{64}", password):
        return None
    if len(password) < 8:
        return "Wi-Fi passwords have at least 8 characters"
    if len(password) > 63:
        return "Wi-Fi passwords have at most 63 characters"
    return None


def keyfile(network: Network, password: str | None, uuid: str) -> str:
    """The network as NetworkManager stores it (man nm-settings-keyfile)."""
    lines = [
        "[connection]", f"id=pushpin-{uuid[:8]}", f"uuid={uuid}", "type=wifi", "",
        # As bytes: an SSID can have anything in it
        "[wifi]", "mode=infrastructure", "ssid=" + "".join(f"{b};" for b in network.ssid.encode()), "",
    ]
    if password is not None:
        # An access point with both WPA2 and WPA3 takes wpa-psk
        only_wpa3 = "WPA3" in network.security and "WPA2" not in network.security
        psk = password.replace("\\", "\\\\")
        if psk.startswith(" "):
            psk = "\\s" + psk[1:]
        lines += ["[wifi-security]", f"key-mgmt={'sae' if only_wpa3 else 'wpa-psk'}", f"psk={psk}", ""]
    return "\n".join(lines + ["[ipv4]", "method=auto", "", "[ipv6]", "method=auto", ""])


def connect(uuid: str) -> None:
    try:
        run("nmcli", "--wait", "45", "connection", "up", "uuid", uuid, root=True, timeout=60)
    except WifiError as e:
        text = str(e).lower()
        # (nmcli's words for a refused password depend on the access point)
        if any(words in text for words in ("secrets were required", "802-11-wireless-security", "no secrets")):
            raise WrongPassword("The password didn't work") from e
        if "not be found" in text or "no suitable" in text or "no network" in text:
            raise WifiError("That network is out of reach") from e
        raise WifiError("Couldn't connect. Try again") from e


def join(network: Network, password: str | None = None) -> None:
    """Connect to a network: one joined before as it is, unless there's a (new)
    password. A network that doesn't work isn't kept."""
    if network.uuid and password is None:
        return connect(network.uuid)
    uuid = str(uuid_module.uuid4())
    path = f"{CONNECTIONS}/pushpin-{uuid[:8]}.nmconnection"
    run("install", "-m", "600", "/dev/stdin", path, root=True, stdin=keyfile(network, password, uuid))
    try:
        run("nmcli", "connection", "load", path, root=True)
        connect(uuid)
    except WifiError:
        try:
            forget(uuid)
        except WifiError:        # it never got as far as NetworkManager
            run("rm", "-f", path, root=True)
        raise
    if network.uuid:
        forget(network.uuid)     # the one with the old password


def forget(uuid: str) -> None:
    run("nmcli", "connection", "delete", "uuid", uuid, root=True)


# ------------------------------------------------------------------------- SSH

def ssh_on() -> bool:
    try:
        return run("systemctl", "is-active", "ssh").strip() == "active"
    except WifiError:            # (is-active fails when it isn't)
        return False


def set_ssh(on: bool) -> None:
    """Let people log in to the Pi over the network, or not; kept after a restart."""
    run("systemctl", "enable" if on else "disable", "--now", "ssh", root=True)
