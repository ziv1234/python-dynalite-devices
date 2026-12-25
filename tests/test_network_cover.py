"""Tests for the timed covers of the network."""

import asyncio
from unittest.mock import Mock, patch

import pytest

import dynalite_devices_lib.const as dyn_const
from dynalite_devices_lib.dynet import DynetPacket
from dynalite_devices_lib.network import NotConnectedError
from dynalite_devices_lib.timed_cover import Motion

OPEN = "1c0c00000000ffd9"
CLOSE = "1c0c00010000ffd8"
STOP = "1c0c00020000ffd7"


def blind(**settings):
    """Return a configuration with area 12 as a time cover that takes 0.5 s."""
    return {
        dyn_const.CONF_ACTIVE: False,
        dyn_const.CONF_POLL_TIMER: 0.02,
        dyn_const.CONF_AREA: {
            "12": {
                dyn_const.CONF_NAME: "Blind",
                dyn_const.CONF_TEMPLATE: dyn_const.CONF_TIME_COVER,
                dyn_const.CONF_DURATION: 0.5,
                dyn_const.CONF_OPEN_PRESET: 1,
                dyn_const.CONF_CLOSE_PRESET: 2,
                dyn_const.CONF_STOP_PRESET: 3,
                **settings,
            }
        },
    }


async def start(gateway, config=None):
    """Configure and connect, and return the cover and its device."""
    [device] = gateway.configure_dyn_dev(config or blind())
    assert await gateway.async_setup_dyn_dev()
    await gateway.check_single_update(None)
    return gateway.dyn_dev.network.areas[12].cover, device


async def finish(gateway, *packets):
    """Check what was sent, and forget the updates that the device tests cover."""
    await asyncio.sleep(0.03)
    data = bytes(gateway.in_buffer)
    assert [data[i : i + 8].hex() for i in range(0, len(data), 8)] == list(packets)
    gateway.reset()
    gateway.update_dev_func.reset_mock()
    gateway.notification_func.reset_mock()


@pytest.mark.asyncio
async def test_cover_of_area(mock_gateway):
    """Test which areas have a cover, and what is known at first."""
    config = blind()
    config[dyn_const.CONF_AREA]["13"] = {dyn_const.CONF_TEMPLATE: dyn_const.CONF_ROOM}
    [_, device] = mock_gateway.configure_dyn_dev(config, 2)
    areas = mock_gateway.dyn_dev.network.areas
    cover = areas[12].cover
    assert cover is device.cover
    assert cover.area is areas[12]
    assert repr(cover) == "TimedCover(12)"
    assert (cover.position, cover.tilt, cover.has_tilt) == (None, None, False)
    assert cover.motion is Motion.STOPPED
    assert areas[13].cover is None
    # No longer a cover, or forgotten
    room = {dyn_const.CONF_TEMPLATE: dyn_const.CONF_ROOM}
    mock_gateway.configure_dyn_dev({dyn_const.CONF_AREA: {"12": room}})
    assert areas[12].cover is None
    mock_gateway.configure_dyn_dev(blind(), 0)
    assert areas[12].cover is cover
    assert mock_gateway.dyn_dev.forget_device(device.unique_id)
    assert areas[12].cover is None
    mock_gateway.update_dev_func.reset_mock()


@pytest.mark.asyncio
async def test_open_stop_close(mock_gateway):
    """Test moving a cover, with the changes that are announced."""
    cover, device = await start(mock_gateway)
    cover.restore(0.0)
    seen = []
    cover.subscribe(lambda: seen.append((cover.position, cover.motion)))
    await cover.open()
    assert cover.motion is Motion.OPENING
    await asyncio.sleep(0.15)
    await cover.stop()
    assert cover.motion is Motion.STOPPED
    stopped_at = cover.position
    assert 0.1 < stopped_at < 0.9
    assert device.current_cover_position == int(stopped_at * 100)
    await finish(mock_gateway, OPEN, STOP)
    assert cover.position == stopped_at
    positions = [position for position, _ in seen]
    assert positions == sorted(positions)
    # Every announcement had something new
    assert len(seen) == len(set(seen))
    await cover.close()
    assert cover.motion is Motion.CLOSING
    await asyncio.sleep(0.7)
    assert (cover.position, cover.motion) == (0, Motion.STOPPED)
    await finish(mock_gateway, CLOSE)


@pytest.mark.asyncio
async def test_moved_by_keypad(mock_gateway):
    """Test that a cover follows its presets on the bus."""
    cover, _ = await start(mock_gateway)
    cover.restore(0.5)
    await mock_gateway.receive(DynetPacket.select_area_preset_packet(12, 1, 0))
    assert cover.motion is Motion.OPENING
    await mock_gateway.receive(DynetPacket.select_area_preset_packet(12, 3, 0))
    assert cover.motion is Motion.STOPPED
    assert 0.5 <= cover.position < 1
    await finish(mock_gateway)


@pytest.mark.asyncio
async def test_set_position(mock_gateway):
    """Test moving to a position. The stop is sent twice for safety."""
    cover, _ = await start(mock_gateway)
    cover.restore(0.0)
    await cover.set_position(0.4)
    assert cover.motion is Motion.STOPPED
    assert 0.4 <= cover.position < 0.7
    await finish(mock_gateway, OPEN, STOP, STOP)
    await cover.set_position(cover.position)
    await finish(mock_gateway, STOP)


@pytest.mark.asyncio
async def test_tilt(mock_gateway):
    """Test that a tilt moves the cover by a part of its duration."""
    cover, _ = await start(mock_gateway, blind(**{dyn_const.CONF_TILT_TIME: 0.2}))
    assert cover.has_tilt
    assert cover.tilt is None
    cover.restore(0.5, 1.0)
    assert (cover.position, cover.tilt) == (0.5, 1)
    cover.restore(0.5)
    assert cover.tilt == 1
    await cover.set_tilt(0.0)
    assert cover.tilt < 0.3
    assert cover.position < 0.2
    await finish(mock_gateway, CLOSE, STOP, STOP)


@pytest.mark.asyncio
async def test_restore_is_silent(mock_gateway):
    """Test that restoring sends nothing and tells nobody."""
    cover, device = await start(mock_gateway)
    on_change = Mock()
    cover.subscribe(on_change)
    cover.restore(0.5)
    assert device.current_cover_position == 50
    on_change.assert_not_called()
    await mock_gateway.check_updates([])
    await mock_gateway.check_writes([])


@pytest.mark.asyncio
async def test_channel_above_full(mock_gateway):
    """Test that a first channel level that is brighter than full is open."""
    config = blind(**{dyn_const.CONF_CHANNEL_COVER: 1})
    cover, device = await start(mock_gateway, config)
    message = [0x1C, 12, 0, 0x80, 0xFF, 0, 0xFF]
    message.append(DynetPacket.calc_sum(message))
    await mock_gateway.receive_message(bytes(message))
    assert cover.position == 1
    assert device.current_cover_position == 100
    await finish(mock_gateway)


@pytest.mark.asyncio
async def test_invalid(mock_gateway):
    """Test that values out of range are refused, not sent."""
    cover, _ = await start(mock_gateway)
    for value in (-0.1, 1.1):
        with pytest.raises(ValueError):
            await cover.set_position(value)
        with pytest.raises(ValueError):
            cover.restore(value)
        with pytest.raises(ValueError):
            cover.restore(0.5, value)
    with pytest.raises(ValueError):
        await cover.set_tilt(0.5)  # it has none
    assert cover.position is None
    await finish(mock_gateway)


@pytest.mark.asyncio
async def test_while_disconnected(mock_gateway):
    """Test that commands fail at once, but a move under way is still stopped."""
    config = blind(**{dyn_const.CONF_TILT_TIME: 0.2})
    cover, _ = await start(mock_gateway, config)
    cover.restore(0.0)
    with patch("dynalite_devices_lib.dynalite.CONNECTION_RETRY_DELAY", 0.05):
        moving = asyncio.create_task(cover.set_position(0.4))
        await finish(mock_gateway, OPEN)
        await mock_gateway.shutdown()
        await asyncio.sleep(0.03)
        for command in (
            cover.open(),
            cover.close(),
            cover.stop(),
            cover.set_position(1),
            cover.set_tilt(1),
        ):
            with pytest.raises(NotConnectedError):
                await command
        await moving
        assert cover.motion is Motion.STOPPED
        await mock_gateway.async_setup_server()
        await asyncio.sleep(0.15)
    await finish(mock_gateway, STOP, STOP)
