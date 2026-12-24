"""Tests for the typed configuration, and what it says that changed."""

from unittest.mock import Mock

import pytest

from dynalite_devices_lib.config import DynaliteConfig
import dynalite_devices_lib.const as dyn_const
from dynalite_devices_lib.network import NetworkChanges
from dynalite_devices_lib.network_config import (
    AreaConfig,
    ChannelConfig,
    NetworkConfig,
    PanelConfig,
    PresetConfig,
    StateQueries,
    TimedCoverConfig,
)

from .test_reconcile import LAMP, App

KIDS_ROOM = AreaConfig(
    name="Kids room",
    presets={3: PresetConfig(name="Dim")},
    channels={3: ChannelConfig(name="Lamp")},
)


@pytest.mark.parametrize(
    ("typed", "as_dict"),
    [
        pytest.param(NetworkConfig(), {}, id="empty"),
        pytest.param(
            NetworkConfig(
                fade=2, state_queries=StateQueries.ON, discover=True, cover_interval=0.5
            ),
            {
                "default": {"fade": 2},
                "active": "on",
                "autodiscover": True,
                "polltimer": 0.5,
            },
            id="network",
        ),
        pytest.param(
            NetworkConfig(fade=2, areas={1: AreaConfig()}),
            {"default": {"fade": 2}, "area": {"1": {"nodefault": True}}},
            id="area defaults",
        ),
        pytest.param(
            NetworkConfig(
                areas={
                    1: AreaConfig(
                        name="Hall",
                        fade=3,
                        query_channel=5,
                        presets={
                            2: PresetConfig(),
                            3: PresetConfig(name="Dim", fade=0, level=0.0),
                        },
                        channels={
                            4: ChannelConfig(),
                            5: ChannelConfig(name="Lamp", fade=0),
                        },
                    )
                }
            ),
            {
                "area": {
                    "1": {
                        "name": "Hall",
                        "fade": 3,
                        dyn_const.CONF_QUERY_CHANNEL: 5,
                        "nodefault": True,
                        "preset": {
                            "2": {},
                            "3": {"name": "Dim", "fade": 0, "level": 0.0},
                        },
                        "channel": {"4": {}, "5": {"name": "Lamp", "fade": 0}},
                    }
                }
            },
            id="area",
        ),
        pytest.param(
            NetworkConfig(areas={1: AreaConfig(cover=TimedCoverConfig())}),
            {"area": {"1": {"nodefault": True, "template": "timecover"}}},
            id="cover defaults",
        ),
        pytest.param(
            NetworkConfig(
                areas={
                    1: AreaConfig(
                        cover=TimedCoverConfig(
                            open_preset=5,
                            close_preset=6,
                            stop_preset=7,
                            channel=2,
                            duration=30,
                            tilt_duration=3,
                        )
                    )
                }
            ),
            {
                "area": {
                    "1": {
                        "nodefault": True,
                        "template": "timecover",
                        "open": 5,
                        "close": 6,
                        "stop": 7,
                        "channelcover": 2,
                        "duration": 30,
                        "tilt": 3,
                    }
                }
            },
            id="cover",
        ),
        pytest.param(
            NetworkConfig(
                panels={
                    (0xFD, 5): PanelConfig(),
                    (0xFC, 6): PanelConfig(name="Hall", state_type=0x13),
                }
            ),
            {
                "temperature": {
                    "panel": {
                        "5": {},
                        "6": {
                            "name": "Hall",
                            dyn_const.CONF_DEVICE_CODE: 0xFC,
                            dyn_const.CONF_STATE_TYPE: 0x13,
                        },
                    }
                }
            },
            id="panels",
        ),
    ],
)
def test_same_as_dict(typed, as_dict):
    """Test that a typed configuration means the same as the dict we have."""
    ours = vars(DynaliteConfig.from_network(typed, {}))
    theirs = vars(DynaliteConfig(as_dict))
    # This one has no room for two device codes, and is only read to fill panels
    ours.pop("temperature_panels")
    theirs.pop("temperature_panels")
    assert ours == theirs


def test_no_time_to_move():
    """Test that a cover cannot be instant."""
    for wrong in ({"duration": 0}, {"tilt_duration": -1}):
        with pytest.raises(ValueError):
            TimedCoverConfig(**wrong)


def test_changes():
    """Test what configure returns, and tells its subscribers."""
    app = App()
    network = app.dyn.network
    on_changes = Mock()
    unsubscribe = network.subscribe_changes(on_changes)

    config = NetworkConfig(areas={12: KIDS_ROOM}, panels={(0xFD, 5): PanelConfig()})
    changes = network.configure(config)
    area = network.areas[12]
    lamp = area.channels[3]
    dim = area.presets[3]
    panel = network.panels[0xFD, 5]
    assert set(changes.added) == {area, lamp, dim, panel}
    assert changes.updated == changes.removed == ()
    on_changes.assert_called_once_with(changes)

    # The same again is not a change
    on_changes.reset_mock()
    assert network.configure(config) == NetworkChanges()
    assert not NetworkChanges()
    on_changes.assert_not_called()

    # The objects stay, also when their settings change
    renamed = AreaConfig(
        name="Kids room",
        presets={3: PresetConfig(name="Dim", fade=2)},
        channels={3: ChannelConfig(name="Spot")},
    )
    changes = network.configure(NetworkConfig(areas={12: renamed}))
    assert set(changes.updated) == {lamp, dim}
    assert changes.removed == (panel,)
    assert lamp.name == "Spot"

    unsubscribe()
    unsubscribe()
    on_changes.reset_mock()
    changes = network.configure(NetworkConfig())
    assert set(changes.removed) == {area, lamp, dim}
    assert network.areas == {}
    on_changes.assert_not_called()


def test_cover_changes():
    """Test that a cover is a part of its area that comes and goes."""
    network = App().dyn.network

    def configure(cover):
        return network.configure(NetworkConfig(areas={1: AreaConfig(cover=cover)}))

    configure(TimedCoverConfig())
    cover = network.areas[1].cover
    assert configure(TimedCoverConfig(duration=5)).updated == (cover,)
    assert cover in configure(None).removed
    assert network.areas[1].cover is None


def test_same_box_with_two_device_codes():
    """Test that panels are told apart by device code, as boxes are not unique."""
    network = App().dyn.network
    network.configure(
        NetworkConfig(
            panels={
                (0xFD, 5): PanelConfig(name="Hall"),
                (0xFC, 5): PanelConfig(name="Attic"),
            }
        )
    )
    names = {key: panel.name for key, panel in network.panels.items()}
    assert names == {(0xFD, 5): "Hall", (0xFC, 5): "Attic"}


def test_discovered_and_forgotten():
    """Test that subscribers hear about what is found on the bus."""
    app = App()
    network = app.dyn.network
    on_changes = Mock()
    network.subscribe_changes(on_changes)
    network.configure(NetworkConfig(discover=True))
    app.channel(1, 5)
    area = network.areas[1]
    channel = area.channels[5]
    on_changes.assert_called_once_with(NetworkChanges(added=(area, channel)))
    # Only the first time
    app.channel(1, 5)
    on_changes.assert_called_once()
    on_changes.reset_mock()
    app.preset(1, 3)
    preset = area.presets[3]
    on_changes.assert_called_once_with(NetworkChanges(added=(preset,)))
    on_changes.reset_mock()
    assert app.dyn.forget_device("dynalite_area_1_channel_5")
    on_changes.assert_called_once_with(NetworkChanges(removed=(channel,)))
    # Without discovery there is nothing to tell
    network.configure(NetworkConfig())
    on_changes.reset_mock()
    app.channel(2, 5)
    app.preset(2, 5)
    on_changes.assert_not_called()


def test_dict_tells_too():
    """Test that the dict configuration tells the same subscribers."""
    app = App()
    on_changes = Mock()
    app.dyn.network.subscribe_changes(on_changes)
    app.configure({"1": LAMP})
    area = app.dyn.network.areas[1]
    on_changes.assert_called_once_with(NetworkChanges(added=(area, area.channels[1])))


def test_keeps_connection():
    """Test that the gateway keeps its address and name."""
    app = App()
    app.dyn.configure({"host": "gateway.test", "port": 50000, "name": "House"})
    app.dyn.network.configure(NetworkConfig(areas={12: KIDS_ROOM}))
    assert (app.dyn._host, app.dyn._port) == ("gateway.test", 50000)
    assert app.dyn.name == "House"


def test_devices_follow():
    """Test that the devices are there for a typed configuration too."""
    app = App()
    app.dyn.network.configure(NetworkConfig(areas={12: KIDS_ROOM}))
    assert [device.unique_id for device in app.added] == [
        "dynalite_area_12_channel_3",
        "dynalite_area_12_preset_3",
    ]
    app.dyn.network.configure(NetworkConfig())
    assert set(app.removed) == set(app.added)
