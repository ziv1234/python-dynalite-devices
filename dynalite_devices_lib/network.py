"""The Dynet network: its areas with their presets and channels, and its panels."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .network_config import NetworkConfig

if TYPE_CHECKING:  # pragma: no cover
    from .dynalite_devices import DynaliteDevices
    from .timed_cover import TimedCover

# What fits in a packet that recalls a preset
MAX_PRESET = 2048  # 256 banks of 8
MAX_PRESET_FADE = 1310.7  # seconds: two bytes, in steps of 0.02


class NotConnectedError(ConnectionError):
    """A command was not sent, because there is no connection to the gateway."""


class Subscribers[*Args]:
    """Callbacks that get the same arguments, until they unsubscribe."""

    def __init__(self) -> None:
        """Initialize without subscribers."""
        self._callbacks: dict[object, Callable[[*Args], None]] = {}

    def add(self, callback: Callable[[*Args], None]) -> Callable[[], None]:
        """Add a callback, and return a function that removes it."""
        key = object()
        self._callbacks[key] = callback

        def unsubscribe() -> None:
            """Stop calling back."""
            self._callbacks.pop(key, None)

        return unsubscribe

    def tell(self, *args: *Args) -> None:
        """Call everyone back."""
        for callback in list(self._callbacks.values()):
            callback(*args)


class Observable:
    """Something whose state can be followed."""

    def __init__(self) -> None:
        """Initialize without subscribers."""
        self._subscribers = Subscribers[()]()

    def subscribe(self, callback: Callable[[], None]) -> Callable[[], None]:
        """Call back when the state changes, until the returned function is called."""
        return self._subscribers.add(callback)

    def _notify(self) -> None:
        """Tell the subscribers that the state changed."""
        self._subscribers.tell()


@dataclass(frozen=True, kw_only=True)
class PresetRecalled:
    """An area went to a preset, or reported that it is at one."""

    area: int
    preset: int


@dataclass(frozen=True, kw_only=True)
class NetworkChanges:
    """What is new, has other settings, or is gone."""

    added: "tuple[NetworkItem, ...]" = ()
    updated: "tuple[NetworkItem, ...]" = ()
    removed: "tuple[NetworkItem, ...]" = ()

    def __bool__(self) -> bool:
        """Return whether there are any changes."""
        return bool(self.added or self.updated or self.removed)


class DynetNetwork:
    """The network behind a gateway."""

    def __init__(self, bridge: "DynaliteDevices") -> None:
        """Initialize the network."""
        self._bridge = bridge
        self._change_subscribers = Subscribers[NetworkChanges]()
        self._connection_subscribers = Subscribers[bool]()
        self._preset_subscribers = Subscribers[PresetRecalled]()
        # What the connection subscribers heard last
        self._told_connected = False

    def configure(self, config: NetworkConfig) -> NetworkChanges:
        """Set the configuration, and return what changed in the network.

        This replaces the one from DynaliteDevices.configure, apart from the
        address and name of the gateway.
        """
        return self._bridge.configure_network(config)

    def subscribe_changes(
        self, callback: Callable[[NetworkChanges], None]
    ) -> Callable[[], None]:
        """Call back when anything is added, changed or removed.

        That is after a new configuration, and when something is discovered or
        forgotten. It ends when the returned function is called.
        """
        return self._change_subscribers.add(callback)

    def changed(self, changes: NetworkChanges) -> None:
        """Tell the subscribers what changed. Only for use by the library."""
        self._change_subscribers.tell(changes)

    @property
    def connected(self) -> bool:
        """Return whether there is a connection to the gateway."""
        return self._bridge.is_connected

    def subscribe_connection(
        self, callback: Callable[[bool], None]
    ) -> Callable[[], None]:
        """Call back with True when connected, and with False when disconnected.

        That includes a connection that the application closes itself. The
        callback is not called for the state at the time of subscribing, which
        is in connected. It ends when the returned function is called.
        """
        return self._connection_subscribers.add(callback)

    def connection_changed(self) -> None:
        """Tell the subscribers if this is news. Only for use by the library."""
        if self.connected != self._told_connected:
            self._told_connected = self.connected
            self._connection_subscribers.tell(self._told_connected)

    def subscribe_presets(
        self, callback: Callable[[PresetRecalled], None]
    ) -> Callable[[], None]:
        """Call back for every preset on the bus, and the ones we recall.

        Unlike Area.subscribe, that is also when the area already was at the
        preset, and for areas and presets that are not configured. An area that
        answers what its preset is counts too, as after connecting. It ends when
        the returned function is called.
        """
        return self._preset_subscribers.add(callback)

    def preset_recalled(self, area: int, preset: int) -> None:
        """Tell the subscribers about a preset. Only for use by the library."""
        self._preset_subscribers.tell(PresetRecalled(area=area, preset=preset))

    @property
    def areas(self) -> dict[int, "Area"]:
        """Return the areas that are configured or were discovered, by number."""
        return {area: self._bridge.get_area(area) for area in self._bridge.area_numbers}

    @property
    def panels(self) -> dict[tuple[int, int], "Panel"]:
        """Return the configured panels, by device code and box."""
        return {key: self._bridge.get_panel(*key) for key in self._bridge.panel_keys}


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


class Channel(Observable):
    """A channel of an area, such as a dimmer or relay output."""

    def __init__(self, area: "Area", number: int, bridge: "DynaliteDevices") -> None:
        """Initialize the channel."""
        super().__init__()
        self._area = area
        self._number = number
        self._bridge = bridge
        self._level: float | None = None

    def __repr__(self) -> str:
        """Return a description for logs."""
        return f"Channel({self._area.number}, {self._number})"

    @property
    def area(self) -> "Area":
        """Return the area of the channel."""
        return self._area

    @property
    def number(self) -> int:
        """Return the Dynet channel number, starting at 1."""
        return self._number

    @property
    def name(self) -> str:
        """Return the configured name of the channel, without its area."""
        return self._bridge.get_channel_item_name(self._area.number, self._number)

    @property
    def level(self) -> float | None:
        """Return the last known level, from 0.0 to 1.0, or None if not known yet.

        This is what the bus or our own commands said. During a fade it is the
        level in the last report, or the target if we only saw the command.
        Recalling a preset does not change it, because the levels in a preset
        are stored in the Dynalite devices.
        """
        return self._level

    async def set_level(self, level: float, fade: float | None = None) -> None:
        """Set the level, with a fade in seconds or else the configured one.

        The packet has room for a fade of up to 5.1 seconds. Longer ones are
        shortened to that.

        Raise NotConnectedError if there is no connection to the gateway, and
        ValueError if the level is not between 0.0 and 1.0 or the fade is
        negative.
        """
        if not 0 <= level <= 1:
            raise ValueError("Levels are between 0.0 and 1.0")
        if fade is None:
            fade = self._bridge.get_channel_fade(self._area.number, self._number)
        if fade < 0:
            raise ValueError("Fades cannot be negative")
        self._bridge.check_connected()
        self._bridge.fade_channel(self._area.number, self._number, level, fade)
        # Let the event loop update the state, as in Area.recall_preset
        await asyncio.sleep(0)

    def level_changed(self, level: float) -> None:
        """Handle a new level. Only for use by the library."""
        # A raw level of 0 on the bus is just over 1.0
        level = min(level, 1.0)
        if level != self._level:
            self._level = level
            self._notify()


class Area(Observable):
    """A logical area of the network."""

    def __init__(self, number: int, bridge: "DynaliteDevices") -> None:
        """Initialize the area."""
        super().__init__()
        self._number = number
        self._bridge = bridge
        self._presets: dict[int, Preset] = {}
        self._current_preset: Preset | None = None
        self._channels: dict[int, Channel] = {}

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
    def channels(self) -> dict[int, Channel]:
        """Return the channels that are configured or were discovered, by number."""
        return {
            channel: self.get_channel(channel)
            for channel in self._bridge.get_channel_numbers(self._number)
        }

    @property
    def cover(self) -> "TimedCover | None":
        """Return the timed cover, or None if the area is not configured as one."""
        return self._bridge.get_cover(self._number)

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

    def preset_recalled(self, preset: int) -> None:
        """Handle that a preset was recalled. Only for use by the library."""
        old_preset = self._current_preset
        self._current_preset = self._get_preset(preset)
        if self._current_preset is not old_preset:
            self._notify()

    def get_channel(self, channel: int) -> Channel:
        """Return the object for a channel, always the same one.

        Only for use by the library. Applications use channels.
        """
        if channel not in self._channels:
            self._channels[channel] = Channel(self, channel, self._bridge)
        return self._channels[channel]

    def _get_preset(self, preset: int) -> Preset:
        """Return the object for a preset, always the same one."""
        if preset not in self._presets:
            self._presets[preset] = Preset(self, preset, self._bridge)
        return self._presets[preset]


class Panel(Observable):
    """A physical panel on the bus."""

    def __init__(self, device_code: int, box: int, bridge: "DynaliteDevices") -> None:
        """Initialize the panel."""
        super().__init__()
        self._device_code = device_code
        self._box = box
        self._bridge = bridge
        self._temperature: float | None = None
        self._responding = True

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

    @property
    def temperature(self) -> float | None:
        """Return the last temperature in degrees Celsius, or None if not known yet."""
        return self._temperature

    @property
    def responding(self) -> bool:
        """Return whether the panel answers.

        False after several unanswered requests in a row, until the next answer.
        """
        return self._responding

    def temperature_reported(self, temperature: float) -> None:
        """Handle a valid temperature reply. Only for use by the library."""
        changed = not self._responding or temperature != self._temperature
        self._responding = True
        self._temperature = temperature
        if changed:
            self._notify()

    def stopped_responding(self) -> None:
        """Handle too many unanswered requests. Only for use by the library."""
        if self._responding:
            self._responding = False
            self._notify()


type NetworkItem = "Area | Preset | Channel | TimedCover | Panel"
