"""A cover without position feedback, which is estimated from how long it moves."""

import asyncio
from collections.abc import Callable
from enum import Enum
from typing import TYPE_CHECKING

from .network import Area, Observable

if TYPE_CHECKING:  # pragma: no cover
    from .dynalite_devices import DynaliteDevices


class Motion(Enum):
    """What a cover is doing."""

    STOPPED = "stopped"
    OPENING = "opening"
    CLOSING = "closing"


class TimedCover(Observable):
    """A cover that an area's open, close and stop presets move.

    The send_* methods are for the devices, which queue their commands while
    there is no connection. Applications use the methods that check it first.
    """

    def __init__(
        self,
        area: Area,
        bridge: "DynaliteDevices",
    ) -> None:
        """Initialize the cover. It needs configure() before use."""
        super().__init__()
        self._area = area
        self._bridge = bridge
        self._open_preset = self._close_preset = self._stop_preset = 0
        self._poll_timer = 0.0
        self._has_tilt = False
        self._position = 0.0
        self._tilt = 0.0
        self._known = False
        self._motion = Motion.STOPPED
        # Called on every step, even if nothing changed. Only for the device
        self.on_step: Callable[[], None] | None = None

    def configure(
        self, presets: tuple[int, int, int], poll_timer: float, has_tilt: bool
    ) -> None:
        """Set the open, close and stop presets, and the settings that are not live.

        Only for use by the library. The position is kept.
        """
        self._open_preset, self._close_preset, self._stop_preset = presets
        self._poll_timer = poll_timer
        self._has_tilt = has_tilt

    def __repr__(self) -> str:
        """Return a description for logs."""
        return f"TimedCover({self._area.number})"

    @property
    def area(self) -> Area:
        """Return the area of the cover."""
        return self._area

    @property
    def has_tilt(self) -> bool:
        """Return whether the cover has a tilt."""
        return self._has_tilt

    @property
    def position(self) -> float | None:
        """Return the position, from 0.0 (closed) to 1.0, or None if not known yet."""
        # A raw channel level of 0 on the bus is just over 1.0
        return min(self._position, 1.0) if self._known else None

    @property
    def tilt(self) -> float | None:
        """Return the tilt, from 0.0 to 1.0, or None without tilt or if not known yet."""
        return self._tilt if self._has_tilt and self._known else None

    @property
    def motion(self) -> Motion:
        """Return whether the cover is opening, closing or stopped."""
        return self._motion

    def restore(self, position: float, tilt: float | None = None) -> None:
        """Set the position, and maybe tilt, from before a restart.

        This moves nothing and does not call the subscribers.
        """
        for value in (position, tilt):
            if value is not None:
                self._check_fraction(value)
        self._position = position
        if tilt is not None:
            self._tilt = tilt
        self._known = True

    async def open(self) -> None:
        """Start opening the cover.

        Like the other commands, raise NotConnectedError if there is no
        connection to the gateway.
        """
        self._bridge.check_connected()
        self.send_open()

    async def close(self) -> None:
        """Start closing the cover."""
        self._bridge.check_connected()
        self.send_close()

    async def stop(self) -> None:
        """Stop the cover."""
        self._bridge.check_connected()
        self.send_stop()

    async def set_position(self, position: float) -> None:
        """Move to a position from 0.0 (closed) to 1.0, and return once it is there.

        If the connection is lost on the way, the stop is queued like the
        commands of a device, so that it is still sent after a quick reconnect.
        """
        self._check_fraction(position)
        self._bridge.check_connected()
        await self.send_position(position)

    async def set_tilt(self, tilt: float) -> None:
        """Move to a tilt from 0.0 to 1.0, and return once it is there."""
        if not self._has_tilt:
            raise ValueError("The cover has no tilt")
        self._check_fraction(tilt)
        self._bridge.check_connected()
        await self.send_tilt(tilt)

    def send_open(self) -> None:
        """Send the preset that opens the cover, and follow it."""
        self._recall(self._open_preset)
        self.move_to(1.0)

    def send_close(self) -> None:
        """Send the preset that closes the cover, and follow it."""
        self._recall(self._close_preset)
        self.move_to(0.0)

    def send_stop(self) -> None:
        """Send the preset that stops the cover, and stop following it."""
        self._recall(self._stop_preset)
        self.halt()

    async def send_position(self, position: float) -> None:
        """Move towards a position, and stop there."""
        position_diff = position - self._position
        if position_diff > 0.001:
            self.send_open()
            while self._position < position and self._motion is Motion.OPENING:
                await asyncio.sleep(self._poll_timer)
            still_moving = self._motion is Motion.OPENING
        elif position_diff < -0.001:
            self.send_close()
            while self._position > position and self._motion is Motion.CLOSING:
                await asyncio.sleep(self._poll_timer)
            still_moving = self._motion is Motion.CLOSING
        else:
            self.send_stop()
            return
        if still_moving:
            self.send_stop()
            await asyncio.sleep(self._poll_timer)  # doing twice for safety
            self.send_stop()

    async def send_tilt(self, tilt: float) -> None:
        """Move the cover up or down by as much as the tilt has to change."""
        area = self._area.number
        factor = self._bridge.get_cover_tilt_duration(
            area
        ) / self._bridge.get_cover_duration(area)
        target = self._position + (tilt - self._tilt) * factor
        # In whole percents, rounded down
        await self.send_position(int(100 * max(0, min(1, target))) / 100)

    def move_to(self, target: float) -> None:
        """Follow the cover as it moves from its current position to a target."""
        self.follow(self._position, target)

    def halt(self) -> None:
        """Handle that the cover stopped where we think it is."""
        self.follow(self._position, self._position)

    def follow(self, actual: float, target: float) -> None:
        """Follow the cover as it moves from an actual level to a target level.

        The first time, assume that it is already at its target.
        """
        before = self._state()
        if actual == target:
            motion, first_position = Motion.STOPPED, target
        elif target > actual:
            motion, first_position = Motion.OPENING, 1.0
        else:
            motion, first_position = Motion.CLOSING, 0.0
        if not self._known:
            self._position = first_position
            self._known = True
        self._motion = motion
        if motion is Motion.STOPPED:
            self._bridge.remove_timer_listener(self._step)
        else:
            self._bridge.add_timer_listener(self._step)
        self._stepped(before)

    def release(self) -> None:
        """Stop following the cover, when it is dropped."""
        self._bridge.remove_timer_listener(self._step)

    def _step(self) -> None:
        """Update the position and tilt after another tick of the timer."""
        assert self._motion is not Motion.STOPPED
        before = self._state()
        opening = self._motion is Motion.OPENING
        moved = self._poll_timer if opening else -self._poll_timer
        area = self._area.number
        self._position += moved / self._bridge.get_cover_duration(area)
        if self._has_tilt:
            tilt = self._tilt + moved / self._bridge.get_cover_tilt_duration(area)
            self._tilt = max(0.0, min(1.0, tilt))
        if self._position >= 1 if opening else self._position <= 0:
            self._position = 1.0 if opening else 0.0
            self._motion = Motion.STOPPED
            self._bridge.remove_timer_listener(self._step)
        self._stepped(before)

    def _state(self) -> tuple[float | None, float | None, Motion]:
        """Return everything that subscribers can see."""
        return self.position, self.tilt, self._motion

    def _stepped(self, before: tuple[float | None, float | None, Motion]) -> None:
        """Tell the device, and also the subscribers if something changed."""
        if self.on_step:
            self.on_step()
        if self._state() != before:
            self._notify()

    def _recall(self, preset: int) -> None:
        """Recall a preset with its configured fade."""
        area = self._area.number
        fade = self._bridge.get_preset_fade(area, preset)
        self._bridge.select_preset(area, preset, fade)

    @staticmethod
    def _check_fraction(value: float) -> None:
        """Raise an error if a position or tilt is out of range."""
        if not 0 <= value <= 1:
            raise ValueError("Positions and tilts are between 0.0 and 1.0")
