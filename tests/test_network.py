"""Tests for the areas and presets of the network."""

import asyncio
from unittest.mock import Mock, patch

import pytest

import dynalite_devices_lib.const as dyn_const
from dynalite_devices_lib.dynet import DynetPacket
from dynalite_devices_lib.network import NotConnectedError

from .common import packet_notification, preset_notification

PRESETS = {
    "1": {dyn_const.CONF_NAME: "On", dyn_const.CONF_FADE: 0.5},
    "4": {dyn_const.CONF_NAME: "Off"},
}


def kids_room(**settings):
    """Return a configuration with one area, 12, that sends no queries."""
    return {
        dyn_const.CONF_ACTIVE: False,
        dyn_const.CONF_AREA: {
            "12": {
                dyn_const.CONF_NAME: "Kids room",
                dyn_const.CONF_NO_DEFAULT: True,
                **settings,
            }
        },
    }


async def start(gateway, config, num_devices):
    """Configure and connect, and return area 12 and the devices."""
    devices = gateway.configure_dyn_dev(config, num_devices)
    assert await gateway.async_setup_dyn_dev()
    await gateway.check_single_update(None)
    return gateway.dyn_dev.network.areas[12], devices


async def receive_preset(gateway, preset, area=12):
    """Receive a preset from the bus."""
    packet = DynetPacket.select_area_preset_packet(area, preset, 0)
    await gateway.receive(packet)
    await gateway.check_notifications(
        [packet_notification(packet.raw_msg), preset_notification(area, preset)]
    )
    gateway.update_dev_func.reset_mock()


@pytest.mark.asyncio
async def test_areas_and_presets(mock_gateway):
    """Test the areas and presets of a configuration."""
    network = mock_gateway.dyn_dev.network
    assert network.areas == {}
    [device, _] = mock_gateway.configure_dyn_dev(kids_room(preset=PRESETS), 2)
    assert list(network.areas) == [12]
    area = network.areas[12]
    assert area is device.parent
    assert {num: preset.name for num, preset in area.presets.items()} == {
        1: "On",
        4: "Off",
    }
    preset = area.presets[1]
    assert (preset.number, preset.area, repr(preset)) == (1, area, "Preset(12, 1)")
    assert area.presets[1] is preset
    assert area.current_preset is None


@pytest.mark.asyncio
async def test_presets_of_template(mock_gateway):
    """Test that the presets of a room switch are there, without devices."""
    mock_gateway.configure_dyn_dev(kids_room(template=dyn_const.CONF_ROOM))
    assert list(mock_gateway.dyn_dev.network.areas[12].presets) == [1, 4]


@pytest.mark.asyncio
async def test_renamed_preset(mock_gateway):
    """Test that a preset stays the same object, with its new name."""
    config = kids_room(preset=PRESETS)
    [on_device, off_device] = mock_gateway.configure_dyn_dev(config, 2)
    preset = mock_gateway.dyn_dev.network.areas[12].presets[1]
    mock_gateway.configure_dyn_dev(
        kids_room(preset={"1": {dyn_const.CONF_NAME: "Bright"}}), 0
    )
    assert preset.name == "Bright"
    # The renamed preset, and the one that is gone
    await mock_gateway.check_updates([on_device, off_device])
    assert mock_gateway.dyn_dev.network.areas[12].presets == {1: preset}


@pytest.mark.asyncio
async def test_discovered(mock_gateway):
    """Test that an area and preset seen on the bus are added."""
    config = {dyn_const.CONF_ACTIVE: False, dyn_const.CONF_AUTO_DISCOVER: True}
    mock_gateway.configure_dyn_dev(config, 0)
    assert await mock_gateway.async_setup_dyn_dev()
    await mock_gateway.check_single_update(None)
    await receive_preset(mock_gateway, 7, area=30)
    area = mock_gateway.dyn_dev.network.areas[30]
    assert area.current_preset is area.presets[7]
    assert area.current_preset.name == "Preset 7"


@pytest.mark.asyncio
async def test_current_preset(mock_gateway):
    """Test that the current preset follows the bus, and changes are announced."""
    area, _ = await start(mock_gateway, kids_room(preset=PRESETS), 2)
    seen = []
    unsubscribe = area.subscribe(lambda: seen.append(area.current_preset.number))
    other = Mock()
    unsubscribe_other = area.subscribe(other)
    for preset in (1, 1, 4, 7):
        await receive_preset(mock_gateway, preset)
        assert area.current_preset.number == preset
    # The second 1 changed nothing
    assert seen == [1, 4, 7]
    unsubscribe()
    unsubscribe()  # does nothing
    await receive_preset(mock_gateway, 1)
    assert seen == [1, 4, 7]
    assert other.call_count == 4
    unsubscribe_other()


@pytest.mark.asyncio
async def test_unsubscribe_in_callback(mock_gateway):
    """Test that a callback can unsubscribe itself, and the others still run."""
    area, _ = await start(mock_gateway, kids_room(preset=PRESETS), 2)
    first = Mock(side_effect=lambda: unsubscribe())
    second = Mock()
    unsubscribe = area.subscribe(first)
    area.subscribe(second)
    await receive_preset(mock_gateway, 1)
    await receive_preset(mock_gateway, 4)
    assert first.call_count == 1
    assert second.call_count == 2


@pytest.mark.asyncio
async def test_switch_state_is_not_the_area_state(mock_gateway):
    """Test that a preset switch's own off and restored states stay with it."""
    area, [on_switch, off_switch] = await start(
        mock_gateway, kids_room(preset=PRESETS), 2
    )
    on_switch.init_level(1)
    assert on_switch.is_on
    assert area.current_preset is None
    await receive_preset(mock_gateway, 4)
    assert off_switch.is_on
    await off_switch.async_turn_off()
    assert not off_switch.is_on
    assert area.current_preset is area.presets[4]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("preset", "fade", "packet"),
    [
        (1, None, "1c0c19000000ffc0"),  # the configured fade, 0.5
        (4, None, "1c0c00030000ffd6"),
        (1, 0, "1c0c00000000ffd9"),
        (1, 2.3, "1c0c72000000ff67"),
        (5, None, "1c0c000a0000ffcf"),  # not configured
    ],
)
async def test_recall_preset(mock_gateway, preset, fade, packet):
    """Test recalling a preset: same bytes, events and switches as before."""
    area, switches = await start(mock_gateway, kids_room(preset=PRESETS), 2)
    on_change = Mock()
    area.subscribe(on_change)
    await area.recall_preset(preset, fade)
    assert area.current_preset.number == preset
    on_change.assert_called_once_with()
    assert [switch.is_on for switch in switches] == [preset == 1, preset == 4]
    await mock_gateway.check_notifications([preset_notification(12, preset)])
    assert mock_gateway.in_buffer.hex() == packet
    mock_gateway.reset()
    mock_gateway.update_dev_func.reset_mock()


@pytest.mark.asyncio
@pytest.mark.parametrize(("preset", "fade"), [(0, 0), (2049, 0), (1, 1311), (1, -1)])
async def test_recall_invalid(mock_gateway, preset, fade):
    """Test that values that do not fit are refused, and do not block the next."""
    area, _ = await start(mock_gateway, kids_room(preset=PRESETS), 2)
    with pytest.raises(ValueError):
        await area.recall_preset(preset, fade)
    await mock_gateway.check_writes([])
    assert area.current_preset is None
    await area.recall_preset(4)
    await mock_gateway.check_single_write(
        DynetPacket.select_area_preset_packet(12, 4, 0)
    )
    await mock_gateway.check_notifications([preset_notification(12, 4)])
    mock_gateway.update_dev_func.reset_mock()


@pytest.mark.asyncio
async def test_recall_while_disconnected(mock_gateway):
    """Test that a recall fails at once without a connection, and is not queued."""
    mock_gateway.configure_dyn_dev(kids_room(preset=PRESETS), 2)
    area = mock_gateway.dyn_dev.network.areas[12]
    with pytest.raises(NotConnectedError):
        await area.recall_preset(1)
    assert await mock_gateway.async_setup_dyn_dev()
    await mock_gateway.check_single_update(None)
    with patch("dynalite_devices_lib.dynalite.CONNECTION_RETRY_DELAY", 0.1):
        await mock_gateway.shutdown()
        await mock_gateway.check_single_update(None)
        with pytest.raises(NotConnectedError):
            await area.recall_preset(1)
        await mock_gateway.async_setup_server()
        await mock_gateway.check_updates([])
        assert area.current_preset is None
        await asyncio.sleep(0.2)
    await mock_gateway.check_single_update(None)
    await mock_gateway.check_writes([])
    await area.recall_preset(1)
    await mock_gateway.check_notifications([preset_notification(12, 1)])
    mock_gateway.reset()
    mock_gateway.update_dev_func.reset_mock()


@pytest.mark.asyncio
async def test_recall_after_reset(mock_gateway):
    """Test that a recall fails after the connection was closed for good."""
    area, _ = await start(mock_gateway, kids_room(preset=PRESETS), 2)
    await mock_gateway.dyn_dev.async_reset()
    with pytest.raises(NotConnectedError):
        await area.recall_preset(1)
    mock_gateway.update_dev_func.reset_mock()
