"""Tests for the channels of the network."""

import asyncio
from unittest.mock import Mock, patch

import pytest

import dynalite_devices_lib.const as dyn_const
from dynalite_devices_lib.dynet import DynetPacket
from dynalite_devices_lib.network import NotConnectedError

CHANNELS = {
    "1": {dyn_const.CONF_NAME: "Lamp", dyn_const.CONF_FADE: 0.5},
    "5": {dyn_const.CONF_NAME: "Fan", dyn_const.CONF_CHANNEL_TYPE: "switch"},
}


def kids_room(**settings):
    """Return a configuration with one area, 12, that sends no queries."""
    return {
        dyn_const.CONF_ACTIVE: False,
        dyn_const.CONF_AREA: {"12": {dyn_const.CONF_NO_DEFAULT: True, **settings}},
    }


async def start(gateway, config, num_devices=2):
    """Configure and connect, and return area 12 and the devices."""
    devices = gateway.configure_dyn_dev(config, num_devices)
    assert await gateway.async_setup_dyn_dev()
    await gateway.check_single_update(None)
    return gateway.dyn_dev.network.areas[12], devices


def ignore_callbacks(gateway):
    """Forget updates and notifications, which the device tests cover."""
    gateway.update_dev_func.reset_mock()
    gateway.notification_func.reset_mock()


async def receive(gateway, packet):
    """Receive a packet from the bus."""
    await gateway.receive(packet)
    ignore_callbacks(gateway)


@pytest.mark.asyncio
async def test_channels(mock_gateway):
    """Test the channels of a configuration."""
    config = kids_room(channel=CHANNELS)
    mock_gateway.configure_dyn_dev(config, 2)
    area = mock_gateway.dyn_dev.network.areas[12]
    channels = area.channels
    assert {num: channel.name for num, channel in channels.items()} == {
        1: "Lamp",
        5: "Fan",
    }
    lamp = channels[1]
    assert (lamp.number, lamp.area, repr(lamp)) == (1, area, "Channel(12, 1)")
    assert lamp.level is None
    # A rename keeps the object
    mock_gateway.configure_dyn_dev(kids_room(channel={"1": {}}), 0)
    assert area.channels == {1: lamp}
    assert lamp.name == "Channel 1"
    ignore_callbacks(mock_gateway)


@pytest.mark.asyncio
async def test_level_from_bus(mock_gateway):
    """Test that the level follows the bus, and changes are announced."""
    area, _ = await start(mock_gateway, kids_room(channel=CHANNELS))
    lamp, fan = area.channels.values()
    seen = []
    unsubscribe = lamp.subscribe(lambda: seen.append(lamp.level))
    # A report during a fade gives the actual level, not the target
    await receive(
        mock_gateway, DynetPacket.report_channel_level_packet(12, 1, 1.0, 0.0)
    )
    assert lamp.level == 0
    on = DynetPacket.set_channel_level_packet(12, 1, 1, 0)
    await receive(mock_gateway, on)
    await receive(mock_gateway, on)
    assert lamp.level == 1
    # A stop does not say at which level
    await receive(mock_gateway, DynetPacket.stop_channel_fade_packet(12, 1))
    assert seen == [0, 1]
    assert fan.level is None
    unsubscribe()
    await receive(mock_gateway, DynetPacket.set_channel_level_packet(12, 1, 0, 0))
    assert lamp.level == 0
    assert seen == [0, 1]


@pytest.mark.asyncio
async def test_level_above_full(mock_gateway):
    """Test that the raw level 0, which is brighter than full, is full."""
    area, _ = await start(mock_gateway, kids_room(channel=CHANNELS))
    message = [0x1C, 12, 0, 0x80, 0xFF, 0, 0xFF]
    message.append(DynetPacket.calc_sum(message))
    await mock_gateway.receive_message(bytes(message))
    ignore_callbacks(mock_gateway)
    assert area.channels[1].level == 1


@pytest.mark.asyncio
async def test_channel_discovered(mock_gateway):
    """Test that a channel seen on the bus is added."""
    mock_gateway.configure_dyn_dev(
        {dyn_const.CONF_ACTIVE: False, dyn_const.CONF_AUTO_DISCOVER: True}, 0
    )
    assert await mock_gateway.async_setup_dyn_dev()
    await mock_gateway.check_single_update(None)
    await receive(mock_gateway, DynetPacket.set_channel_level_packet(30, 2, 1, 0))
    [channel] = mock_gateway.dyn_dev.network.areas[30].channels.values()
    assert (channel.number, channel.name, channel.level) == (2, "Channel 2", 1)


@pytest.mark.asyncio
async def test_presets_and_levels(mock_gateway):
    """Test that only channels told to go to a preset use its level."""
    area, _ = await start(
        mock_gateway,
        kids_room(channel=CHANNELS, preset={"1": {dyn_const.CONF_LEVEL: 0.2}}),
        3,
    )
    lamp, fan = area.channels.values()
    await area.recall_preset(1)
    assert (lamp.level, fan.level) == (None, None)
    # 0x6B: fade channel 1, and then all channels, to preset 1
    for channel, levels in ((0, (0.2, None)), (0xFF, (0.2, 0.2))):
        message = [0x1C, 12, channel, 0x6B, 0, 0, 0xFF]
        message.append(DynetPacket.calc_sum(message))
        await mock_gateway.receive_message(bytes(message))
        assert (lamp.level, fan.level) == levels
    ignore_callbacks(mock_gateway)
    mock_gateway.reset()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("channel", "level", "fade", "packet"),
    [
        (1, 1, None, "1c0c0180ff19ff40"),  # the configured fade, 0.5
        (5, 1, None, "1c0c01800000ff58"),
        (1, 1, 0, "1c0c0180ff00ff59"),
        (1, 0.2, 0, "1c0ccc80ff00ff8e"),
        (1, 0, 2.3, "1c0cff80ff72ffe9"),
        (1, 1, 60, "1c0c0180ffffff5a"),  # shortened to 5.1
    ],
)
async def test_set_level(mock_gateway, channel, level, fade, packet):
    """Test setting a level: the same bytes and device state as before."""
    area, devices = await start(mock_gateway, kids_room(channel=CHANNELS))
    item = area.channels[channel]
    on_change = Mock()
    item.subscribe(on_change)
    await item.set_level(level, fade)
    assert item.level == pytest.approx(level, abs=0.004)
    on_change.assert_called_once_with()
    [device] = [dev for dev in devices if dev.item_name == item.name]
    assert device.is_on == (level > 0)
    await mock_gateway.check_single_update(device)
    assert mock_gateway.in_buffer.hex() == packet
    mock_gateway.reset()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("level", "fade"), [(-0.1, 0), (1.1, 0), (float("nan"), 0), (1, -1), (1, -0.01)]
)
async def test_set_level_invalid(mock_gateway, level, fade):
    """Test that invalid values are refused, not sent."""
    area, _ = await start(mock_gateway, kids_room(channel=CHANNELS))
    with pytest.raises(ValueError):
        await area.channels[1].set_level(level, fade)
    await mock_gateway.check_writes([])
    assert area.channels[1].level is None


@pytest.mark.asyncio
async def test_set_level_while_disconnected(mock_gateway):
    """Test that setting a level fails at once, and is not queued."""
    area, _ = await start(mock_gateway, kids_room(channel=CHANNELS))
    with patch("dynalite_devices_lib.dynalite.CONNECTION_RETRY_DELAY", 0.1):
        await mock_gateway.shutdown()
        await mock_gateway.check_single_update(None)
        with pytest.raises(NotConnectedError):
            await area.channels[1].set_level(1)
        await mock_gateway.async_setup_server()
        await asyncio.sleep(0.2)
    await mock_gateway.check_single_update(None)
    await mock_gateway.check_writes([])
    assert area.channels[1].level is None


@pytest.mark.asyncio
async def test_restored_level_is_not_the_channel_level(mock_gateway):
    """Test that a level restored in a light stays with the light."""
    area, [light, _] = await start(mock_gateway, kids_room(channel=CHANNELS))
    light.init_level(135)
    assert light.brightness == 135
    assert area.channels[1].level is None
