"""The parts of a Dynet network that devices belong to."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from .dynalite_devices import DynaliteDevices


class Area:
    """A logical area of the network."""

    def __init__(self, number: int, bridge: "DynaliteDevices") -> None:
        """Initialize the area."""
        self._number = number
        self._bridge = bridge

    def __repr__(self) -> str:
        """Return a description for logs."""
        return f"Area({self._number})"

    @property
    def number(self) -> int:
        """Return the Dynet area number."""
        return self._number

    @property
    def name(self) -> str:
        """Return the configured name of the area."""
        return self._bridge.get_area_name(self._number)


class Panel:
    """A physical panel on the bus."""

    def __init__(self, device_code: int, box: int, bridge: "DynaliteDevices") -> None:
        """Initialize the panel."""
        self._device_code = device_code
        self._box = box
        self._bridge = bridge

    def __repr__(self) -> str:
        """Return a description for logs."""
        return f"Panel(0x{self._device_code:02X}, {self._box})"

    @property
    def device_code(self) -> int:
        """Return the device code, which is the type of the panel."""
        return self._device_code

    @property
    def box(self) -> int:
        """Return the box number, unique among panels with the same device code."""
        return self._box

    @property
    def name(self) -> str:
        """Return the configured name of the panel."""
        return self._bridge.get_temperature_panel_name(self._device_code, self._box)
