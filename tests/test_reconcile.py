"""Tests for bringing the devices in line with a new configuration.

These run without a gateway: events are handed over directly.
"""

import random
from unittest.mock import Mock

import pytest

import dynalite_devices_lib.const as dyn_const
from dynalite_devices_lib.dynalite_devices import DynaliteDevices
from dynalite_devices_lib.event import DynetEvent

ROOM = {"template": "room"}
COVER = {"template": "timecover", "open": 1, "close": 2, "stop": 3}
LAMP = {"channel": {"1": {"name": "Lamp"}}}
PRESETS = {"preset": {"1": {}, "4": {}}}


class App:
    """An application that records what the library tells it."""

    def __init__(self, handles_removal=True):
        """Create the library, as if it is connected."""
        self.added = []
        self.updated = []
        self.removed = []
        self.calls = []
        removal = {"remove_device_func": self._remove} if handles_removal else {}
        self.dyn = DynaliteDevices(
            new_device_func=self._add,
            update_device_func=self.updated.append,
            notification_func=Mock(),
            **removal,
        )
        self.dyn.connected = True
        self.dyn._loop = Mock()
        self.dyn._dynalite = Mock()

    def _add(self, devices):
        self.calls.append("add")
        self.added += devices

    def _remove(self, devices):
        self.calls.append("remove")
        self.removed += devices

    def configure(self, areas=None, **settings):
        """Configure, and return the short IDs of what was added/updated/removed."""
        areas = {
            area: {dyn_const.CONF_NO_DEFAULT: True, **config}
            for area, config in (areas or {}).items()
        }
        for calls in (self.added, self.updated, self.removed, self.calls):
            calls.clear()
        self.dyn.configure({"active": False, "area": areas, **settings})
        return ids(self.added), ids(self.updated), ids(self.removed)

    def preset(self, area, preset):
        """Receive a preset, and return the IDs of the devices this added."""
        return self._receive("PRESET", area=area, preset=preset)

    def channel(self, area, channel, raw_level=1):
        """Receive a channel level, and return the IDs of the devices this added."""
        return self._receive(
            "CHANNEL",
            area=area,
            channel=channel,
            action="cmd",
            target_level=raw_level,
        )

    def _receive(self, event_type, **data):
        self.added.clear()
        self.updated.clear()
        self.dyn.handle_event(DynetEvent(event_type, data))
        return ids(self.added)


def ids(devices):
    """Return the short IDs of devices, sorted."""
    return sorted(
        device.unique_id.removeprefix("dynalite_area_").removeprefix("dynalite_device_")
        for device in devices
    )


# What goes, comes and changes


@pytest.mark.parametrize(
    ("before", "after", "added", "updated", "removed"),
    [
        pytest.param({"1": LAMP}, {"1": LAMP}, [], [], [], id="same"),
        pytest.param(
            {"1": LAMP, "2": PRESETS},
            {"1": LAMP},
            [],
            [],
            ["2_preset_1", "2_preset_4"],
            id="area removed",
        ),
        pytest.param({"1": LAMP}, {"1": {}}, [], [], ["1_channel_1"], id="channel"),
        pytest.param(
            {"1": PRESETS},
            {"1": {"preset": {"1": {}}}},
            [],
            [],
            ["1_preset_4"],
            id="preset",
        ),
        pytest.param(
            {"1": LAMP},
            {"1": {"channel": {"1": {"name": "Spot"}}}},
            [],
            ["1_channel_1"],
            [],
            id="renamed channel",
        ),
        pytest.param(
            {"1": {**LAMP, **PRESETS}},
            {"1": {"name": "Hall", **LAMP, **PRESETS}},
            [],
            ["1_channel_1", "1_preset_1", "1_preset_4"],
            [],
            id="renamed area",
        ),
        pytest.param(
            {"1": LAMP},
            {"1": {"channel": {"1": {"name": "Lamp", "type": "switch"}}}},
            ["1_channel_1"],
            [],
            ["1_channel_1"],
            id="channel type",
        ),
        pytest.param(
            {"1": {}}, {"1": ROOM}, ["1_room_switch"], [], [], id="none to room"
        ),
        pytest.param(
            {"1": ROOM},
            {"1": COVER},
            ["1_time_cover"],
            [],
            ["1_room_switch"],
            id="room to cover",
        ),
        pytest.param(
            {"1": COVER}, {"1": {}}, [], [], ["1_time_cover"], id="cover to none"
        ),
        pytest.param(
            {"1": COVER},
            {"1": {**COVER, "class": "blind", "duration": 5}},
            [],
            ["1_time_cover"],
            [],
            id="cover class",
        ),
        pytest.param(
            {"1": COVER},
            {"1": {**COVER, "tilt": 2}},
            ["1_time_cover"],
            [],
            ["1_time_cover"],
            id="cover tilt",
        ),
    ],
)
def test_transitions(before, after, added, updated, removed):
    """Test what each change of the configuration does."""
    app = App()
    app.configure(before)
    assert app.configure(after) == (added, updated, removed)
    assert app.calls == ["remove"] * bool(removed) + ["add"] * bool(added)
    # And nothing is left to do
    assert app.configure(after) == ([], [], [])


def test_default_presets_hidden_by_template():
    """Test that an area's default presets go when it gets a template, and back."""
    app = App()
    areas = {"1": {dyn_const.CONF_NO_DEFAULT: False}}
    assert app.configure(areas)[0] == ["1_preset_1", "1_preset_4"]
    assert app.configure({"1": ROOM}) == (
        ["1_room_switch"],
        [],
        ["1_preset_1", "1_preset_4"],
    )
    app.preset(1, 1)
    assert app.configure(areas) == (
        ["1_preset_1", "1_preset_4"],
        [],
        ["1_room_switch"],
    )
    # They know which one was recalled in the meantime
    assert [device.is_on for device in app.added] == [True, False]


def test_removed_panel():
    """Test that the temperature of a removed panel goes."""
    app = App()
    app.configure(temperature={"panel": [5, 6]})
    assert app.configure(temperature={"panel": [6]}) == ([], [], ["fd_5_temperature"])
    assert app.configure(temperature={"panel": {"6": {"name": "Hall"}}}) == (
        [],
        ["fd_6_temperature"],
        [],
    )
    assert app.configure(temperature={"panel": [5, 6]})[0] == ["fd_5_temperature"]


def random_areas(rng):
    """Return a random configuration of up to three areas."""
    areas = {}
    for area in rng.sample(["1", "2", "3"], rng.randint(0, 3)):
        config = {
            "name": rng.choice(["Hall", "Attic"]),
            dyn_const.CONF_NO_DEFAULT: rng.random() < 0.7,
            "preset": {
                preset: {"name": rng.choice("ab")}
                for preset in rng.sample(range(1, 6), rng.randint(0, 3))
            },
            "channel": {
                channel: {"type": rng.choice(["light", "switch"])}
                for channel in rng.sample(range(1, 4), rng.randint(0, 3))
            },
        }
        template = rng.choice([None, None, "room", "timecover", "trigger"])
        if template:
            config["template"] = template
        if template == "room":
            config["room_on"], config["room_off"] = rng.sample(range(1, 6), 2)
        elif template == "timecover":
            for conf, preset in zip(
                ("open", "close", "stop"), rng.sample(range(1, 6), 3), strict=True
            ):
                config[conf] = preset
            config["tilt"] = rng.choice([0, 2])
            config["channelcover"] = rng.choice([0, 1])
            config["class"] = rng.choice(["blind", "shutter"])
        areas[area] = config
    return areas


def describe(devices):
    """Return everything about devices that the configuration decides."""
    return {
        device.unique_id: (
            type(device),
            device.name,
            device.available,
            getattr(device, "device_class", None),
            [
                (num, attached.unique_id)
                for num, attached in getattr(device, "_devices", {}).items()
            ],
        )
        for device in devices
    }


@pytest.mark.parametrize("seed", range(200))
def test_like_a_new_start(seed):
    """Test that any series of configurations ends up like starting with the last."""
    rng = random.Random(seed)
    app = App()
    known = {}
    for _ in range(6):
        areas = random_areas(rng)
        app.configure(areas)
        for device in app.removed:
            assert known.pop(device.unique_id) is device
        for device in app.added:
            assert device.unique_id not in known
            known[device.unique_id] = device
        fresh = App()
        fresh.configure(areas)
        assert describe(known.values()) == describe(fresh.added)
        assert app.dyn.network.areas.keys() == fresh.dyn.network.areas.keys()
        for number, area in app.dyn.network.areas.items():
            fresh_area = fresh.dyn.network.areas[number]
            assert area.presets.keys() == fresh_area.presets.keys()
            assert area.channels.keys() == fresh_area.channels.keys()
            assert (area.cover is None) == (fresh_area.cover is None)


# State that is kept


@pytest.mark.parametrize("raw_level", [255, 128, 1])
def test_new_channel_type_keeps_level(raw_level):
    """Test that a light that becomes a switch, and back, keeps its state."""
    app = App()
    app.configure({"1": LAMP})
    app.channel(1, 1, raw_level)
    channel = app.dyn.network.areas[1].channels[1]
    level = channel.level
    app.configure({"1": {"channel": {"1": {"type": "switch"}}}})
    [switch] = app.added
    assert switch.category == "switch"
    assert switch.is_on == (level > 0)
    app.configure({"1": LAMP})
    [light] = app.added
    assert light.level == level
    assert app.dyn.network.areas[1].channels[1] is channel


def test_new_room_presets():
    """Test that a room switch follows its new presets, as the same device."""
    app = App()
    app.configure({"1": ROOM})
    [room] = app.added
    app.preset(1, 2)
    assert not room.is_on
    assert app.configure({"1": {**ROOM, "room_on": 2}}) == ([], ["1_room_switch"], [])
    assert room.is_on
    app.preset(1, 1)
    assert not room.is_on
    # The old preset does not reach it anymore
    app.preset(1, 7)
    app.preset(1, 1)
    assert app.updated == []


def test_new_cover_settings_keep_position():
    """Test that a cover keeps its position when its presets or tilt change."""
    app = App()
    app.configure({"1": COVER})
    [device] = app.added
    cover = app.dyn.network.areas[1].cover
    device.init_level(40)
    assert app.configure({"1": {**COVER, "stop": 7}}) == ([], [], [])
    app.dyn.select_preset = Mock()
    device._cover.send_stop()
    app.dyn.select_preset.assert_called_once_with(1, 7, 0)
    app.configure({"1": {**COVER, "tilt": 2}})
    [with_tilt] = app.added
    assert with_tilt.has_tilt
    assert not device.has_tilt
    assert with_tilt.current_cover_position == 40
    assert app.dyn.network.areas[1].cover is cover
    # Only the new device follows the cover
    app.updated.clear()
    app.preset(1, 1)
    assert set(app.updated) == {with_tilt}


def test_removed_cover_stops_its_timer():
    """Test that a cover that is removed while it moves is not followed anymore."""
    app = App()
    app.configure({"1": COVER})
    app.preset(1, 1)
    assert app.dyn._timer_callbacks
    app.configure({"1": ROOM})
    assert not app.dyn._timer_callbacks


# What was found on the bus


@pytest.mark.parametrize("areas", [{}, {"1": LAMP}])
def test_discovered_stays(areas):
    """Test that saving the configuration keeps what was discovered."""
    app = App()
    app.configure(areas, autodiscover=True)
    assert app.channel(1, 5) == ["1_channel_5"]
    [device] = app.added
    assert app.preset(1, 3) == ["1_preset_3"]
    # Also when autodiscovery is turned off: it only stops finding new ones
    for discover in (True, False):
        assert app.configure(areas, autodiscover=discover) == ([], [], [])
        assert device.available
        assert list(app.dyn.network.areas[1].presets) == [3]
    assert app.channel(1, 6) == []
    # Until it is forgotten
    assert app.dyn.forget_device(device.unique_id)
    assert app.dyn.forget_device("dynalite_area_1_preset_3")
    assert app.configure(areas) == ([], [], [])
    assert list(app.dyn.network.areas) == [int(area) for area in areas]


def test_discovered_then_configured():
    """Test that a discovered channel that gets configured can be removed again."""
    app = App()
    app.configure(autodiscover=True)
    app.channel(1, 1)
    assert app.configure({"1": LAMP}) == ([], ["1_channel_1"], [])
    assert app.configure({}) == ([], [], ["1_channel_1"])
    assert app.dyn.network.areas == {}


def test_seen_without_autodiscover():
    """Test that what was seen appears once autodiscovery is turned on."""
    app = App()
    app.configure({"1": {}})
    assert app.channel(1, 5) == []
    assert app.channel(2, 5) == []
    assert list(app.dyn.network.areas) == [1]
    assert app.dyn.network.areas[1].channels == {}
    added = ["1_channel_5", "2_channel_5"]
    assert app.configure({"1": {}}, autodiscover=True) == (added, [], [])
    assert all(device.is_on for device in app.added)
    assert list(app.dyn.network.areas) == [1, 2]


def test_seen_in_removed_area():
    """Test that nothing is left of a removed area that nobody discovered."""
    app = App()
    app.configure({"1": LAMP}, active="on")
    app.channel(1, 5)
    app.preset(1, 7)
    app.configure({}, active="on")
    app.dyn._dynalite.reset_mock()
    app.dyn.request_area_states()
    app.dyn._dynalite.request_area_preset.assert_not_called()


def test_forgotten_area_is_not_asked():
    """Test that an area with nothing left in it is not asked for its preset."""
    app = App()
    app.configure({}, autodiscover=True, active="on")
    app.channel(1, 5)
    app.dyn.request_area_states()
    app.dyn._dynalite.request_area_preset.assert_called_once()
    assert app.dyn.forget_device("dynalite_area_1_channel_5")
    app.dyn._dynalite.reset_mock()
    app.dyn.request_area_states()
    app.dyn._dynalite.request_area_preset.assert_not_called()


def test_discovered_hidden_by_template():
    """Test that a discovered preset goes when its area gets a template."""
    app = App()
    app.configure({"1": {}}, autodiscover=True)
    app.preset(1, 7)
    assert app.configure({"1": ROOM}, autodiscover=True) == (
        ["1_room_switch"],
        [],
        ["1_preset_7"],
    )
    assert app.preset(1, 7) == []


def test_removed_and_discovered():
    """Test that autodiscovery finds a removed channel that is still in use."""
    app = App()
    app.configure({"1": LAMP}, autodiscover=True)
    assert app.configure({"1": {}}, autodiscover=True)[2] == ["1_channel_1"]
    assert app.channel(1, 1) == ["1_channel_1"]
    assert app.added[0].name == "Area 1 Channel 1"


# Forgetting


def test_forget_between_configures():
    """Test that a forgotten device comes back once, and can be removed."""
    app = App()
    app.configure({"1": LAMP})
    assert app.dyn.forget_device("dynalite_area_1_channel_1")
    assert app.configure({"1": LAMP}) == (["1_channel_1"], [], [])
    assert app.dyn.forget_device("dynalite_area_1_channel_1")
    assert app.configure({}) == ([], [], [])


# Without remove_device_func


def test_without_removal_devices_are_kept():
    """Test that a removed device becomes unavailable, and comes back as it was."""
    app = App(handles_removal=False)
    areas = {"1": {"name": "Hall", **LAMP}, "2": ROOM, "3": COVER, "4": PRESETS}
    app.configure(areas)
    devices = list(app.added)
    everything = ids(devices)
    names = [
        (device.name, device.area_name, device.get_master_area) for device in devices
    ]
    assert app.configure({}) == ([], everything, [])
    assert not any(device.available for device in devices)
    # They are still named, as the application may show them
    assert names == [
        (device.name, device.area_name, device.get_master_area) for device in devices
    ]
    # Traffic does not bring them back
    app.channel(1, 1)
    app.preset(2, 1)
    app.preset(4, 1)
    assert not any(device.available for device in devices)
    assert app.configure(areas) == ([], everything, [])
    assert all(device.available for device in devices)


def test_without_removal_types_stay():
    """Test that a device is not replaced if the old one cannot be removed."""
    app = App(handles_removal=False)
    app.configure({"1": LAMP, "2": COVER})
    [light, cover] = app.added
    areas = {"1": {"channel": {"1": {"name": "Lamp", "type": "switch"}}}}
    assert app.configure({**areas, "2": {**COVER, "tilt": 2}}) == ([], [], [])
    assert light.category == "light"
    assert light.available
    assert not cover.has_tilt
    app.preset(2, 1)
    assert cover.is_opening


def test_without_removal_discovered_again():
    """Test that autodiscovery makes a removed device available again."""
    app = App(handles_removal=False)
    app.configure({"1": LAMP}, autodiscover=True)
    [light] = app.added
    app.configure({}, autodiscover=True)
    assert not light.available
    assert app.channel(1, 1) == []
    assert light.available
    assert app.updated == [light]


def test_unknown_type_removes_channel():
    """Test that a channel with a type we do not know goes, and can come back."""
    app = App()
    app.configure({"1": LAMP})
    unknown = {"1": {"channel": {"1": {"type": "fan"}}}}
    assert app.configure(unknown) == ([], [], ["1_channel_1"])
    assert app.configure({"1": LAMP}) == (["1_channel_1"], [], [])


def test_invalid_config_changes_nothing():
    """Test that a configuration that cannot be read leaves everything as it was."""
    app = App()
    app.configure({"1": LAMP})
    [light] = app.added
    with pytest.raises(ValueError):
        app.configure({"one": {}})
    assert light.available
    assert app.configure({"1": LAMP}) == ([], [], [])
