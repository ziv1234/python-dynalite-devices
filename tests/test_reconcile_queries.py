"""Tests for what a new configuration asks the bus."""

from unittest.mock import Mock

import pytest

import dynalite_devices_lib.const as dyn_const

from .test_reconcile import COVER, LAMP, PRESETS, ROOM, App


def queries(app, areas, **settings):
    """Configure, and return the areas and the channels that are asked."""
    dynalite = app.dyn._dynalite = Mock()
    app.configure(areas, **{"active": "init", **settings})
    return asked(dynalite)


def asked(dynalite):
    """Return the areas, with their query channel, and the channels asked."""
    return (
        [call.args for call in dynalite.request_area_preset.mock_calls],
        [call.args for call in dynalite.request_channel_level.mock_calls],
    )


@pytest.mark.parametrize(
    ("before", "after", "areas", "channels"),
    [
        pytest.param({"1": LAMP}, {"1": LAMP}, [], [], id="same"),
        pytest.param({"1": LAMP}, {}, [], [], id="removed"),
        pytest.param(
            {"1": LAMP},
            {"1": LAMP, "2": {**LAMP, **PRESETS}},
            [(2, 1)],
            [(2, 1)],
            id="new area",
        ),
        pytest.param(
            {"1": LAMP},
            {"1": {"channel": {"1": {}, "3": {}}}},
            [],
            [(1, 3)],
            id="new channel",
        ),
        pytest.param(
            {"1": LAMP}, {"1": {**LAMP, **PRESETS}}, [(1, 1)], [], id="preset"
        ),
        pytest.param(
            {"1": LAMP},
            {"1": {**LAMP, dyn_const.CONF_QUERY_CHANNEL: 5}},
            [(1, 5)],
            [],
            id="query channel",
        ),
        pytest.param({"1": ROOM}, {"1": {**ROOM, "name": "Hall"}}, [], [], id="name"),
        pytest.param({"1": ROOM}, {"1": COVER}, [(1, 1)], [], id="template"),
        pytest.param(
            {"1": LAMP},
            {"1": {"channel": {"1": {"type": "switch"}}}},
            [],
            [],
            id="channel type",
        ),
    ],
)
@pytest.mark.parametrize("handles_removal", [True, False])
def test_only_new_is_asked(before, after, areas, channels, handles_removal):
    """Test that saving only asks for what was not there before."""
    app = App(handles_removal)
    queries(app, before)
    assert queries(app, after) == (areas, channels)
    assert queries(app, after) == ([], [])


@pytest.mark.parametrize("handles_removal", [True, False])
def test_added_back(handles_removal):
    """Test that an area that was away is asked again, as we did not follow it."""
    app = App(handles_removal)
    everything = queries(app, {"1": LAMP})
    assert everything == ([(1, 1)], [(1, 1)])
    queries(app, {})
    assert queries(app, {"1": LAMP}) == everything


def test_forgotten():
    """Test that a forgotten channel is asked again."""
    app = App()
    queries(app, {"1": LAMP})
    assert app.dyn.forget_device("dynalite_area_1_channel_1")
    assert queries(app, {"1": LAMP}) == ([], [(1, 1)])


def test_discovered():
    """Test that a discovered area is not asked until it is configured."""
    app = App()
    queries(app, {}, autodiscover=True)
    app.channel(1, 1)
    assert queries(app, {}, autodiscover=True) == ([], [])
    # We know the channel's level, but not the preset
    assert queries(app, {"1": LAMP}, autodiscover=True) == ([(1, 1)], [])


def test_active_turned_on():
    """Test that everything is asked when queries are turned on."""
    app = App()
    areas = {"1": LAMP, "2": ROOM}
    assert queries(app, areas, active="off") == ([], [])
    assert queries(app, areas, active="init") == ([(1, 1), (2, 1)], [(1, 1)])
    assert queries(app, areas, active="on") == ([], [])


def test_everything_after_reconnect():
    """Test that a reconnect still asks for everything, also what was discovered."""
    app = App()
    queries(app, {"1": LAMP}, autodiscover=True)
    app.channel(2, 3)
    app.dyn._dynalite.reset_mock()
    app.dyn.request_area_states()
    assert asked(app.dyn._dynalite) == ([(1, 1), (2, 1)], [(1, 1), (2, 3)])
