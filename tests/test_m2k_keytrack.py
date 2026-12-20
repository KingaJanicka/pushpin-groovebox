"""Key tracking on mono2k (the Monomachine's ASSIGN > KEY): m2k-jack's own track parameters 75-80.
Two rows of a DEST and an ADD (75-78), as VEL's, with the note number as the source: a note adds
(ADD - 64) x note / 127 steps to DEST, from its note-on to the next. Then HPF and LPF (79, 80):
whether the high-pass and the low-pass follow the note (on, MONO2K's own way) or sit where BASE
and WDTH put them in Hz (off, the default).

Renders through the built binary (engines/m2k/build.sh); skipped without it.
"""
import json
import math
import os
import struct
import subprocess
import wave

import pytest

from engines.m2k import gen_definitions
from osc_controls import OSCControl
from tests.test_m2k_velocity import BINARY, M2K_DIR, SETUP, VOL, WDTH, built, nrpn, trace

KDST1, KADD1, KDST2, KADD2, KHPF, KLPF = 75, 76, 77, 78, 79, 80
BASE = 16
VADD1, VDST1 = 72, 71
SIN, SAW = 0, 5                                          # SWAV-SAW: bright enough for a filter to tell


def key_row(t: float, row: int, dest_param: int, add: int) -> list[str]:
    dst, add_p = (KDST1, KADD1) if row == 1 else (KDST2, KADD2)
    return nrpn(t, dst, dest_param + 1) + nrpn(t, add_p, add)


def wdth_on(tmp_path, note: int, setup: list[str]) -> int:
    lines = SETUP + setup + [f"0.1 144 {note} 100", "0.3 128 {note} 0".format(note=note)]
    return trace(tmp_path, lines, WDTH, [0.2])[0]


@built
@pytest.mark.parametrize("note", [24, 60, 120])
def test_a_note_adds_add_scaled_by_its_number(tmp_path, note):
    assert wdth_on(tmp_path, note, key_row(0, 1, WDTH, 64 + 32)) == 64 * 256 + 32 * 256 * note // 127


@built
def test_add_below_64_takes_away_and_note_0_adds_nothing(tmp_path):
    assert wdth_on(tmp_path, 127, key_row(0, 1, WDTH, 64 - 20)) == (64 - 20) * 256
    assert wdth_on(tmp_path, 0, key_row(0, 1, WDTH, 64 - 20)) == 64 * 256


@built
def test_the_second_row_reaches_its_own_dest(tmp_path):
    lines = SETUP + key_row(0, 2, VOL, 64 - 8) + ["0.1 144 127 100"]
    vol_init = trace(tmp_path, ["0 144 60 100"], VOL, [0.05])[0]
    assert trace(tmp_path, lines, VOL, [0.2])[0] == vol_init - 8 * 256


@built
def test_the_next_note_replaces_it(tmp_path):
    lines = SETUP + key_row(0, 1, WDTH, 64 + 32) + [
        "0.2 144 120 100", "0.3 128 120 0", "0.5 144 30 100", "0.6 128 30 0"]
    high, released, low = trace(tmp_path, lines, WDTH, [0.25, 0.4, 0.55])
    assert high == released == 64 * 256 + 32 * 256 * 120 // 127
    assert low == 64 * 256 + 32 * 256 * 30 // 127


@built
def test_key_and_velocity_add_up_on_one_dest(tmp_path):
    setup = key_row(0, 1, WDTH, 64 + 10) + nrpn(0, VDST1, WDTH + 1) + nrpn(0, VADD1, 64 + 10)
    assert wdth_on(tmp_path, 127, setup) == 64 * 256 + 10 * 256 + 10 * 256 * 100 // 127


@built
def test_a_machine_turns_key_off(tmp_path):
    lines = key_row(0, 1, WDTH, 64 - 20) + ["0.05 176 14 0", "0.06 176 73 64", "0.1 144 127 100"]
    assert trace(tmp_path, lines, WDTH, [0.2])[0] == 64 * 256


# ------------------------------------------------------ the filters' tracking


def render(tmp_path, lines: list[str]) -> list[int]:
    (tmp_path / "s.txt").write_text("\n".join(lines) + "\n")
    out = tmp_path / "r.wav"
    subprocess.run([BINARY, "--render", str(out), "--seconds", "0.4", "--script", str(tmp_path / "s.txt")],
                   check=True, capture_output=True)
    w = wave.open(str(out))
    n = w.getnframes()
    return list(struct.unpack(f"<{2 * n}h", w.readframes(n))[0::2])


def brightness(x: list[int]) -> float:
    """The signal's slope against its level: higher with more treble."""
    x = x[5000:15000]
    level = math.sqrt(sum(v * v for v in x) / len(x))
    slope = math.sqrt(sum((x[i] - x[i - 1]) ** 2 for i in range(1, len(x))) / len(x))
    return slope / level


def saw_note(tmp_path, note: int, setup: list[str] = (), filt: list[str] = ("0.01 176 73 30",)) -> list[int]:
    """SWAV-SAW through a low-pass 30 steps over BASE (WDTH), or ``filt``'s, at ``note``."""
    return render(tmp_path, [f"0 176 14 {SAW}", *filt, *setup, f"0.1 144 {note} 100"])


def on(param: int) -> list[str]:
    return nrpn(0.02, param, 127)


def off(param: int) -> list[str]:
    return nrpn(0.02, param, 0)


def level(x: list[int]) -> float:
    x = x[8000:18000]
    return 20 * math.log10(math.sqrt(sum(v * v for v in x) / len(x)) + 1e-9)


def sine(tmp_path, note: int, base: float, width: float, setup: list[str] = ()) -> float:
    """GND-SIN, a plain sine (no FOLD, held), at ``note`` through BASE and WDTH, its level in dB."""
    plain = ["0.01 176 48 0", "0.01 176 54 0", "0.01 176 57 127", "0.01 176 58 127"]
    return level(render(tmp_path, [f"0 176 14 {SIN}", *plain, *nrpn(0.01, BASE, base), *nrpn(0.01, WDTH, width),
                                   *setup, f"0.1 144 {note} 100"]))


def knob_at(hz: float) -> int:
    """The BASE whose cutoff is nearest ``hz``, tracking off (and the WDTH, with BASE at 0)."""
    return round(math.log2(hz / 8.176) * 96 * 127 / 1066)


@built
@pytest.mark.parametrize("note", [28, 36, 48])
def test_base_0_with_tracking_off_lets_the_lowest_notes_through(tmp_path, note):
    """It stopped two octaves under note 60 (65 Hz): a bass lost 10-26 dB, and nothing opened the filter (#250)."""
    assert sine(tmp_path, note, 0, 127) > sine(tmp_path, 60, 0, 127) - 1.5


@built
@pytest.mark.parametrize("note, hz", [(36, 65.4), (60, 261.6), (96, 2093.0)])
def test_each_knob_cuts_at_its_own_frequency_with_tracking_off(tmp_path, note, hz):
    """Both reach every frequency: an octave and a half past the note either cuts it, that far short of it
    neither does."""
    open_ = sine(tmp_path, note, 0, 127)
    up, down = knob_at(hz * 2 ** 1.5), knob_at(hz / 2 ** 1.5)
    assert sine(tmp_path, note, up, 127) < open_ - 12 and sine(tmp_path, note, down, 127) > open_ - 3
    assert sine(tmp_path, note, 0, down) < open_ - 12 and sine(tmp_path, note, 0, up) > open_ - 3


@built
def test_width_0_with_tracking_off_shuts_out_a_bass(tmp_path):
    """The low-pass sat BASE + WDTH over the note: 65 Hz was as low as it went."""
    assert sine(tmp_path, 28, 0, 0) < sine(tmp_path, 28, 0, 127) - 30


@built
def test_width_opens_upwards_from_bases_frequency(tmp_path):
    """The low-pass is at BASE + WDTH, in the same steps, whatever the note."""
    closed, open_ = sine(tmp_path, 60, 20, 0), sine(tmp_path, 60, 20, 127)
    assert closed < open_ - 12                        # at BASE's 27 Hz, far under the note
    through = [sine(tmp_path, 60, base, 70 - base) for base in (0, 10, 20)]
    assert max(through) - min(through) < 0.5          # (the same cutoff, from each BASE)
    assert sine(tmp_path, 60, 20, 30) > sine(tmp_path, 60, 0, 30) + 6


def filter_knobs() -> tuple[OSCControl, OSCControl]:
    with open(os.path.join(M2K_DIR, "20_filt.json")) as f:
        base, width = (OSCControl(c) for c in json.load(f)["controls"][:2])
    assert (base.label, width.label) == ("Filter Base", "Filter Width")
    return base, width


def test_base_and_width_read_in_hz_until_their_filter_tracks():
    base, width = filter_knobs()
    assert (base.labels_address, width.labels_address) == (f"/m2k/param/{KHPF}", f"/m2k/param/{KLPF}")
    for knob, octaves in ((base, ["-2.0 Oct", "+0.0 Oct", "+1.0 Oct"]), (width, ["+0.0 Oct", "+2.0 Oct", "+3.0 Oct"])):
        hz = ["8 Hz", "57 Hz", "395 Hz", "2.7 kHz", "18 kHz"]
        assert [knob.display_text(v) for v in (0, 32, 64, 96, 127)] == hz
        knob.set_labels_source(knob.labels_address, 127.0)
        assert [knob.display_text(v) for v in (0, 16, 24)] == octaves
        knob.set_labels_source(knob.labels_address, 0.0)
        assert knob.display_text(0) == "8 Hz"


def test_width_shows_the_low_passs_cutoff_over_base():
    _, width = filter_knobs()
    width.set_labels_over("/cc/72", 32.0)
    assert [width.display_text(v) for v in (0, 32, 64, 127)] == ["57 Hz", "395 Hz", "2.7 kHz", "18 kHz"]
    width.set_labels_over(f"/m2k/param/{KHPF}", 127.0)                    # BASE is the note's now
    assert width.display_text(32) == "57 Hz"
    width.set_labels_over(f"/m2k/param/{KHPF}", 0.0)
    width.set_labels_source(width.labels_address, 127.0)                  # the low-pass follows the note
    assert width.display_text(16) == "+2.0 Oct"


@built
@pytest.mark.parametrize("param", [KHPF, KLPF])
def test_tracking_is_off_by_default(tmp_path, param):
    """pushpin's default, not MONO2K's (whose filters always track)."""
    assert saw_note(tmp_path, 84) == saw_note(tmp_path, 84, off(param))


@built
def test_lpf_off_keeps_a_high_note_dark(tmp_path):
    """(The low-pass under the note, or with it tracking, octaves over it)"""
    filt = ("0.01 176 73 55",)
    assert brightness(saw_note(tmp_path, 84, off(KLPF), filt)) < 0.6 * brightness(saw_note(tmp_path, 84, on(KLPF), filt))


@built
def test_hpf_off_thins_a_low_note(tmp_path):
    """The high-pass at 2 kHz: a low note keeps far less of its fundamental than with it three octaves
    over the note."""
    tracked = saw_note(tmp_path, 36, on(KHPF), filt=("0.01 176 72 40", "0.01 176 73 127"))
    fixed = saw_note(tmp_path, 36, off(KHPF), filt=(f"0.01 176 72 {knob_at(2093)}", "0.01 176 73 127"))
    assert brightness(fixed) > 1.3 * brightness(tracked)


@built
def test_switches_are_on_from_64(tmp_path):
    assert saw_note(tmp_path, 84, nrpn(0.02, KLPF, 64)) == saw_note(tmp_path, 84, on(KLPF))
    assert saw_note(tmp_path, 84, nrpn(0.02, KLPF, 63)) == saw_note(tmp_path, 84, off(KLPF))


@built
def test_a_machine_turns_tracking_off(tmp_path):
    tail = [f"0.01 176 14 {SAW}", "0.02 176 73 30", "0.1 144 84 100"]
    assert render(tmp_path, [*nrpn(0, KLPF, 127), *tail]) == render(tmp_path, tail)
    assert render(tmp_path, tail) == render(tmp_path, [*tail[:2], *off(KLPF), tail[2]])


@built
def test_describe_exports_key_after_vel():
    d = json.loads(subprocess.run([BINARY, "--describe"], check=True, capture_output=True, text=True).stdout)
    assert [(p["param"], p["name"]) for p in d["params_all"][75:81]] == [
        (75, "KEY 1 DEST"), (76, "KEY 1 ADD"), (77, "KEY 2 DEST"), (78, "KEY 2 ADD"),
        (79, "HPF TRACKING"), (80, "LPF TRACKING")]
    assert all(m["kit"][75:81] == [0, 64, 0, 64, 0, 0] for m in d["machines"])
    assert all(s["kit"][75:81] == [0, 64, 0, 64, 0, 0] for s in d["library"])


# ------------------------------------------------------------ the KEY TRACK page


def key_page() -> dict:
    with open(os.path.join(M2K_DIR, "61_key.json")) as f:
        return json.load(f)


def test_key_page_is_in_slot_9_after_vel():
    page = key_page()
    assert page["name"] == "Key Track" and page["slot"] == 9


def test_key_page_rows_are_device_dest_add_and_a_filters_tracking():
    controls = key_page()["controls"]
    assert [c["$type"] for c in controls] == ["control-switch", "control-range", "control-menu"] * 2
    assert gen_definitions.slots(controls) == 8
    assert (controls[1]["address"], controls[4]["address"]) == ("/m2k/param/76", "/m2k/param/78")
    assert controls[1]["bipolar"] == 1 and controls[1]["display_center"] == 64
    dests = [c["groups"][0]["controls"][0]["items"][0]["onselect"]["address"] for c in (controls[0], controls[3])]
    assert dests == ["/m2k/param/75", "/m2k/param/77"]
    assert controls[0]["groups"][1]["controls"][0]["menu_label"] == "Key Destination"


@pytest.mark.parametrize("position, param, name", [(2, KHPF, "HPF"), (5, KLPF, "LPF")])
def test_tracking_menus_are_off_then_on(position, param, name):
    menu = key_page()["controls"][position]
    assert menu["menu_label"] == f"{name} Tracking"
    assert [(i["label"], i["onselect"]["address"], i["onselect"]["value"]) for i in menu["items"]] == [
        (f"{name} Off", f"/m2k/param/{param}", 0), (f"{name} On", f"/m2k/param/{param}", 127)]
