"""A switch's groups all take the same room on a device page.

Surge's filter-type switch has a group per filter family. Most families have
two controls, but Allpass and S&H have one, and the page used to lay out only
the controls the active family has: with Allpass or S&H chosen, every knob
after the switch (the routing menu, Width, the second filter's type) moved one
encoder to the left, and p-locks recorded by position moved with them. Short
groups are now padded with spacers to the switch's full width.
"""
import json
from unittest.mock import MagicMock

import pytest
from pythonosc.dispatcher import Dispatcher

from modes.osc_device import OSCDevice, build_pages
from osc_controls import ControlSpacer, OSCControl, OSCControlSwitch

FILTERS = "definitions/device_definitions/filters.json"


@pytest.fixture
def filters():
    config = json.load(open(FILTERS))
    osc = {"client": MagicMock(), "server": None, "dispatcher": Dispatcher()}
    return OSCDevice(config, osc, app=MagicMock(), osc_in_port=1, osc_out_port=2)


def position(pages, control):
    """(page, encoder) of ``control``."""
    for p, page in enumerate(pages):
        for e, c in enumerate(page):
            if c is control:
                return p, e
    raise AssertionError(f"{control!r} isn't on any page")


def switches(device):
    return [c for c in device.controls if isinstance(c, OSCControlSwitch)]


def test_the_filters_have_families_of_different_sizes(filters):
    first = switches(filters)[0]
    sizes = {g.label: g.size for g in first.groups}
    assert sizes["Allpass"] == sizes["S&H"] == 1
    assert sizes["Classic"] == 2


@pytest.mark.parametrize("which", [0, 1])
def test_every_filter_family_leaves_the_other_knobs_where_they_are(filters, which):
    switch = switches(filters)[which]
    others = [c for c in filters.controls if c is not switch]
    where = {}
    for idx, group in enumerate(switch.groups):
        switch.value = float(idx)
        pages = filters.pages
        where[group.label] = [position(pages, c) for c in others]
    first = where[switch.groups[0].label]
    assert {label: spots for label, spots in where.items() if spots != first} == {}


def test_allpass_fills_its_second_knob_with_a_spacer(filters):
    switch = switches(filters)[0]
    switch.value = float([g.label for g in switch.groups].index("Allpass"))
    page, encoder = position(filters.pages, switch)
    row = filters.pages[page]
    assert row[encoder + 1] is switch.get_active_group().controls[0]
    assert isinstance(row[encoder + 2], ControlSpacer)


def test_every_page_but_the_last_is_full(filters):
    for switch in switches(filters):
        for idx in range(len(switch.groups)):
            switch.value = float(idx)
            assert all(len(page) == 8 for page in filters.pages[:-1])
            assert len(filters.pages[-1]) <= 8


def range_def(n):
    return {"$type": "control-range", "label": f"C{n}", "address": f"/c/{n}", "min": 0, "max": 1}


def test_short_groups_are_padded_to_the_biggest():
    switch = OSCControlSwitch({"$type": "control-switch", "groups": [
        {"$type": "group", "label": "Big", "controls": [range_def(i) for i in range(3)]},
        {"$type": "group", "label": "Empty", "controls": []},
    ]}, dispatcher=MagicMock())
    after = OSCControl(range_def(9))
    for value in (0.0, 1.0):
        switch.value = value
        page = build_pages([switch, after])[0]
        assert len(page) == 5 and page[4] is after
    assert all(isinstance(c, ControlSpacer) for c in page[1:4])
