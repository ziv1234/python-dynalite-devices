"""Tests for forgetting devices with DynaliteDevices.forget_device."""

import asyncio
from unittest.mock import patch

import pytest

import dynalite_devices_lib.const as dyn_const
from dynalite_devices_lib.dynet import DynetPacket

from .common import packet_notification, preset_notification


def area_config(areas, **kwargs):
    """Create a bridge config with some areas."""
    return {
        dyn_const.CONF_ACTIVE: False,
        dyn_const.CONF_AREA: areas,
        dyn_const.CONF_PRESET: {"1": {}},
        **kwargs,
    }


async def receive_preset(mock_gateway, area, preset):
    """Receive a preset report and check the notifications."""
    packet = DynetPacket.report_area_preset_packet(area, preset)
    await mock_gateway.receive(packet)
    await mock_gateway.check_notifications(
        [packet_notification(packet.raw_msg), preset_notification(area, preset)]
    )


async def receive_channel(mock_gateway, area, channel, level):
    """Receive a channel level command and check the notification."""
    packet = DynetPacket.set_channel_level_packet(area, channel, level, 0)
    await mock_gateway.receive(packet)
    await mock_gateway.check_notifications([packet_notification(packet.raw_msg)])


@pytest.mark.asyncio
async def test_forget_and_reconfigure(mock_gateway):
    """Test that a forgotten device is created again by the next configure."""
    config = area_config({"1": {dyn_const.CONF_CHANNEL: {"1": {}, "2": {}}}})
    [channel_1, channel_2, preset_1] = mock_gateway.configure_dyn_dev(config, 3)
    assert await mock_gateway.async_setup_dyn_dev()
    await mock_gateway.check_single_update(None)
    dyn_dev = mock_gateway.dyn_dev
    assert not dyn_dev.forget_device("dynalite_area_9_channel_1")
    assert not dyn_dev.forget_device("something_else")
    assert dyn_dev.forget_device("dynalite_area_1_channel_1")
    assert not dyn_dev.forget_device("dynalite_area_1_channel_1")
    assert dyn_dev.forget_device("dynalite_area_1_preset_1")
    await mock_gateway.check_writes([])
    await mock_gateway.check_updates([])
    # the same config again brings back only the forgotten devices
    new_devices = mock_gateway.configure_dyn_dev(config, 2)
    assert [device.unique_id for device in new_devices] == [
        "dynalite_area_1_channel_1",
        "dynalite_area_1_preset_1",
    ]
    [new_channel_1, new_preset_1] = new_devices
    assert new_channel_1 is not channel_1
    assert new_preset_1 is not preset_1
    assert new_channel_1.available and new_preset_1.available
    mock_gateway.configure_dyn_dev(config, 0)
    # bus traffic updates the new devices only
    await receive_channel(mock_gateway, 1, 1, 1.0)
    await mock_gateway.check_single_update(new_channel_1)
    assert new_channel_1.is_on
    assert not channel_1.is_on
    await receive_channel(mock_gateway, 1, 2, 1.0)
    await mock_gateway.check_single_update(channel_2)
    await receive_preset(mock_gateway, 1, 1)
    await mock_gateway.check_single_update(new_preset_1)
    assert new_preset_1.is_on
    assert not preset_1.is_on


@pytest.mark.asyncio
async def test_forget_configured_device_found_again(mock_gateway):
    """Test that bus traffic creates a forgotten, still configured device."""
    config = area_config({"1": {dyn_const.CONF_CHANNEL: {"1": {}}}})
    [channel_1, _] = mock_gateway.configure_dyn_dev(config, 2)
    assert await mock_gateway.async_setup_dyn_dev()
    await mock_gateway.check_single_update(None)
    assert mock_gateway.dyn_dev.forget_device(channel_1.unique_id)
    mock_gateway.new_dev_func.reset_mock()
    await receive_channel(mock_gateway, 1, 1, 1.0)
    mock_gateway.new_dev_func.assert_called_once()
    [new_channel_1] = mock_gateway.new_dev_func.mock_calls[0][1][0]
    assert new_channel_1.unique_id == channel_1.unique_id
    assert new_channel_1 is not channel_1
    await mock_gateway.check_single_update(new_channel_1)


@pytest.mark.asyncio
async def test_forget_device_of_removed_area(mock_gateway):
    """Test that a forgotten device of a removed area stays gone until re-added."""
    area_1 = {"1": {dyn_const.CONF_CHANNEL: {"1": {}}}}
    area_2 = {"2": {dyn_const.CONF_NAME: "Two", dyn_const.CONF_CHANNEL: {"3": {}}}}
    [_, _, channel_3, preset_2] = mock_gateway.configure_dyn_dev(
        area_config({**area_1, **area_2}), 4
    )
    assert await mock_gateway.async_setup_dyn_dev()
    await mock_gateway.check_single_update(None)
    # area 2 is removed from the config, its devices are kept but unavailable
    mock_gateway.configure_dyn_dev(area_config(area_1), 0)
    await mock_gateway.check_updates([channel_3, preset_2])
    assert not channel_3.available
    assert not preset_2.available
    assert channel_3.name == "Two Channel 3"
    dyn_dev = mock_gateway.dyn_dev
    assert dyn_dev.forget_device(channel_3.unique_id)
    assert dyn_dev.forget_device(preset_2.unique_id)
    # another configure does not bring them back
    mock_gateway.configure_dyn_dev(area_config(area_1), 0)
    # adding the area back creates new devices with its settings
    [new_channel_3, new_preset_2] = mock_gateway.configure_dyn_dev(
        area_config({**area_1, **area_2}), 2
    )
    assert new_channel_3.unique_id == channel_3.unique_id
    assert new_channel_3 is not channel_3
    assert new_channel_3.name == "Two Channel 3"
    assert new_preset_2.unique_id == preset_2.unique_id


@pytest.mark.asyncio
async def test_forget_device_of_removed_area_traffic(mock_gateway):
    """Test that bus traffic finds a forgotten device like an unknown one."""
    area_2 = {"2": {dyn_const.CONF_CHANNEL: {"3": {}}}}
    [channel_3, preset_2] = mock_gateway.configure_dyn_dev(area_config(area_2), 2)
    assert await mock_gateway.async_setup_dyn_dev()
    await mock_gateway.check_single_update(None)
    mock_gateway.configure_dyn_dev(area_config({}), 0)
    await mock_gateway.check_updates([channel_3, preset_2])
    assert mock_gateway.dyn_dev.forget_device(channel_3.unique_id)
    assert mock_gateway.dyn_dev.forget_device(preset_2.unique_id)
    # without autodiscover, it is created hidden and not announced
    await receive_channel(mock_gateway, 2, 3, 1.0)
    await receive_preset(mock_gateway, 2, 1)
    mock_gateway.new_dev_func.assert_not_called()
    await mock_gateway.check_updates([])


@pytest.mark.asyncio
async def test_forget_device_of_removed_area_autodiscover(mock_gateway):
    """Test that bus traffic announces a forgotten device with autodiscover."""
    area_2 = {"2": {dyn_const.CONF_CHANNEL: {"3": {}}}}
    [channel_3, preset_1] = mock_gateway.configure_dyn_dev(
        area_config(area_2, **{dyn_const.CONF_AUTO_DISCOVER: True}), 2
    )
    assert await mock_gateway.async_setup_dyn_dev()
    await mock_gateway.check_single_update(None)
    config = area_config({}, **{dyn_const.CONF_AUTO_DISCOVER: True})
    mock_gateway.configure_dyn_dev(config, 0)
    await mock_gateway.check_updates([channel_3, preset_1])
    assert mock_gateway.dyn_dev.forget_device(channel_3.unique_id)
    mock_gateway.configure_dyn_dev(config, 0)
    await receive_channel(mock_gateway, 2, 3, 1.0)
    mock_gateway.new_dev_func.assert_called_once()
    [new_channel_3] = mock_gateway.new_dev_func.mock_calls[0][1][0]
    assert new_channel_3.unique_id == channel_3.unique_id
    assert not new_channel_3.hidden
    await mock_gateway.check_single_update(new_channel_3)


@pytest.mark.asyncio
async def test_forget_discovered_device(mock_gateway):
    """Test that configure does not bring back a forgotten discovered device."""
    config = area_config(
        {"1": {dyn_const.CONF_NO_DEFAULT: True}},
        **{dyn_const.CONF_AUTO_DISCOVER: True},
    )
    mock_gateway.configure_dyn_dev(config, 0)
    assert await mock_gateway.async_setup_dyn_dev()
    await mock_gateway.check_single_update(None)
    await receive_channel(mock_gateway, 1, 5, 1.0)
    [channel_5] = mock_gateway.new_dev_func.mock_calls[0][1][0]
    await mock_gateway.check_single_update(channel_5)
    assert mock_gateway.dyn_dev.forget_device(channel_5.unique_id)
    mock_gateway.configure_dyn_dev(config, 0)


@pytest.mark.asyncio
async def test_forget_room_switch(mock_gateway):
    """Test forgetting a room switch and the presets it uses."""
    config = area_config({"2": {dyn_const.CONF_TEMPLATE: dyn_const.CONF_ROOM}})
    [room] = mock_gateway.configure_dyn_dev(config, 1)
    assert await mock_gateway.async_setup_dyn_dev()
    await mock_gateway.check_single_update(None)
    dyn_dev = mock_gateway.dyn_dev
    # the hidden presets are used by the room switch
    assert not dyn_dev.forget_device("dynalite_area_2_preset_1")
    assert not dyn_dev.forget_device("dynalite_area_2_preset_4")
    assert dyn_dev.forget_device(room.unique_id)
    assert not dyn_dev.forget_device(room.unique_id)
    # the old room switch no longer follows its presets
    await receive_preset(mock_gateway, 2, 1)
    await mock_gateway.check_updates([])
    [new_room] = mock_gateway.configure_dyn_dev(config, 1)
    assert new_room.unique_id == room.unique_id
    assert new_room is not room
    assert new_room.is_on
    await receive_preset(mock_gateway, 2, 4)
    # the preset that turns on and the one that turns off
    await mock_gateway.check_updates([new_room, new_room])
    assert not new_room.is_on
    assert not dyn_dev.forget_device("dynalite_area_2_preset_1")


@pytest.mark.asyncio
async def test_forget_room_switch_of_removed_area(mock_gateway):
    """Test that a forgotten room switch of a removed area stays gone."""
    room_area = {"2": {dyn_const.CONF_TEMPLATE: dyn_const.CONF_ROOM}}
    [room] = mock_gateway.configure_dyn_dev(area_config(room_area), 1)
    assert await mock_gateway.async_setup_dyn_dev()
    await mock_gateway.check_single_update(None)
    mock_gateway.configure_dyn_dev(area_config({}), 0)
    await mock_gateway.check_single_update(room)
    assert not room.available
    dyn_dev = mock_gateway.dyn_dev
    assert dyn_dev.forget_device(room.unique_id)
    # its presets are no longer used, but are still hidden
    assert dyn_dev.forget_device("dynalite_area_2_preset_1")
    mock_gateway.configure_dyn_dev(area_config({}), 0)
    [new_room] = mock_gateway.configure_dyn_dev(area_config(room_area), 1)
    assert new_room.unique_id == room.unique_id


@pytest.mark.asyncio
async def test_forget_time_cover(mock_gateway):
    """Test forgetting a time cover and the channel and presets it uses."""
    config = area_config(
        {
            "1": {
                dyn_const.CONF_TEMPLATE: dyn_const.CONF_TIME_COVER,
                dyn_const.CONF_DURATION: 0.5,
                dyn_const.CONF_CHANNEL_COVER: 4,
                dyn_const.CONF_CHANNEL: {"4": {}},
                dyn_const.CONF_PRESET: {"1": {}, "2": {}, "3": {}},
            }
        },
        **{dyn_const.CONF_POLL_TIMER: 0.05},
    )
    [channel_4, _, _, _, cover] = mock_gateway.configure_dyn_dev(config, 5)
    assert await mock_gateway.async_setup_dyn_dev()
    await mock_gateway.check_single_update(None)
    dyn_dev = mock_gateway.dyn_dev
    assert not dyn_dev.forget_device(channel_4.unique_id)
    assert not dyn_dev.forget_device("dynalite_area_1_preset_1")
    # start opening, then forget the cover while it moves
    await receive_preset(mock_gateway, 1, 1)
    assert cover.is_opening
    assert dyn_dev.forget_device(cover.unique_id)
    await asyncio.sleep(0.15)
    mock_gateway.update_dev_func.reset_mock()
    await asyncio.sleep(0.15)
    await receive_preset(mock_gateway, 1, 2)
    # only the preset devices are updated, the old cover stays still
    await mock_gateway.check_updates(
        [
            dyn_dev._added_presets[1][1],
            dyn_dev._added_presets[1][2],
            dyn_dev._added_presets[1][3],
        ]
    )
    assert cover.is_opening
    # now the channel and the presets can be forgotten too
    assert dyn_dev.forget_device(channel_4.unique_id)
    assert dyn_dev.forget_device("dynalite_area_1_preset_1")
    new_devices = mock_gateway.configure_dyn_dev(config, 3)
    assert [device.unique_id for device in new_devices] == [
        "dynalite_area_1_channel_4",
        "dynalite_area_1_preset_1",
        "dynalite_area_1_time_cover",
    ]
    [new_channel_4, new_preset_1, new_cover] = new_devices
    assert new_cover.get_device(1) is new_preset_1
    assert new_cover.get_device(4) is new_channel_4
    assert not dyn_dev.forget_device(new_channel_4.unique_id)
    # the new cover follows the new preset
    await receive_preset(mock_gateway, 1, 1)
    assert new_cover.is_opening
    assert dyn_dev.forget_device(new_cover.unique_id)
    mock_gateway.update_dev_func.reset_mock()
    await asyncio.sleep(0.1)
    await mock_gateway.check_updates([])


@pytest.mark.asyncio
async def test_forget_temperature_panel(mock_gateway):
    """Test forgetting a panel temperature sensor and adding it back."""
    with (
        patch("dynalite_devices_lib.temperature.TEMPERATURE_MIN_REQUEST_GAP", 1000),
        patch("dynalite_devices_lib.temperature.TEMPERATURE_POLL_PERIOD", 1000),
    ):
        await _check_forget_temperature_panel(mock_gateway)


async def _check_forget_temperature_panel(mock_gateway):
    """Run the temperature panel test with slow polling."""

    def config(panels):
        return {
            dyn_const.CONF_ACTIVE: False,
            dyn_const.CONF_TEMPERATURE: {dyn_const.CONF_PANEL: panels},
        }

    def reply(box):
        msg = [0x5C, 0xFD, box, 0xB8, 0x12, 20, 0]
        msg.append(DynetPacket.calc_sum(msg))
        return msg

    async def receive_reply(box, updated):
        msg = reply(box)
        await mock_gateway.receive_message(bytearray(msg))
        await mock_gateway.check_notifications([packet_notification(msg)])
        await mock_gateway.check_updates(updated)

    [panel_1, panel_2] = mock_gateway.configure_dyn_dev(config([1, 2]), 2)
    assert await mock_gateway.async_setup_dyn_dev()
    await mock_gateway.check_single_update(None)
    await mock_gateway.check_single_write(
        DynetPacket.request_physical_state_packet(0xFD, 1, 0x12)
    )
    dyn_dev = mock_gateway.dyn_dev
    assert dyn_dev.forget_device(panel_1.unique_id)
    assert not dyn_dev.forget_device(panel_1.unique_id)
    # a reply for the forgotten panel is ignored
    await receive_reply(1, [])
    assert panel_1.temperature is None
    await receive_reply(2, [panel_2])
    # the same config brings it back
    [new_panel_1] = mock_gateway.configure_dyn_dev(config([1, 2]), 1)
    assert new_panel_1.unique_id == panel_1.unique_id
    assert new_panel_1 is not panel_1
    await receive_reply(1, [new_panel_1])
    assert new_panel_1.temperature == 20.0
    # a panel that is no longer configured
    mock_gateway.configure_dyn_dev(config([2]), 0)
    await mock_gateway.check_single_update(new_panel_1)
    assert dyn_dev.forget_device(new_panel_1.unique_id)
    mock_gateway.configure_dyn_dev(config([]), 0)
    await mock_gateway.check_single_update(panel_2)
    [newer_panel_1] = mock_gateway.configure_dyn_dev(config([1]), 1)
    assert newer_panel_1.unique_id == panel_1.unique_id
    await mock_gateway.check_writes([])
