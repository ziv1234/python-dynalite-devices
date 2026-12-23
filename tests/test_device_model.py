"""Tests for what each device belongs to, and how it is named within that."""

import pytest

import dynalite_devices_lib.const as dyn_const
from dynalite_devices_lib.network import Area, Panel


def kids_room(**settings):
    """Return a configuration with one area, 12."""
    return {
        dyn_const.CONF_ACTIVE: False,
        dyn_const.CONF_AREA: {"12": {dyn_const.CONF_NAME: "Kids room", **settings}},
    }


def names(devices):
    """Return the name within the parent and the full name of each device."""
    return {device.unique_id: (device.item_name, device.name) for device in devices}


@pytest.mark.asyncio
async def test_channels_and_presets(mock_gateway):
    """Test that channels and presets are items of their area."""
    devices = mock_gateway.configure_dyn_dev(
        kids_room(
            nodefault=True,
            channel={
                "3": {},
                "4": {
                    dyn_const.CONF_NAME: "Fan",
                    dyn_const.CONF_CHANNEL_TYPE: "switch",
                },
            },
            preset={"1": {dyn_const.CONF_NAME: "Bright"}, "2": {}},
        ),
        4,
    )
    assert names(devices) == {
        "dynalite_area_12_channel_3": ("Channel 3", "Kids room Channel 3"),
        "dynalite_area_12_channel_4": ("Fan", "Kids room Fan"),
        "dynalite_area_12_preset_1": ("Bright", "Kids room Bright"),
        "dynalite_area_12_preset_2": ("Preset 2", "Kids room Preset 2"),
    }
    area = devices[0].parent
    assert isinstance(area, Area)
    assert (area.number, area.name, repr(area)) == (12, "Kids room", "Area(12)")
    assert all(device.parent is area for device in devices)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("template", "unique_id"),
    [
        (dyn_const.CONF_ROOM, "dynalite_area_12_room_switch"),
        (dyn_const.CONF_TIME_COVER, "dynalite_area_12_time_cover"),
    ],
)
async def test_whole_area(mock_gateway, template, unique_id):
    """Test that a room switch and a time cover stand for their area."""
    [device] = mock_gateway.configure_dyn_dev(kids_room(template=template))
    assert names([device]) == {unique_id: (None, "Kids room")}
    assert isinstance(device.parent, Area)
    assert device.parent.number == 12


@pytest.mark.asyncio
async def test_item_named_like_its_area(mock_gateway):
    """Test that an item with the same name as its area still has a name."""
    same_name = {dyn_const.CONF_NAME: "Kids room"}
    devices = mock_gateway.configure_dyn_dev(
        kids_room(nodefault=True, channel={"3": same_name}, preset={"1": same_name}),
        2,
    )
    assert names(devices) == {
        "dynalite_area_12_channel_3": ("Kids room", "Kids room Kids room"),
        "dynalite_area_12_preset_1": ("Kids room", "Kids room"),
    }


@pytest.mark.asyncio
async def test_renamed_area(mock_gateway):
    """Test that an area stays the same object, with its new name."""
    config = kids_room(template=dyn_const.CONF_ROOM)
    [device] = mock_gateway.configure_dyn_dev(config)
    area = device.parent
    config[dyn_const.CONF_AREA]["12"][dyn_const.CONF_NAME] = "Playroom"
    mock_gateway.configure_dyn_dev(config, 0)
    assert device.parent is area
    assert area.name == "Playroom"
    await mock_gateway.check_single_update(device)


@pytest.mark.asyncio
async def test_panel_temperature(mock_gateway):
    """Test that a panel's temperature belongs to the panel, not to an area."""
    [device] = mock_gateway.configure_dyn_dev(
        {
            dyn_const.CONF_ACTIVE: False,
            dyn_const.CONF_TEMPERATURE: {
                dyn_const.CONF_PANEL: {"5": {dyn_const.CONF_NAME: "Hall panel"}}
            },
        }
    )
    assert names([device]) == {
        "dynalite_device_fd_5_temperature": ("Temperature", "Hall panel")
    }
    panel = device.parent
    assert isinstance(panel, Panel)
    assert (panel.device_code, panel.box, panel.name) == (0xFD, 5, "Hall panel")
    assert repr(panel) == "Panel(0xFD, 5)"
    assert device.parent is panel
