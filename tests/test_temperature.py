"""Tests for the panel temperature sensors."""

import asyncio
from unittest.mock import Mock, patch

import pytest

from dynalite_devices_lib.config import DynaliteConfig
import dynalite_devices_lib.const as dyn_const
from dynalite_devices_lib.dynet import DynetPacket
from dynalite_devices_lib.event import DynetEvent
from dynalite_devices_lib.temperature import (
    DynalitePanelTemperatureDevice,
    DynalitePanelTemperaturePoller,
    decode_temperature,
)

from .common import packet_notification

GAP = 0.05
PERIOD = 0.5


def temperature_config(panels, **kwargs):
    """Create a bridge config with temperature panels."""
    return {
        dyn_const.CONF_ACTIVE: False,
        dyn_const.CONF_TEMPERATURE: {dyn_const.CONF_PANEL: panels, **kwargs},
    }


def reply_msg(box, whole, hundredths, device_code=0xFD, state_type=0x12):
    """Create the raw bytes of a physical state reply with a valid checksum."""
    msg = [0x5C, device_code, box, 0xB8, state_type, whole, hundredths]
    msg.append(DynetPacket.calc_sum(msg))
    return msg


def request_packet(box, device_code=0xFD, state_type=0x12):
    """Create a temperature request packet."""
    return DynetPacket.request_physical_state_packet(device_code, box, state_type)


@pytest.fixture
def fast_polling():
    """Shorten the polling constants so tests run quickly."""
    with (
        patch("dynalite_devices_lib.temperature.TEMPERATURE_MIN_REQUEST_GAP", GAP),
        patch("dynalite_devices_lib.temperature.TEMPERATURE_POLL_PERIOD", PERIOD),
    ):
        yield


@pytest.fixture
def no_polling():
    """Make polling so slow that only the first request is sent in a test."""
    with (
        patch("dynalite_devices_lib.temperature.TEMPERATURE_MIN_REQUEST_GAP", 1000),
        patch("dynalite_devices_lib.temperature.TEMPERATURE_POLL_PERIOD", 1000),
    ):
        yield


def record_requests(mock_gateway):
    """Record the time and box of each temperature request."""
    loop = asyncio.get_running_loop()
    requests = []
    dynalite = mock_gateway.dyn_dev._dynalite
    orig = dynalite.request_physical_state

    def recorder(device_code, box, state_type):
        requests.append((loop.time(), box))
        orig(device_code, box, state_type)

    dynalite.request_physical_state = recorder
    return requests


async def sleep_until(when):
    """Sleep until a loop time."""
    await asyncio.sleep(max(0, when - asyncio.get_running_loop().time()))


def test_config_defaults():
    """Test the defaults of the temperature config."""
    assert DynaliteConfig({}).temperature_panels == {}
    config = DynaliteConfig(temperature_config({"26": {}, 27: None}))
    assert config.temperature_panels == {
        26: {
            dyn_const.CONF_NAME: "Panel 26",
            dyn_const.CONF_DEVICE_CODE: 0xFD,
            dyn_const.CONF_STATE_TYPE: 0x12,
        },
        27: {
            dyn_const.CONF_NAME: "Panel 27",
            dyn_const.CONF_DEVICE_CODE: 0xFD,
            dyn_const.CONF_STATE_TYPE: 0x12,
        },
    }


def test_config_list_and_overrides():
    """Test a list of panels and overriding the device code and state type."""
    config = DynaliteConfig(
        temperature_config(
            [5, "6"],
            **{dyn_const.CONF_DEVICE_CODE: "0x80", dyn_const.CONF_STATE_TYPE: 17},
        )
    )
    assert config.temperature_panels == {
        box: {
            dyn_const.CONF_NAME: f"Panel {box}",
            dyn_const.CONF_DEVICE_CODE: 0x80,
            dyn_const.CONF_STATE_TYPE: 17,
        }
        for box in [5, 6]
    }
    config = DynaliteConfig(
        temperature_config(
            {
                "7": {
                    dyn_const.CONF_NAME: "Kitchen",
                    dyn_const.CONF_DEVICE_CODE: "0X81",
                    dyn_const.CONF_STATE_TYPE: "19",
                }
            },
            **{dyn_const.CONF_DEVICE_CODE: 0x80},
        )
    )
    assert config.temperature_panels == {
        7: {
            dyn_const.CONF_NAME: "Kitchen",
            dyn_const.CONF_DEVICE_CODE: 0x81,
            dyn_const.CONF_STATE_TYPE: 19,
        }
    }


@pytest.mark.parametrize(
    "temp_config",
    [
        {dyn_const.CONF_PANEL: [256]},
        {dyn_const.CONF_PANEL: [-1]},
        {dyn_const.CONF_PANEL: ["box"]},
        {dyn_const.CONF_PANEL: [1], dyn_const.CONF_DEVICE_CODE: 0x100},
        {dyn_const.CONF_PANEL: {"1": {dyn_const.CONF_STATE_TYPE: "0xfff"}}},
    ],
)
def test_config_invalid(temp_config):
    """Test that boxes, device codes and state types must be bytes."""
    with pytest.raises(ValueError):
        DynaliteConfig({dyn_const.CONF_TEMPERATURE: temp_config})


def test_request_packet():
    """Test the bytes of a temperature request."""
    assert request_packet(26).raw_msg == [0x5C, 0xFD, 0x1A, 0xB7, 0x12, 0, 0, 0xC4]
    assert request_packet(1, 0x80, 0x13).raw_msg == [
        0x5C,
        0x80,
        0x01,
        0xB7,
        0x13,
        0,
        0,
        0x59,
    ]
    assert request_packet(26).is_device_packet
    assert not DynetPacket.request_channel_level_packet(1, 1).is_device_packet


@pytest.mark.parametrize(
    "whole, hundredths, expected",
    [
        (0x15, 0x2B, 21.43),
        (0x00, 0x00, 0.0),
        (0x7F, 99, 127.99),
        (0x85, 50, -5.5),
        (0x80, 1, -0.01),
        (0x15, 100, None),
        (0x15, 0xFF, None),
    ],
)
def test_decode_temperature(whole, hundredths, expected):
    """Test decoding the value bytes of a temperature reply."""
    assert decode_temperature(whole, hundredths) == expected


@pytest.mark.asyncio
async def test_device_creation(mock_gateway, no_polling):
    """Test the temperature devices that are created."""
    [panel_1, panel_26] = mock_gateway.configure_dyn_dev(
        temperature_config(
            {"1": {}, "26": {dyn_const.CONF_NAME: "Living"}},
            **{dyn_const.CONF_DEVICE_CODE: 0xFD},
        ),
        2,
    )
    assert isinstance(panel_26, DynalitePanelTemperatureDevice)
    assert panel_26.category == "sensor"
    assert panel_26.device_class == "temperature"
    assert panel_26.unique_id == "dynalite_device_fd_26_temperature"
    assert panel_26.name == "Living"
    assert panel_26.area_name == "Living"
    assert panel_26.get_master_area == ""
    assert panel_26.device_code == 0xFD
    assert panel_26.box == 26
    assert panel_26.state_type == 0x12
    assert not panel_26.hidden
    assert panel_26.temperature is None
    assert panel_1.name == "Panel 1"
    assert panel_1.unique_id == "dynalite_device_fd_1_temperature"
    assert not panel_26.available  # not connected yet
    panel_26.init_level(20.5)
    assert panel_26.temperature == 20.5
    assert await mock_gateway.async_setup_dyn_dev()
    await mock_gateway.check_single_update(None)
    assert panel_1.available and panel_26.available
    # first panel is asked as soon as connected, the second one much later
    await mock_gateway.check_single_write(request_packet(1))


@pytest.mark.asyncio
async def test_reply_decoding(mock_gateway, no_polling):
    """Test which replies update the temperature."""
    [device] = mock_gateway.configure_dyn_dev(temperature_config([26]))
    assert await mock_gateway.async_setup_dyn_dev()
    await mock_gateway.check_single_update(None)
    await mock_gateway.check_single_write(request_packet(26))

    async def receive(msg, update):
        await mock_gateway.receive_message(bytearray(msg))
        await mock_gateway.check_notifications([packet_notification(msg)])
        await mock_gateway.check_updates([device] if update else [])

    # the reply from the protocol description
    msg = [0x5C, 0xFD, 0x1A, 0xB8, 0x12, 0x15, 0x2B, 0x83]
    assert msg == reply_msg(26, 0x15, 0x2B)
    await receive(msg, True)
    assert device.temperature == 21.43
    # same value - no update
    await receive(msg, False)
    # negative
    await receive(reply_msg(26, 0x82, 5), True)
    assert device.temperature == -2.05
    # invalid hundredths
    await receive(reply_msg(26, 0x15, 100), False)
    # wrong box, state type, device code
    await receive(reply_msg(27, 0x15, 0x2B), False)
    await receive(reply_msg(26, 0x15, 0x2B, state_type=0x13), False)
    await receive(reply_msg(26, 0x15, 0x2B, device_code=0x80), False)
    # a request (not a reply) for the panel
    await receive(request_packet(26).raw_msg, False)
    # bad checksum, so not a packet at all
    msg = reply_msg(26, 0x15, 0x2B)
    msg[7] = (msg[7] + 1) & 0xFF
    await mock_gateway.receive_message(bytearray(msg))
    await mock_gateway.check_notifications([])
    await mock_gateway.check_updates([])
    assert device.temperature == -2.05
    assert device.available
    await mock_gateway.check_writes([])


@pytest.mark.asyncio
async def test_polling_spacing_many_panels(mock_gateway, fast_polling):
    """Test the gap between requests and between requests to the same panel."""
    boxes = list(range(1, 21))
    mock_gateway.configure_dyn_dev(temperature_config(boxes), 20)
    requests = record_requests(mock_gateway)
    assert await mock_gateway.async_setup_dyn_dev()
    await mock_gateway.check_single_update(None)
    await asyncio.sleep(25 * GAP)
    await mock_gateway.dyn_dev.async_reset()
    mock_gateway.update_dev_func.reset_mock()  # panels never reply
    assert len(requests) >= 20
    # round-robin in box order
    assert [box for (_, box) in requests] == (boxes * 2)[: len(requests)]
    times = [time for (time, _) in requests]
    assert all(
        later - earlier >= GAP * 0.99
        for earlier, later in zip(times, times[1:], strict=False)
    )
    # with 20 panels and a gap of GAP, the cycle stretches beyond PERIOD
    assert times[20] - times[0] >= 20 * GAP * 0.99 > PERIOD


@pytest.mark.asyncio
async def test_polling_spacing_few_panels(mock_gateway, fast_polling):
    """Test that each panel is asked once per period with few panels."""
    mock_gateway.configure_dyn_dev(temperature_config([3, 1, 2]), 3)
    requests = record_requests(mock_gateway)
    assert await mock_gateway.async_setup_dyn_dev()
    await mock_gateway.check_single_update(None)
    await asyncio.sleep(PERIOD * 1.5)
    await mock_gateway.dyn_dev.async_reset()
    mock_gateway.update_dev_func.reset_mock()
    assert [box for (_, box) in requests[:5]] == [1, 2, 3, 1, 2]
    times = [time for (time, _) in requests]
    assert all(
        later - earlier >= PERIOD / 3 * 0.99
        for earlier, later in zip(times, times[1:], strict=False)
    )
    assert times[3] - times[0] >= PERIOD * 0.99


@pytest.mark.asyncio
async def test_availability(mock_gateway, fast_polling):
    """Test unavailable after 3 missed replies and available on the next reply."""
    with patch("dynalite_devices_lib.temperature.TEMPERATURE_POLL_PERIOD", GAP):
        [device] = mock_gateway.configure_dyn_dev(temperature_config([26]))
        requests = record_requests(mock_gateway)
        assert await mock_gateway.async_setup_dyn_dev()
        await mock_gateway.check_single_update(None)
        start = requests[0][0]
        await sleep_until(start + GAP * 2.5)
        # two requests missed, the third not checked yet
        assert len(requests) == 3
        assert device.available
        await mock_gateway.check_updates([])
        await sleep_until(start + GAP * 3.5)
        assert len(requests) == 4
        assert not device.available
        await mock_gateway.check_single_update(device)
        # more misses don't send more updates
        await asyncio.sleep(GAP * 2)
        await mock_gateway.check_updates([])
        msg = reply_msg(26, 20, 0)
        await mock_gateway.receive_message(bytearray(msg))
        await mock_gateway.check_notifications([packet_notification(msg)])
        await mock_gateway.check_single_update(device)
        assert device.available
        assert device.temperature == 20.0
        # replies keep it available
        for _ in range(4):
            await asyncio.sleep(GAP)
            await mock_gateway.receive_message(bytearray(msg))
            await mock_gateway.check_notifications([packet_notification(msg)])
        assert device.available
        await mock_gateway.check_updates([])
        await mock_gateway.dyn_dev.async_reset()


def test_device_misses_and_recovery():
    """Test the availability bookkeeping of a device without a gateway."""
    bridge = Mock()
    bridge.temperature_panel_available.return_value = True
    device = DynalitePanelTemperatureDevice(0xFD, 26, 0x12, bridge)
    device.check_reply()  # nothing was requested
    for _ in range(2):
        device.request_temperature()
        device.check_reply()
    assert device.available
    device.request_temperature()
    device.cancel_request()  # e.g. disconnected - not a miss
    device.check_reply()
    assert device.available
    bridge.update_device.assert_not_called()
    device.request_temperature()
    device.check_reply()
    assert not device.available
    bridge.update_device.assert_called_once_with(device)
    bridge.update_device.reset_mock()
    device.update_temperature(21.0)
    assert device.available
    bridge.update_device.assert_called_once_with(device)
    bridge.request_physical_state.assert_called_with(0xFD, 26, 0x12)
    bridge.temperature_panel_available.return_value = False
    assert not device.available


@pytest.mark.asyncio
async def test_stop_on_reset(mock_gateway, fast_polling):
    """Test that the polling stops cleanly on reset."""
    mock_gateway.configure_dyn_dev(temperature_config([1, 2]), 2)
    requests = record_requests(mock_gateway)
    assert await mock_gateway.async_setup_dyn_dev()
    await mock_gateway.check_single_update(None)
    await asyncio.sleep(GAP / 2)
    assert len(requests) == 1
    poller = mock_gateway.dyn_dev._temperature_poller
    assert poller.running
    await mock_gateway.dyn_dev.async_reset()
    assert not poller.running
    assert poller._handle is None
    assert poller._pending is None
    await asyncio.sleep(PERIOD * 2)
    assert len(requests) == 1
    await mock_gateway.check_updates([])


@pytest.mark.asyncio
async def test_stop_on_disconnect(mock_gateway, fast_polling):
    """Test that polling stops on disconnect and restarts on reconnect."""
    [device] = mock_gateway.configure_dyn_dev(temperature_config([1]))
    requests = record_requests(mock_gateway)
    assert await mock_gateway.async_setup_dyn_dev()
    await mock_gateway.check_single_update(None)
    await asyncio.sleep(GAP / 2)
    assert len(requests) == 1
    poller = mock_gateway.dyn_dev._temperature_poller
    with patch("dynalite_devices_lib.dynalite.CONNECTION_RETRY_DELAY", PERIOD * 2):
        mock_gateway.reset_connection()
        await asyncio.sleep(0.05)
        await mock_gateway.check_single_update(None)
        assert not poller.running
        assert not device.available
        await asyncio.sleep(PERIOD * 2 + 0.1)
    await mock_gateway.check_single_update(None)
    assert poller.running
    assert device.available
    # one request right away on reconnect - the last one was long ago
    assert len(requests) == 2
    assert requests[1][0] - requests[0][0] >= PERIOD * 2
    await mock_gateway.dyn_dev.async_reset()
    mock_gateway.update_dev_func.reset_mock()


@pytest.mark.asyncio
async def test_reconfigure(mock_gateway, fast_polling):
    """Test adding and removing panels when reconfiguring."""
    [panel_1] = mock_gateway.configure_dyn_dev(temperature_config([1]))
    requests = record_requests(mock_gateway)
    assert await mock_gateway.async_setup_dyn_dev()
    await mock_gateway.check_single_update(None)
    await asyncio.sleep(GAP / 2)
    assert [box for (_, box) in requests] == [1]
    # remove panel 1, add panel 2 - only panel 2 is new
    [panel_2] = mock_gateway.configure_dyn_dev(
        temperature_config({"2": {dyn_const.CONF_NAME: "Hall"}})
    )
    await mock_gateway.check_single_update(panel_1)
    assert not panel_1.available
    assert panel_1.name == "Panel 1"
    assert panel_2.available
    assert panel_2.name == "Hall"
    await asyncio.sleep(GAP)
    # gap kept from the last request
    assert [box for (_, box) in requests] == [1, 2]
    assert requests[1][0] - requests[0][0] >= GAP * 0.99
    # a reply from a panel that is no longer configured is ignored
    msg = reply_msg(1, 20, 0)
    await mock_gateway.receive_message(bytearray(msg))
    await mock_gateway.check_notifications([packet_notification(msg)])
    await mock_gateway.check_updates([])
    assert panel_1.temperature is None
    # add panel 1 back - no new device, and it waits until it is due
    mock_gateway.configure_dyn_dev(temperature_config([1, 2]), 0)
    # panel 1 is available again, and panel 2 lost its name
    await mock_gateway.check_updates([panel_1, panel_2])
    await asyncio.sleep(PERIOD / 2)
    assert [box for (_, box) in requests] == [1, 2]
    await asyncio.sleep(PERIOD / 2)
    assert [box for (_, box) in requests[:3]] == [1, 2, 1]
    assert requests[2][0] - requests[0][0] >= PERIOD * 0.99
    # change the state type of the existing panels
    mock_gateway.configure_dyn_dev(
        temperature_config([1, 2], **{dyn_const.CONF_STATE_TYPE: 0x13}), 0
    )
    assert panel_1.state_type == panel_2.state_type == 0x13
    msg = reply_msg(1, 20, 0, state_type=0x13)
    await mock_gateway.receive_message(bytearray(msg))
    await mock_gateway.check_notifications([packet_notification(msg)])
    await mock_gateway.check_single_update(panel_1)
    assert panel_1.temperature == 20.0
    # remove all panels
    mock_gateway.configure_dyn_dev(temperature_config([]), 0)
    num_requests = len(requests)
    await asyncio.sleep(PERIOD)
    assert len(requests) == num_requests
    await mock_gateway.dyn_dev.async_reset()
    mock_gateway.update_dev_func.reset_mock()


def test_poller_without_panels():
    """Test that a poller without panels does not schedule anything."""
    poller = DynalitePanelTemperaturePoller()
    assert poller.interval == dyn_const.TEMPERATURE_POLL_PERIOD
    loop = Mock()
    poller.start(loop)
    poller.start(loop)  # already started
    assert poller.running
    loop.call_later.assert_not_called()
    poller.stop()
    assert not poller.running


@pytest.mark.asyncio
async def test_no_start_when_connected_during_reset(mock_gateway, no_polling):
    """Test that a CONNECTED event that arrives while resetting does not poll."""
    mock_gateway.configure_dyn_dev(temperature_config([1]))
    assert await mock_gateway.async_setup_dyn_dev()
    await mock_gateway.check_single_update(None)
    await mock_gateway.check_single_write(request_packet(1))
    await mock_gateway.dyn_dev.async_reset()
    poller = mock_gateway.dyn_dev._temperature_poller
    mock_gateway.dyn_dev.handle_event(DynetEvent(event_type=dyn_const.EVENT_CONNECTED))
    await mock_gateway.check_single_update(None)
    assert not poller.running
