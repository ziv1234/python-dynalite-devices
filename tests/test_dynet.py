"""Tests for various packets in DynetPacket."""

import pytest

from dynalite_devices_lib.dynet import DynetPacket, PacketError


def test_packet_lengths():
    """Test what happens when creating a packet of size not equal to 8."""
    packet = DynetPacket(area=3, command=6, data=[1, 2, 3])
    with pytest.raises(PacketError):
        DynetPacket(packet.msg[0:7])
    with pytest.raises(PacketError):
        DynetPacket(packet.msg + bytearray([3]))
    DynetPacket(packet.msg[0:8])


def test_channel_fade_limit():
    """Test that set_channel_level has a limit at 0xFF (5.1 seconds)."""
    packet1 = DynetPacket.set_channel_level_packet(1, 1, 1, 100)
    packet2 = DynetPacket.set_channel_level_packet(1, 1, 1, 5.101)
    packet3 = DynetPacket.set_channel_level_packet(1, 1, 1, 5.05)
    assert packet1.msg == packet2.msg
    assert packet1.msg != packet3.msg


def test_device_packet_from_msg():
    """Test that a DEVICE (0x5C) packet with a valid checksum is accepted."""
    msg = [0x5C, 0xFD, 0x1A, 0xB7, 0x12, 0x00, 0x00, 0xC4]
    packet = DynetPacket(msg=msg)
    assert packet.msg == bytearray(msg)
    assert packet.raw_msg == msg
    assert packet.area == -1
    assert packet.command == -1
    assert packet.data == [0xFD, 0x1A, 0xB7, 0x12, 0x00, 0x00]
    assert packet.opcode_type is None


def test_device_packet_bad_checksum():
    """Test that a DEVICE packet with a wrong checksum is rejected."""
    with pytest.raises(PacketError):
        DynetPacket(msg=[0x5C, 0xFD, 0x1A, 0xB7, 0x12, 0x00, 0x00, 0xC5])


def test_logical_packet_from_msg_unchanged():
    """Test that a LOGICAL packet from msg still parses area/command/data."""
    packet = DynetPacket(msg=[0x1C, 0x41, 0x0C, 0x49, 0x00, 0x00, 0xFF, 0x4F])
    assert packet.area == 0x41
    assert packet.command == 0x49
    assert packet.data == [0x0C, 0x00, 0x00]


def test_other_sync_from_msg_rejected():
    """Test that a packet with a sync other than LOGICAL or DEVICE is rejected."""
    msg = [0x6C, 1, 2, 3, 4, 5, 6]
    msg.append(DynetPacket.calc_sum(msg))
    with pytest.raises(AssertionError):
        DynetPacket(msg=msg)
