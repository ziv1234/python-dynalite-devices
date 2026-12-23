"""Support for the Dynalite channels as covers."""

from typing import TYPE_CHECKING

from .const import ATTR_POSITION, ATTR_TILT_POSITION, CONF_TEMPLATE, CONF_TIME_COVER
from .dynalitebase import DynaliteBaseDevice, DynaliteMultiDevice
from .light import DynaliteChannelLightDevice
from .switch import DynalitePresetSwitchDevice
from .timed_cover import Motion, TimedCover

if TYPE_CHECKING:  # pragma: no cover
    from .dynalite_devices import DynaliteDevices


class DynaliteTimeCoverDevice(DynaliteMultiDevice):
    """Representation of a timed cover as a Home Assistant Cover."""

    def __init__(
        self, area: int, bridge: "DynaliteDevices", cover: TimedCover, hidden: bool
    ) -> None:
        """Initialize the cover."""
        self._cover = cover
        cover.on_step = self._on_step
        super().__init__(4, area, bridge, hidden)

    @property
    def cover(self) -> TimedCover:
        """Return the cover of the network that this stands for."""
        return self._cover

    @property
    def available(self) -> bool:
        """Return if device is available."""
        return self._bridge.available(CONF_TEMPLATE, self._area, CONF_TIME_COVER)

    @property
    def category(self) -> str:
        """Return the category of the entity: light, switch, or cover."""
        return "cover"

    @property
    def unique_id(self) -> str:
        """Return the ID of this room switch."""
        return "dynalite_area_" + str(self._area) + "_time_cover"

    @property
    def has_tilt(self) -> bool:
        """Return whether cover supports tilt."""
        return self._cover.has_tilt

    @property
    def device_class(self) -> str:
        """Return the class of the cover."""
        return self._bridge.get_device_class(self._area)

    @property
    def current_cover_position(self) -> int:
        """Return the position of the cover from 0 to 100."""
        return int((self._cover.position or 0) * 100)

    @property
    def is_opening(self) -> bool:
        """Return whether cover is currently opening."""
        return self._cover.motion is Motion.OPENING

    @property
    def is_closing(self) -> bool:
        """Return whether cover is currently closing."""
        return self._cover.motion is Motion.CLOSING

    @property
    def is_closed(self) -> bool:
        """Return whether cover is closed."""
        return not self._cover.position

    async def async_open_cover(self, **kwargs) -> None:
        """Open the cover."""
        # pylint: disable=unused-argument
        self._cover.send_open()

    async def async_close_cover(self, **kwargs) -> None:
        """Close the cover."""
        # pylint: disable=unused-argument
        self._cover.send_close()

    async def async_set_cover_position(self, **kwargs) -> None:
        """Set the cover to a specific position."""
        await self._cover.send_position(kwargs[ATTR_POSITION] / 100)

    async def async_stop_cover(self, **kwargs) -> None:
        """Stop the cover."""
        # pylint: disable=unused-argument
        self._cover.send_stop()

    def release_devices(self) -> None:
        """Also stop the position timer, when this cover is dropped."""
        self._cover.release()
        super().release_devices()

    def listener(self, device: DynaliteBaseDevice, stop_fade: bool) -> None:
        """Update according to updates in underlying devices."""
        if device == self.get_device(1):
            assert isinstance(device, DynalitePresetSwitchDevice)
            if device.is_on:
                self._cover.move_to(1.0)
        elif device == self.get_device(2):
            assert isinstance(device, DynalitePresetSwitchDevice)
            if device.is_on:
                self._cover.move_to(0.0)
        elif device == self.get_device(3):
            assert isinstance(device, DynalitePresetSwitchDevice)
            if device.is_on:
                self._cover.halt()
        else:
            assert device == self.get_device(4)
            assert isinstance(device, DynaliteChannelLightDevice)
            if stop_fade or device.direction == "stop":
                self._cover.follow(device.level, device.level)
            elif device.direction == "open":
                self._cover.move_to(1.0)
            else:
                self._cover.move_to(0.0)
        super().listener(device, stop_fade)

    def init_level(self, level):
        """Initialize to a given position."""
        self._cover.restore(level / 100.0)

    def _on_step(self) -> None:
        """Update the device whenever the cover may have moved."""
        self._bridge.update_device(self)


class DynaliteTimeCoverWithTiltDevice(DynaliteTimeCoverDevice):
    """Representation of a timed cover that uses up and down for tilt."""

    @property
    def current_cover_tilt_position(self) -> int:
        """Return the current cover tilt."""
        return int((self._cover.tilt or 0) * 100)

    async def async_open_cover_tilt(self, **kwargs) -> None:
        """Open the cover tilt."""
        # pylint: disable=unused-argument
        if self._cover.tilt != 1:
            await self._cover.send_tilt(1)

    async def async_close_cover_tilt(self, **kwargs) -> None:
        """Close the cover tilt."""
        # pylint: disable=unused-argument
        if self._cover.tilt:
            await self._cover.send_tilt(0)

    async def async_set_cover_tilt_position(self, **kwargs) -> None:
        """Set the cover tilt position."""
        await self._cover.send_tilt(kwargs[ATTR_TILT_POSITION] / 100)

    async def async_stop_cover_tilt(self, **kwargs) -> None:
        """Stop cover tilt."""
        # pylint: disable=unused-argument
        await self.async_stop_cover()
