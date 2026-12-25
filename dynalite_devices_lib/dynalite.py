"""
Manage a Dynalite connection.

@ Author      : Troy Kelly
@ Date        : 3 Dec 2018
@ Description : Philips Dynalite Library - Unofficial interface for Philips Dynalite over RS485

@ Notes:        Requires a RS485 to IP gateway (Do not use the Dynalite one - use something cheaper)
"""

import asyncio
from collections.abc import Awaitable, Callable
import logging
import socket
import time

from .const import (
    CONF_ACTION,
    CONF_ACTION_CMD,
    CONF_AREA,
    CONF_CHANNEL,
    CONF_PRESET,
    CONF_TRGT_LEVEL,
    CONNECTION_RETRY_DELAY,
    CONNECTION_TIMEOUT,
    DYNET2_FRAME_TIMEOUT,
    DYNET2_MAX_LENGTH,
    EVENT_CHANNEL,
    EVENT_CONNECTED,
    EVENT_DISCONNECTED,
    EVENT_PACKET,
    EVENT_PRESET,
    KEEPALIVE_COUNT,
    KEEPALIVE_IDLE,
    KEEPALIVE_INTERVAL,
    LOGGER,
    MESSAGE_DELAY,
    QUEUED_PACKET_TIMEOUT,
    UNACKED_TIMEOUT,
)
from .dynet import (
    DYNET2_SYNC,
    DynetPacket,
    PacketError,
    dynet2_checksum,
    dynet2_length,
)
from .event import DynetEvent
from .inbound import DynetInbound
from .opcodes import SyncType


class Dynalite:
    """Class to represent the interaction with Dynalite."""

    def __init__(self, broadcast_func: Callable[[DynetEvent], None]) -> None:
        """Initialize the class."""
        self._loop: asyncio.AbstractEventLoop | None = None
        self._broadcast_func = broadcast_func
        self._in_buffer: list[int] = []
        # Packets waiting to be sent, with the monotonic time they were queued
        self._out_buffer: list[tuple[DynetPacket, float]] = []
        self._last_sent = 0.0
        self._message_delay = MESSAGE_DELAY  # public for testing
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._resetting = False
        self._reader_future: Awaitable[None] | None = None
        # Set while waiting for the rest of a DyNet 2 frame
        self._dynet2_wait: asyncio.TimerHandle | None = None

    async def connect_internal(self, host: str, port: int) -> bool:
        """Create the actual connection to Dynet."""
        try:
            self._reader, self._writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), CONNECTION_TIMEOUT
            )
            self._enable_keepalive()
            return True
        except (TimeoutError, ValueError, OSError) as err:
            LOGGER.warning("Could not connect to Dynet (%s)", err)
            return False

    def _enable_keepalive(self) -> None:
        """Turn on TCP keepalive so a silently dead connection gets noticed.

        Without it, a gateway that loses power or drops off the network
        leaves the read waiting forever on a quiet bus. Once the probes go
        unanswered the read fails and the reader loop reconnects.
        """
        assert self._writer
        sock = self._writer.get_extra_info("socket")
        if sock is None:
            return
        # TCP_KEEPIDLE is TCP_KEEPALIVE on macOS
        idle_option = getattr(
            socket, "TCP_KEEPIDLE", getattr(socket, "TCP_KEEPALIVE", None)
        )
        options = [
            (socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1),
            (socket.IPPROTO_TCP, idle_option, KEEPALIVE_IDLE),
            (
                socket.IPPROTO_TCP,
                getattr(socket, "TCP_KEEPINTVL", None),
                KEEPALIVE_INTERVAL,
            ),
            (socket.IPPROTO_TCP, getattr(socket, "TCP_KEEPCNT", None), KEEPALIVE_COUNT),
            # Probes stop while sent data is unacknowledged, and the kernel can
            # retry that for 15 minutes or more. This option is in milliseconds.
            (
                socket.IPPROTO_TCP,
                getattr(socket, "TCP_USER_TIMEOUT", None),
                UNACKED_TIMEOUT * 1000,
            ),
        ]
        for level, option, value in options:
            if option is None:
                continue
            try:
                sock.setsockopt(level, option, value)
            except OSError as err:
                LOGGER.debug("Could not set socket option %s (%s)", option, err)

    async def connect(self, host: str, port: int) -> bool:
        """Connect to Dynet."""
        LOGGER.debug("Connecting to Dynet on %s:%s", host, port)
        self._loop = asyncio.get_running_loop()
        self._resetting = False
        result = await self.connect_internal(host, port)
        if result and not self._resetting:
            self._reader_future = self._loop.create_task(self.reader_loop(host, port))
            self.broadcast(DynetEvent(event_type=EVENT_CONNECTED))
        return result

    async def reader_loop(self, host: str, port: int) -> None:
        """Loop to read from the stream reader and reconnect if necessary."""
        while True:
            self.write()  # write if there is something in the buffers
            try:
                assert self._reader
                data = await self._reader.read(100)
                if len(data) > 0:
                    self.receive(data)
                    continue
            except OSError as err:
                LOGGER.debug("Error reading from Dynet (%s)", err)
            # we got disconnected or EOF
            self._cancel_dynet2_wait()
            if self._writer:
                self._writer.close()
            if self._resetting:
                self._reader = None
                return  # stop loop
            self._reader = None
            self._writer = None
            self.broadcast(DynetEvent(event_type=EVENT_DISCONNECTED))
            await asyncio.sleep(CONNECTION_RETRY_DELAY)  # Don't overload the network
            while not await self.connect_internal(host, port):
                if self._resetting:
                    self._reader = None
                    return  # stop loop
                # Don't overload the network
                await asyncio.sleep(CONNECTION_RETRY_DELAY)
            if self._resetting:
                # Reset was called while reconnecting, when there was no
                # writer for it to close
                assert self._writer
                self._writer.close()
                self._reader = None
                return  # stop loop
            self.drop_stale_packets()
            # A new connection starts a new stream, so a partial packet left
            # over from the old one can never be completed
            if self._in_buffer:
                LOGGER.debug(
                    "Discarding partial packet from the old connection: %s",
                    self._in_buffer,
                )
                self._in_buffer = []
            self.broadcast(DynetEvent(event_type=EVENT_CONNECTED))

    def broadcast(self, event: DynetEvent) -> None:
        """Broadcast an event to all listeners - queue."""
        assert self._loop
        self._loop.call_soon(self._broadcast_func, event)

    def set_channel_level(
        self, area: int, channel: int, level: float, fade: float
    ) -> None:
        """Set the level of a channel.

        Uses official DyNet opcodes:
        - OFF (level=0): FADE_CHANNEL_AREA_TO_PRESET (0x6B) with preset 4
        - Any brightness (level>0): RAMP_CHANNEL_TO_LEVEL (0x71)

        The previous implementation used opcodes 0x80-0x83
        (SET_CHANNEL_X_TO_LEVEL_WITH_FADE) which are not standard DyNet
        opcodes and do not work on PDEG gateways. Opcode 0x71 is the
        official DyNet opcode for setting channel levels and works on
        all channels, controllers, and gateways.
        """
        if level <= 0:
            # OFF - use preset 4
            packet = DynetPacket.fade_area_channel_preset_packet(
                area, channel, 4, fade
            )
        else:
            # Any brightness - use 0x71 (ramp channel to level)
            target_level = int(255 - 254 * level)
            if target_level < 1:
                target_level = 1  # 0x01 = 100%
            fade_time = int(fade * 10)  # fade in 100ms steps
            if fade_time > 255:
                fade_time = 255
            if fade_time < 1:
                fade_time = 1
            packet = DynetPacket(
                area=area,
                command=0x71,  # RAMP_CHANNEL_TO_LEVEL
                data=[channel - 1, target_level, fade_time],
            )
        self.write(packet)
        broadcast_data = {
            CONF_AREA: area,
            CONF_CHANNEL: channel,
            CONF_TRGT_LEVEL: int(255 - 254.0 * level),
            CONF_ACTION: CONF_ACTION_CMD,
        }
        self.broadcast(DynetEvent(event_type=EVENT_CHANNEL, data=broadcast_data))

    def select_preset(self, area: int, preset: int, fade: float) -> None:
        """Select a preset in an area."""
        packet = DynetPacket.select_area_preset_packet(area, preset, fade)
        self.write(packet)
        broadcast_data = {
            CONF_AREA: area,
            CONF_PRESET: preset,
        }
        self.broadcast(DynetEvent(event_type=EVENT_PRESET, data=broadcast_data))

    def request_channel_level(self, area: int, channel: int) -> None:
        """Request a level for a specific channel."""
        packet = DynetPacket.request_channel_level_packet(area, channel)
        self._write_query(packet)

    def request_area_preset(self, area: int, query_channel: int) -> None:
        """Request current preset of an area."""
        packet = DynetPacket.request_area_preset_packet(area, query_channel)
        self._write_query(packet)

    def request_physical_state(
        self, device_code: int, box: int, state_type: int
    ) -> None:
        """Request a physical state (e.g. temperature) of a device."""
        packet = DynetPacket.request_physical_state_packet(device_code, box, state_type)
        self._write_query(packet)

    def _broadcast_packet(self, msg: list[int]) -> None:
        """Pass on a raw packet."""
        self.broadcast(DynetEvent(event_type=EVENT_PACKET, data={EVENT_PACKET: msg}))

    def _skip_byte(self) -> None:
        """Drop the first byte in the buffer, which doesn't start a packet."""
        LOGGER.debug(
            "Unable to process packet %s - moving one byte forward",
            ":".join(f"{c:02x}" for c in self._in_buffer[:8]),
        )
        del self._in_buffer[0]

    def _wait_for_dynet2_frame(self) -> None:
        """Wait for the rest of a DyNet 2 frame, but not for long.

        A stray 0xAC looks like the start of a frame. On a quiet bus the bytes
        it claims may not arrive for a long time, and any packet behind it,
        such as a button press, would be held up until they do.
        """
        if self._dynet2_wait is None:
            assert self._loop
            self._dynet2_wait = self._loop.call_later(
                DYNET2_FRAME_TIMEOUT, self._dynet2_wait_expired
            )

    def _cancel_dynet2_wait(self) -> None:
        """Stop waiting for the rest of a DyNet 2 frame."""
        if self._dynet2_wait is not None:
            self._dynet2_wait.cancel()
            self._dynet2_wait = None

    def _dynet2_wait_expired(self) -> None:
        """Treat an unfinished DyNet 2 frame as noise and carry on after it."""
        self._dynet2_wait = None
        self._skip_byte()
        self.receive()

    def next_packet(self) -> DynetPacket | None:
        """Get a valid packet from in_buffer.

        Bytes that don't start a packet with a valid checksum are skipped one
        at a time, so noise can't hide the packet after it. DyNet 2 frames are
        stepped over whole, so their contents can't be mistaken for packets.
        """
        packet = None
        while len(self._in_buffer) >= 8 and packet is None:
            first_byte = self._in_buffer[0]
            if first_byte == DYNET2_SYNC:
                length = dynet2_length(self._in_buffer[1])
                if length <= DYNET2_MAX_LENGTH:
                    if len(self._in_buffer) < length:
                        self._wait_for_dynet2_frame()
                        return None
                    self._cancel_dynet2_wait()
                    frame = self._in_buffer[:length]
                    if frame[-2:] == dynet2_checksum(frame[:-2]):
                        LOGGER.debug("Ignoring DyNet 2 frame: %s", frame)
                        del self._in_buffer[:length]
                        continue
            elif first_byte == SyncType.DEBUG_MSG.value:
                debug_msg = self._in_buffer[:8]
                if debug_msg[7] == DynetPacket.calc_sum(debug_msg):
                    LOGGER.debug(
                        "Dynet DEBUG message %s",
                        "".join(chr(c) for c in debug_msg[1:7]),
                    )
                    self._broadcast_packet(debug_msg)
                    del self._in_buffer[:8]
                    continue
            elif SyncType.has_value(first_byte):
                try:
                    packet = DynetPacket(msg=self._in_buffer[:8])
                except PacketError as err:
                    level = (
                        logging.WARNING
                        if first_byte == SyncType.LOGICAL.value
                        else logging.DEBUG
                    )
                    LOGGER.log(level, "%s", err)
            if packet is None:
                self._skip_byte()
                continue
            self._broadcast_packet(self._in_buffer[:8])
            del self._in_buffer[:8]
        return packet

    @staticmethod
    def event_from_packet(packet: DynetPacket) -> DynetEvent | None:
        """Create an event from a valid packet."""
        if packet.is_device_packet:
            device_event = DynetInbound.device_packet(packet)
            if device_event is None:
                LOGGER.debug("Unhandled Dynet DEVICE Inbound: %s", packet)
            return device_event
        if packet.opcode_type is not None:
            inbound_handler = DynetInbound()
            if hasattr(inbound_handler, packet.opcode_type.lower()):
                event = getattr(inbound_handler, packet.opcode_type.lower())(packet)
                return event
            LOGGER.debug("Unhandled Dynet Inbound (%s): %s", packet.opcode_type, packet)
        else:
            LOGGER.debug("Unhandled Dynet Inbound: %s", packet)
        return None

    def receive(self, data: bytes | None = None) -> None:
        """Handle data that was received."""
        if data is not None:
            for byte in data:
                self._in_buffer.append(int(byte))
        if len(self._in_buffer) < 8:
            LOGGER.debug(
                "Received %d bytes, not enough to process: %s",
                len(self._in_buffer),
                self._in_buffer,
            )
        packet = self.next_packet()
        if not packet:
            return
        LOGGER.debug("Have packet: %s", packet)
        event = self.event_from_packet(packet)
        if event:
            self.broadcast(event)
        # If there is still buffer to process - start again
        if len(self._in_buffer) >= 8:
            assert self._loop
            self._loop.call_soon(self.receive)

    def drop_stale_packets(self) -> None:
        """Drop packets that were queued too long ago to still be wanted.

        Commands queued while the gateway was unreachable would otherwise all
        be sent on reconnect, however late. Lights changing, or a lock or gate
        operating, minutes after someone asked is worse than not at all.
        """
        cutoff = time.monotonic() - QUEUED_PACKET_TIMEOUT
        fresh = [item for item in self._out_buffer if item[1] >= cutoff]
        dropped = len(self._out_buffer) - len(fresh)
        if dropped:
            LOGGER.warning(
                "Dropped %d Dynet packet(s) queued more than %s seconds ago "
                "while disconnected",
                dropped,
                QUEUED_PACKET_TIMEOUT,
            )
        self._out_buffer = fresh

    def _write_query(self, packet: DynetPacket) -> None:
        """Write a query, or skip it if it does not fit in a packet.

        The library sends queries on its own for everything in the config, so one
        for an area or channel that can't exist must not stop the setup.
        """
        try:
            self.write(packet)
        except ValueError as err:
            LOGGER.warning("Not sending a query: %s", err)

    def write(self, new_packet: DynetPacket | None = None) -> None:
        """Write a packet or trigger write loop.

        Raise ValueError if the values do not fit in a packet. Such a packet is
        not queued, as it would block the ones after it.
        """
        if new_packet is not None:
            try:
                bytes(new_packet.raw_msg)
            except ValueError as err:
                raise ValueError(
                    f"Packet {new_packet.raw_msg} has a value that does not fit"
                ) from err
            self._out_buffer.append((new_packet, time.monotonic()))
        if self._writer is None:
            LOGGER.debug("write before transport is ready. queuing")
            return
        if self._message_delay > 0:  # in testing it is set to 0
            if self._last_sent == 0.0:
                self._last_sent = time.time()
            current_time = time.time()
            elapsed = current_time - self._last_sent
            delay = self._message_delay - elapsed
            if delay > 0:
                assert self._loop
                self._loop.call_later(delay, self.write)
                return
        if len(self._out_buffer) == 0:
            return
        packet = self._out_buffer[0][0]
        msg = packet.msg
        self._writer.write(msg)
        LOGGER.debug("Dynet Sent: %s", [int(byte) for byte in msg])
        self._last_sent = time.time()
        del self._out_buffer[0]
        if len(self._out_buffer) > 0:
            assert self._loop
            self._loop.call_later(self._message_delay, self.write)

    async def async_reset(self) -> None:
        """Close sockets and timers."""
        self._resetting = True
        # Close the connection so a reader blocked on a quiet bus wakes up
        if self._writer:
            self._writer.close()
        # Wait for reader to also close
        if self._reader_future:
            await self._reader_future
