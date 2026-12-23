"""Tests for behaviour that existing installs rely on and a rewrite could lose.

The expected bytes are written out, not built with DynetPacket, so that a change
to what we send fails here. They are what 0.1.49 sends.
"""

import asyncio
from itertools import pairwise
from unittest.mock import patch

import pytest

import dynalite_devices_lib.const as dyn_const
from dynalite_devices_lib.dynet import DynetPacket

from .common import packet_notification, preset_notification


def area_config(**settings):
    """Return a configuration with only area 12, that sends no queries."""
    return {
        dyn_const.CONF_ACTIVE: False,
        dyn_const.CONF_AREA: {"12": {dyn_const.CONF_NO_DEFAULT: True, **settings}},
    }


async def start(gateway, config, num_devices=1):
    """Configure and connect, and return the devices by the end of their ID."""
    devices = gateway.configure_dyn_dev(config, num_devices)
    assert await gateway.async_setup_dyn_dev()
    await gateway.check_single_update(None)
    return {
        device.unique_id.removeprefix("dynalite_area_12_"): device for device in devices
    }


async def sent(gateway):
    """Return the packets that reached the gateway, in order, as hex."""
    await asyncio.sleep(0.05)
    data = bytes(gateway.in_buffer)
    gateway.reset()
    return [data[i : i + 8].hex() for i in range(0, len(data), 8)]


def ignore_callbacks(gateway):
    """Forget updates and notifications that the test is not about."""
    gateway.update_dev_func.reset_mock()
    gateway.notification_func.reset_mock()


# What we send


@pytest.mark.asyncio
async def test_brightness_bytes(mock_gateway):
    """Test the level byte for every brightness, and the brightness it gives."""
    devices = await start(mock_gateway, area_config(channel={"1": {}}))
    light = devices["channel_1"]
    result = []
    for brightness in range(256):
        await light.async_turn_on(brightness=brightness)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        result.append(light.brightness)
    packets = [bytes.fromhex(packet) for packet in await sent(mock_gateway)]
    # The level is inverted, and rounded towards the brighter value. 0 is never sent
    assert [packet[2] for packet in packets] == [255 - b for b in range(255)] + [1]
    assert result == [*range(254), 255, 255]
    ignore_callbacks(mock_gateway)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("channel", "fade", "packet"),
    [
        (1, 0, "1c0c0180ff00ff59"),
        (4, 0, "1c0c0183ff00ff56"),
        (5, 0, "1c0c01800000ff58"),
        (8, 0, "1c0c01830000ff55"),
        (9, 0, "1c0c01800100ff57"),
        (64, 0, "1c0c01830e00ff47"),
        (1, 0.5, "1c0c0180ff19ff40"),
        # Steps of 20 ms are rounded down after a float division: 114, not 115
        (1, 2.3, "1c0c0180ff72ffe7"),
        (1, 5.1, "1c0c0180fffeff5b"),
        # Longer fades than fit are shortened
        (1, 60, "1c0c0180ffffff5a"),
    ],
)
@pytest.mark.parametrize("channel_type", ["light", "switch"])
async def test_channel_bytes(mock_gateway, channel, fade, packet, channel_type):
    """Test the packet that turns a channel on."""
    settings = {dyn_const.CONF_FADE: fade, dyn_const.CONF_CHANNEL_TYPE: channel_type}
    devices = await start(mock_gateway, area_config(channel={str(channel): settings}))
    await devices[f"channel_{channel}"].async_turn_on()
    assert await sent(mock_gateway) == [packet]
    ignore_callbacks(mock_gateway)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("preset", "fade", "packet"),
    [
        (1, 0, "1c0c00000000ffd9"),
        (4, 0, "1c0c00030000ffd6"),
        (5, 0, "1c0c000a0000ffcf"),
        (8, 0, "1c0c000d0000ffcc"),
        (9, 0, "1c0c00000001ffd8"),
        (64, 0, "1c0c000d0007ffc5"),
        (1, 0.5, "1c0c19000000ffc0"),
        (1, 2.3, "1c0c72000000ff67"),
        (1, 5.1, "1c0cfe000000ffdb"),
        (1, 60, "1c0cb8000b00ff16"),
        (1, 1310, "1c0cdc00ff00fffe"),
    ],
)
async def test_preset_bytes(mock_gateway, preset, fade, packet):
    """Test the packet that recalls a preset."""
    settings = {dyn_const.CONF_FADE: fade}
    devices = await start(mock_gateway, area_config(preset={str(preset): settings}))
    await devices[f"preset_{preset}"].async_turn_on()
    assert await sent(mock_gateway) == [packet]
    ignore_callbacks(mock_gateway)


@pytest.mark.asyncio
async def test_query_bytes(mock_gateway):
    """Test the packets that ask for a preset and for channel levels."""
    config = area_config(channel={"1": {}, "64": {}})
    config[dyn_const.CONF_AREA]["12"][dyn_const.CONF_QUERY_CHANNEL] = 6
    config[dyn_const.CONF_ACTIVE] = dyn_const.ACTIVE_INIT
    await start(mock_gateway, config, 2)
    assert await sent(mock_gateway) == [
        "1c0c00630500ff71",
        "1c0c00610000ff78",
        "1c0c3f610000ff39",
    ]


@pytest.mark.asyncio
async def test_commands_are_spaced_and_in_order(mock_gateway_with_delay):
    """Test that a burst is sent in order, 0.2 s apart, with the state set at once."""
    gateway = mock_gateway_with_delay
    devices = await start(
        gateway, area_config(channel={str(channel): {} for channel in range(1, 5)}), 4
    )
    loop = asyncio.get_running_loop()
    for light in devices.values():
        await light.async_turn_on()
    await asyncio.sleep(0.02)
    assert all(light.is_on for light in devices.values())
    assert len(gateway.in_buffer) <= 8
    arrivals = []
    deadline = loop.time() + 3
    while len(arrivals) < 4 and loop.time() < deadline:
        if len(gateway.in_buffer) >= (len(arrivals) + 1) * 8:
            arrivals.append(loop.time())
        await asyncio.sleep(0.005)
    gaps = [later - earlier for earlier, later in pairwise(arrivals)]
    assert len(gaps) == 3
    # Some leeway below, for the polling. Slow machines can only make them longer
    assert min(gaps) > 0.15
    assert await sent(gateway) == [
        "1c0c0180ff00ff59",
        "1c0c0181ff00ff58",
        "1c0c0182ff00ff57",
        "1c0c0183ff00ff56",
    ]
    ignore_callbacks(gateway)


# State after our own commands


@pytest.mark.asyncio
async def test_command_while_disconnected(mock_gateway):
    """Test that a command sets the state at once, and is sent after a reconnect."""
    devices = await start(
        mock_gateway, area_config(channel={"1": {}}, preset={"1": {}, "4": {}}), 3
    )
    with patch("dynalite_devices_lib.dynalite.CONNECTION_RETRY_DELAY", 0.1):
        await mock_gateway.shutdown()
        await asyncio.sleep(0.05)
        await mock_gateway.check_single_update(None)
        assert not devices["channel_1"].available
        await devices["channel_1"].async_turn_on(brightness=51)
        await mock_gateway.check_single_update(devices["channel_1"])
        assert devices["channel_1"].brightness == 51
        await devices["preset_4"].async_turn_on()
        await mock_gateway.check_updates([devices["preset_1"], devices["preset_4"]])
        await mock_gateway.check_notifications([preset_notification(12, 4)])
        assert devices["preset_4"].is_on
        await mock_gateway.async_setup_server()
        await asyncio.sleep(0.2)
        await mock_gateway.check_single_update(None)
    assert await sent(mock_gateway) == ["1c0ccc80ff00ff8e", "1c0c00030000ffd6"]
    assert devices["channel_1"].brightness == 51
    assert devices["preset_4"].is_on


@pytest.mark.asyncio
async def test_own_preset_queries_channels(mock_gateway):
    """Test that recalling a preset asks for channel levels, if active is on."""
    config = area_config(channel={"1": {}, "2": {}}, preset={"1": {}})
    config[dyn_const.CONF_ACTIVE] = dyn_const.ACTIVE_ON
    devices = await start(mock_gateway, config, 3)
    await sent(mock_gateway)  # the queries at startup
    await devices["preset_1"].async_turn_on()
    assert await sent(mock_gateway) == [
        "1c0c00000000ffd9",
        "1c0c00610000ff78",
        "1c0c01610000ff77",
    ]
    ignore_callbacks(mock_gateway)


@pytest.mark.asyncio
async def test_preset_off_is_silent(mock_gateway):
    """Test that turning off a preset clears its state and tells nobody."""
    devices = await start(mock_gateway, area_config(preset={"1": {}, "4": {}}), 2)
    await devices["preset_1"].async_turn_on()
    await sent(mock_gateway)
    ignore_callbacks(mock_gateway)
    await devices["preset_1"].async_turn_off()
    assert await sent(mock_gateway) == []
    assert not devices["preset_1"].is_on
    assert not devices["preset_4"].is_on
    await mock_gateway.check_updates([])
    await mock_gateway.check_notifications([])


# State from the bus


@pytest.mark.asyncio
@pytest.mark.parametrize("ours", [True, False])
async def test_preset_recall_leaves_channels(mock_gateway, ours):
    """Test that recalling a preset with a level does not change the channels.

    The level is only used when a channel is told to go to a preset, which
    test_light_to_preset and test_all_channels_to_preset cover.
    """
    devices = await start(
        mock_gateway,
        area_config(channel={"1": {}}, preset={"1": {dyn_const.CONF_LEVEL: 0.2}}),
        2,
    )
    if ours:
        await devices["preset_1"].async_turn_on()
    else:
        await mock_gateway.receive(DynetPacket.select_area_preset_packet(12, 1, 0))
    await mock_gateway.check_single_update(devices["preset_1"])
    assert devices["preset_1"].is_on
    assert devices["channel_1"].brightness == 0
    ignore_callbacks(mock_gateway)
    mock_gateway.reset()


@pytest.mark.asyncio
async def test_repeated_preset_notifies_again(mock_gateway):
    """Test that a preset that is already on still notifies, as for a keypad press."""
    devices = await start(mock_gateway, area_config(preset={"1": {}}))
    packet = DynetPacket.select_area_preset_packet(12, 1, 0)
    for _ in range(2):
        await mock_gateway.receive(packet)
        await mock_gateway.check_single_update(devices["preset_1"])
        await mock_gateway.check_notifications(
            [packet_notification(packet.raw_msg), preset_notification(12, 1)]
        )
        assert devices["preset_1"].is_on


@pytest.mark.asyncio
async def test_unconfigured_preset_turns_others_off(mock_gateway):
    """Test that a preset we have no device for still replaces the current one."""
    devices = await start(mock_gateway, area_config(template=dyn_const.CONF_ROOM))
    room = devices["room_switch"]
    await mock_gateway.receive(DynetPacket.select_area_preset_packet(12, 1, 0))
    assert room.is_on
    ignore_callbacks(mock_gateway)
    packet = DynetPacket.select_area_preset_packet(12, 7, 0)
    await mock_gateway.receive(packet)
    assert not room.is_on
    # No device appears for it, but the notification is still sent
    mock_gateway.new_dev_func.assert_called_once()
    await mock_gateway.check_updates([room], True)
    await mock_gateway.check_notifications(
        [packet_notification(packet.raw_msg), preset_notification(12, 7)]
    )


@pytest.mark.asyncio
async def test_report_during_fade(mock_gateway):
    """Test that a report during a fade shows the actual level, not the target."""
    devices = await start(mock_gateway, area_config(channel={"1": {}}))
    light = devices["channel_1"]
    packet = DynetPacket.report_channel_level_packet(12, 1, 1.0, 0.2)
    await mock_gateway.receive(packet)
    assert light.brightness == 51
    assert light.direction == "open"
    ignore_callbacks(mock_gateway)


# State that the application restores after a restart


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("settings", "device_id", "level"),
    [
        ({"channel": {"1": {}}}, "channel_1", 135),
        ({"channel": {"1": {"type": "switch"}}}, "channel_1", 1),
        ({"preset": {"1": {}}}, "preset_1", 1),
        ({"template": dyn_const.CONF_ROOM}, "room_switch", 1),
        ({"template": dyn_const.CONF_ROOM}, "room_switch", 0),
        ({"template": dyn_const.CONF_TIME_COVER}, "time_cover", 50),
    ],
)
async def test_restored_state_is_silent(mock_gateway, settings, device_id, level):
    """Test that restoring a state sends nothing, tells nobody and moves nothing."""
    config = area_config(**settings)
    config[dyn_const.CONF_ACTIVE] = dyn_const.ACTIVE_ON
    config[dyn_const.CONF_POLL_TIMER] = 0.01
    device = (await start(mock_gateway, config))[device_id]
    await sent(mock_gateway)  # the queries at startup
    device.init_level(level)
    assert await sent(mock_gateway) == []
    await mock_gateway.check_updates([])
    await mock_gateway.check_notifications([])
    if device_id == "time_cover":
        assert device.current_cover_position == level
        assert not device.is_opening
        assert not device.is_closing
    else:
        assert device.is_on == (level > 0)


@pytest.mark.asyncio
async def test_state_restored_before_connecting(mock_gateway):
    """Test that a state restored before the connection is up is not sent later."""
    [light] = mock_gateway.configure_dyn_dev(area_config(channel={"1": {}}))
    light.init_level(135)
    assert await mock_gateway.async_setup_dyn_dev()
    await mock_gateway.check_single_update(None)
    assert await sent(mock_gateway) == []
    assert light.brightness == 135
