"""Tests for following the connection and presets of the whole network."""

import asyncio
from unittest.mock import Mock, call

import pytest

import dynalite_devices_lib.const as dyn_const
from dynalite_devices_lib.dynet import DynetPacket
from dynalite_devices_lib.event import DynetEvent
from dynalite_devices_lib.network import NotConnectedError, PresetRecalled

from .test_reconcile import PRESETS, App


async def wait_for_calls(callback, number):
    """Wait until a callback was called a number of times."""
    async with asyncio.timeout(5):
        while callback.call_count < number:
            await asyncio.sleep(0.01)
    assert callback.call_count == number


@pytest.mark.asyncio
async def test_connection(mock_gateway, monkeypatch):
    """Test connecting, losing the connection, reconnecting and closing."""
    monkeypatch.setattr("dynalite_devices_lib.dynalite.CONNECTION_RETRY_DELAY", 0.05)
    mock_gateway.configure_dyn_dev(
        {
            dyn_const.CONF_ACTIVE: False,
            dyn_const.CONF_AREA: {"1": {"nodefault": True, **PRESETS}},
        },
        2,
    )
    network = mock_gateway.dyn_dev.network
    seen = []
    on_connection = Mock(side_effect=lambda _: seen.append(network.connected))
    network.subscribe_connection(on_connection)
    assert not network.connected

    assert await mock_gateway.async_setup_dyn_dev()
    assert network.connected
    await wait_for_calls(on_connection, 1)

    await mock_gateway.check_single_update(None)
    mock_gateway.writer.close()
    await wait_for_calls(on_connection, 3)

    await mock_gateway.dyn_dev.async_reset()
    assert not network.connected
    with pytest.raises(NotConnectedError):
        await network.areas[1].recall_preset(1)
    assert on_connection.mock_calls == [
        call(True),
        call(False),
        call(True),
        call(False),
    ]
    assert seen == [True, False, True, False]
    mock_gateway.update_dev_func.reset_mock()


def test_connection_only_news():
    """Test that the same state is told once, and not after unsubscribing."""
    app = App()
    on_connection = Mock()
    unsubscribe = app.dyn.network.subscribe_connection(on_connection)
    for _ in range(2):
        app.dyn.handle_event(DynetEvent(dyn_const.EVENT_CONNECTED))
    on_connection.assert_called_once_with(True)
    unsubscribe()
    app.dyn.handle_event(DynetEvent(dyn_const.EVENT_DISCONNECTED))
    on_connection.assert_called_once()


def test_connected_while_closing():
    """Test that a connection that is made while closing is not announced."""
    app = App()
    on_connection = Mock()
    app.dyn.network.subscribe_connection(on_connection)
    app.dyn._resetting = True
    app.dyn.handle_event(DynetEvent(dyn_const.EVENT_CONNECTED))
    on_connection.assert_not_called()


def test_presets():
    """Test that every preset is passed on, as in the notifications."""
    app = App()
    app.configure({"1": PRESETS})
    network = app.dyn.network
    current = []
    on_preset = Mock(
        side_effect=lambda _: current.append(network.areas[1].current_preset)
    )
    unsubscribe = network.subscribe_presets(on_preset)
    app.preset(1, 4)
    app.preset(1, 4)  # Again
    app.preset(1, 7)  # Not configured
    app.preset(9, 1)  # Nor is the area
    assert on_preset.mock_calls == [
        call(PresetRecalled(area=1, preset=4)),
        call(PresetRecalled(area=1, preset=4)),
        call(PresetRecalled(area=1, preset=7)),
        call(PresetRecalled(area=9, preset=1)),
    ]
    # The area has its new state by then
    assert current[0] is network.areas[1].presets[4]
    unsubscribe()
    app.preset(1, 1)
    assert on_preset.call_count == 4


@pytest.mark.asyncio
async def test_presets_on_the_bus(mock_gateway):
    """Test a preset from a keypad, and one that we recall."""
    mock_gateway.configure_dyn_dev(
        {
            dyn_const.CONF_ACTIVE: False,
            dyn_const.CONF_AREA: {"1": {"nodefault": True, **PRESETS}},
        },
        2,
    )
    network = mock_gateway.dyn_dev.network
    on_preset = Mock()
    network.subscribe_presets(on_preset)
    assert await mock_gateway.async_setup_dyn_dev()
    await mock_gateway.check_single_update(None)
    await mock_gateway.receive(DynetPacket.select_area_preset_packet(1, 4, 0))
    await wait_for_calls(on_preset, 1)
    await network.areas[1].recall_preset(1)
    await wait_for_calls(on_preset, 2)
    assert on_preset.mock_calls == [
        call(PresetRecalled(area=1, preset=4)),
        call(PresetRecalled(area=1, preset=1)),
    ]
    mock_gateway.update_dev_func.reset_mock()
    mock_gateway.notification_func.reset_mock()
