"""Tests for the panels of the network."""

from unittest.mock import Mock, patch

import pytest

import dynalite_devices_lib.const as dyn_const
from dynalite_devices_lib.dynet import DynetPacket


def panel_config(panels):
    """Return a configuration with only panel temperatures."""
    return {
        dyn_const.CONF_ACTIVE: False,
        dyn_const.CONF_TEMPERATURE: {dyn_const.CONF_PANEL: panels},
    }


async def receive_temperature(gateway, box, whole, hundredths=0):
    """Receive a temperature from a panel."""
    msg = [0x5C, 0xFD, box, 0xB8, 0x12, whole, hundredths]
    msg.append(DynetPacket.calc_sum(msg))
    await gateway.receive_message(bytes(msg))
    gateway.update_dev_func.reset_mock()
    gateway.notification_func.reset_mock()


@pytest.fixture(autouse=True)
def no_polling():
    """Make polling so slow that only the first request is sent in a test."""
    with (
        patch("dynalite_devices_lib.temperature.TEMPERATURE_MIN_REQUEST_GAP", 1000),
        patch("dynalite_devices_lib.temperature.TEMPERATURE_POLL_PERIOD", 1000),
    ):
        yield


@pytest.mark.asyncio
async def test_panels(mock_gateway):
    """Test the panels of a configuration."""
    network = mock_gateway.dyn_dev.network
    assert network.panels == {}
    config = panel_config({"26": {dyn_const.CONF_NAME: "Hall"}, "5": {}})
    [hall_device, _] = mock_gateway.configure_dyn_dev(config, 2)
    assert list(network.panels) == [(0xFD, 5), (0xFD, 26)]
    hall = network.panels[0xFD, 26]
    assert hall is hall_device.parent
    assert (hall.name, hall.temperature, hall.responding) == ("Hall", None, True)
    mock_gateway.configure_dyn_dev(panel_config({"5": {}}), 0)
    assert list(network.panels) == [(0xFD, 5)]
    mock_gateway.update_dev_func.reset_mock()


@pytest.mark.asyncio
async def test_temperature(mock_gateway):
    """Test that the temperature follows the replies, and changes are announced."""
    [device] = mock_gateway.configure_dyn_dev(panel_config([26]))
    assert await mock_gateway.async_setup_dyn_dev()
    await mock_gateway.check_single_update(None)
    mock_gateway.reset()
    panel = mock_gateway.dyn_dev.network.panels[0xFD, 26]
    # A temperature restored in the sensor stays there
    device.init_level(21.5)
    assert panel.temperature is None
    seen = []
    unsubscribe = panel.subscribe(lambda: seen.append(panel.temperature))
    await receive_temperature(mock_gateway, 26, 21, 50)
    await receive_temperature(mock_gateway, 26, 21, 50)
    await receive_temperature(mock_gateway, 26, 0x81, 25)
    await receive_temperature(mock_gateway, 26, 20, 100)  # invalid
    await receive_temperature(mock_gateway, 27, 30)  # another panel
    assert seen == [21.5, -1.25]
    assert device.temperature == panel.temperature == -1.25
    unsubscribe()


@pytest.mark.asyncio
async def test_not_responding(mock_gateway):
    """Test a panel that stops answering, and then answers again."""
    [device] = mock_gateway.configure_dyn_dev(panel_config([26]))
    assert await mock_gateway.async_setup_dyn_dev()
    await mock_gateway.check_single_update(None)
    panel = mock_gateway.dyn_dev.network.panels[0xFD, 26]
    await receive_temperature(mock_gateway, 26, 21)
    on_change = Mock()
    panel.subscribe(on_change)
    for misses in range(1, 5):
        device.request_temperature()
        device.check_reply()
        assert panel.responding == device.available == (misses < 3)
    on_change.assert_called_once_with()
    assert panel.temperature == 21
    await receive_temperature(mock_gateway, 26, 21)
    assert panel.responding
    assert device.available
    assert on_change.call_count == 2
    mock_gateway.reset()


@pytest.mark.asyncio
async def test_panel_forgotten_while_not_responding(mock_gateway):
    """Test that a panel stays the same when its sensor is forgotten."""
    [device] = mock_gateway.configure_dyn_dev(panel_config([26]))
    panel = mock_gateway.dyn_dev.network.panels[0xFD, 26]
    panel.stopped_responding()
    panel.stopped_responding()  # changes nothing
    assert not panel.responding
    assert mock_gateway.dyn_dev.forget_device(device.unique_id)
    mock_gateway.configure_dyn_dev(panel_config([26]))
    assert mock_gateway.dyn_dev.network.panels[0xFD, 26] is panel
    # Until it answers, we know nothing new about it
    assert not panel.responding
    assert await mock_gateway.async_setup_dyn_dev()
    await mock_gateway.check_single_update(None)
    await receive_temperature(mock_gateway, 26, 21)
    assert panel.responding
    mock_gateway.reset()
