"""The Dynet network: its areas with their presets, and its panels."""

import asyncio
from collections.abc import Callable
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from .dynalite_devices import DynaliteDevices

# What fits in a packet that recalls a preset
MAX_PRESET = 2048  # 256 banks of 8
MAX_PRESET_FADE = 1310.7  # seconds: two bytes, in steps of 0.02


class NotConnectedError(ConnectionError):
    """A command was not sent, because there is no connection to the gateway."""


class DynetNetwork:
    """The network behind a gateway."""

    def __init__(self, bridge: "DynaliteDevices") -> None:
        """Initialize the network."""
        self._bridge = bridge

    @property
    def areas(self) -> dict[int, "Area"]:
        """Return the areas that are configured or were discovered, by number."""
        return {area: self._bridge.get_area(area) for area in self._bridge.area_numbers}


class Preset:
    """A preset of an area."""

    def __init__(self, area: "Area", number: int, bridge: "DynaliteDevices") -> None:
        """Initialize the preset."""
        self._area = area
        self._number = number
        self._bridge = bridge

    def __repr__(self) -> str:
        """Return a description for logs."""
        return f"Preset({self._area.number}, {self._number})"

    @property
    def area(self) -> "Area":
        """Return the area of the preset."""
        return self._area

    @property
    def number(self) -> int:
        """Return the Dynet preset number, starting at 1."""
        return self._number

    @property
    def name(self) -> str:
        """Return the configured name of the preset, without its area."""
        return self._bridge.get_preset_item_name(self._area.number, self._number)


class Area:
    """A logical area of the network."""

    def __init__(self, number: int, bridge: "DynaliteDevices") -> None:
        """Initialize the area."""
        self._number = number
        self._bridge = bridge
        self._presets: dict[int, Preset] = {}
        self._current_preset: Preset | None = None
        self._subscribers: dict[object, Callable[[], None]] = {}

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

    @property
    def presets(self) -> dict[int, Preset]:
        """Return the presets that are configured or were discovered, by number."""
        return {
            preset: self._get_preset(preset)
            for preset in self._bridge.get_preset_numbers(self._number)
        }

    @property
    def current_preset(self) -> Preset | None:
        """Return the last preset recalled in the area, or None if not known yet.

        This is what the bus or our own commands said. It does not follow a
        preset switch that is turned off or gets a restored state, because
        neither changes anything in the area.
        """
        return self._current_preset

    async def recall_preset(self, preset: int, fade: float | None = None) -> None:
        """Recall a preset, with a fade in seconds or else the configured one.

        Raise NotConnectedError if there is no connection to the gateway, and
        ValueError if the preset or the fade does not fit in a packet.
        """
        if not 1 <= preset <= MAX_PRESET:
            raise ValueError(f"Preset {preset} is not between 1 and {MAX_PRESET}")
        if fade is None:
            fade = self._bridge.get_preset_fade(self._number, preset)
        if not 0 <= fade <= MAX_PRESET_FADE:
            raise ValueError(f"Fade {fade} is not between 0 and {MAX_PRESET_FADE} s")
        self._bridge.check_connected()
        self._bridge.select_preset(self._number, preset, fade)
        # The state is updated through the event loop. Let that happen first, so
        # that current_preset is the new one when this returns.
        await asyncio.sleep(0)

    def subscribe(self, callback: Callable[[], None]) -> Callable[[], None]:
        """Call back when the current preset changes, until the result is called."""
        key = object()
        self._subscribers[key] = callback

        def unsubscribe() -> None:
            """Stop calling back."""
            self._subscribers.pop(key, None)

        return unsubscribe

    def preset_recalled(self, preset: int) -> None:
        """Handle that a preset was recalled. Only for use by the library."""
        old_preset = self._current_preset
        self._current_preset = self._get_preset(preset)
        if self._current_preset is not old_preset:
            for callback in list(self._subscribers.values()):
                callback()

    def _get_preset(self, preset: int) -> Preset:
        """Return the object for a preset, always the same one."""
        if preset not in self._presets:
            self._presets[preset] = Preset(self, preset, self._bridge)
        return self._presets[preset]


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
