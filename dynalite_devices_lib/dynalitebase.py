"""Support for the Dynalite devices."""

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import TYPE_CHECKING

from .const import CONF_CHANNEL
from .network import Area, Panel

if TYPE_CHECKING:  # pragma: no cover
    from .dynalite_devices import DynaliteDevices


class DynaliteBaseDevice(ABC):
    """Base class for Dynalite devices."""

    def __init__(self, area: int, bridge: "DynaliteDevices", hidden: bool) -> None:
        """Initialize the device."""
        self._area = area
        self._bridge = bridge
        self._listeners: list[Callable[[DynaliteBaseDevice, bool], None]] = []
        self._hidden = hidden

    @property
    @abstractmethod
    def category(self) -> str:
        """Return the platform of the device, such as "light" or "switch"."""

    @property
    @abstractmethod
    def unique_id(self) -> str:
        """Return the ID of this device."""

    @property
    def parent(self) -> Area | Panel:
        """Return the area, or the physical panel, that this belongs to.

        Devices that belong to the same one share the same object.
        """
        return self._bridge.get_area(self._area)

    @property
    @abstractmethod
    def item_name(self) -> str | None:
        """Return the name within the parent, without the parent's name.

        None means that it stands for the whole area, so the area's name is enough.
        """

    @property
    def area_name(self) -> str:
        """Return the name of the area."""
        return self._bridge.get_area_name(self._area)

    @property
    def get_master_area(self) -> str:
        """Get the master area when combining entities from different Dynet areas to the same area."""
        return self._bridge.get_master_area(self._area)

    @property
    def hidden(self) -> bool:
        """Get whether the device should be hidden from the calling platform."""
        return self._hidden

    def add_listener(
        self, listener: Callable[["DynaliteBaseDevice", bool], None]
    ) -> None:
        """Add a listener for changes."""
        self._listeners.append(listener)

    def remove_listener(
        self, listener: Callable[["DynaliteBaseDevice", bool], None]
    ) -> None:
        """Remove a listener, if it was added."""
        if listener in self._listeners:
            self._listeners.remove(listener)

    def update_listeners(self, stop_fade: bool = False) -> None:
        """Update all listeners."""
        for listener in self._listeners:
            listener(self, stop_fade)

    @abstractmethod
    def init_level(self, level: float):
        """Initialize the level."""


class DynaliteChannelBaseDevice(DynaliteBaseDevice):
    """Representation of a Dynalite Channel as a Home Assistant device."""

    def __init__(
        self, area: int, channel: int, bridge: "DynaliteDevices", hidden: bool
    ) -> None:
        """Initialize the device."""
        self._channel = channel
        super().__init__(area, bridge, hidden)

    @property
    def available(self) -> bool:
        """Return if device is available."""
        return self._bridge.available(CONF_CHANNEL, self._area, self._channel)

    @property
    def name(self) -> str:
        """Return the name of the device."""
        return self._bridge.get_channel_name(self._area, self._channel)

    @property
    def item_name(self) -> str:
        """Return the name of the channel, without its area."""
        return self._bridge.get_channel_item_name(self._area, self._channel)

    @property
    def unique_id(self) -> str:
        """Return the ID of this device."""
        return "dynalite_area_" + str(self._area) + "_channel_" + str(self._channel)

    def stop_fade(self) -> None:
        """Update the listeners if STOP FADE is received."""
        self.update_listeners(True)


class DynaliteMultiDevice(DynaliteBaseDevice):
    """Representation of two Dynalite Presets as an on/off switch."""

    def __init__(
        self, num_devices: int, area: int, bridge: "DynaliteDevices", hidden: bool
    ) -> None:
        """Initialize the device."""
        self._devices: dict[int, DynaliteBaseDevice] = {}
        super().__init__(area, bridge, hidden)

    @property
    def name(self) -> str:
        """Return the name of the device."""
        return self._bridge.get_multi_name(self._area)

    @property
    def item_name(self) -> None:
        """Return no name, as the area's name is enough."""
        return None

    def get_device(self, devnum: int) -> DynaliteBaseDevice:
        """Get one of the devices."""
        assert devnum in self._devices
        return self._devices[devnum]

    def set_devices(self, devices: dict[int, DynaliteBaseDevice]) -> None:
        """Set the attached devices, instead of the ones that were attached."""
        self.release_devices()
        self._devices = devices
        for device in devices.values():
            device.add_listener(self.listener)

    def has_device(self, device: DynaliteBaseDevice) -> bool:
        """Return whether a device is one of the attached devices."""
        return any(attached is device for attached in self._devices.values())

    def release_devices(self) -> None:
        """Stop listening to the attached devices, when this one is dropped."""
        for device in self._devices.values():
            device.remove_listener(self.listener)

    def listener(self, device: DynaliteBaseDevice, stop_fade: bool) -> None:
        """Update the device since its internal devices changed."""
        # pylint: disable=unused-argument
        self._bridge.update_device(self)
