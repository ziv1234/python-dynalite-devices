"""Class to create devices from a Dynalite hub."""

import asyncio
from collections.abc import Callable, Collection
from typing import Any

from .config import DynaliteConfig
from .const import (
    ACTIVE_INIT,
    ACTIVE_ON,
    CONF_ACT_LEVEL,
    CONF_ACTION,
    CONF_ACTION_CMD,
    CONF_ACTION_PRESET,
    CONF_ACTION_REPORT,
    CONF_ACTION_STOP,
    CONF_AREA,
    CONF_AREA_OVERRIDE,
    CONF_BOX,
    CONF_CHANNEL,
    CONF_CHANNEL_COVER,
    CONF_CHANNEL_TYPE,
    CONF_CLOSE_PRESET,
    CONF_DEVICE_CLASS,
    CONF_DEVICE_CODE,
    CONF_DURATION,
    CONF_FADE,
    CONF_HIDDEN_ENTITY,
    CONF_HOST,
    CONF_LEVEL,
    CONF_NAME,
    CONF_NONE,
    CONF_OPEN_PRESET,
    CONF_PORT,
    CONF_PRESET,
    CONF_QUERY_CHANNEL,
    CONF_ROOM,
    CONF_ROOM_OFF,
    CONF_ROOM_ON,
    CONF_STATE_TYPE,
    CONF_STATE_VALUE,
    CONF_STOP_PRESET,
    CONF_TEMPLATE,
    CONF_TILT_TIME,
    CONF_TIME_COVER,
    CONF_TRGT_LEVEL,
    DEFAULT_CHANNEL_TYPE,
    DEFAULT_COVER_CLASS,
    EVENT_CHANNEL,
    EVENT_CONNECTED,
    EVENT_DISCONNECTED,
    EVENT_PACKET,
    EVENT_PHYSICAL_STATE,
    EVENT_PRESET,
    LOGGER,
    NOTIFICATION_PACKET,
    NOTIFICATION_PRESET,
)
from .cover import DynaliteTimeCoverDevice, DynaliteTimeCoverWithTiltDevice
from .dynalite import Dynalite
from .dynalitebase import DynaliteBaseDevice
from .dynet import DynetPacket
from .event import DynetEvent
from .light import DynaliteChannelLightDevice
from .network import (
    Area,
    DynetNetwork,
    NetworkChanges,
    NetworkItem,
    NotConnectedError,
    Panel,
)
from .network_config import NetworkConfig
from .switch import (
    DynaliteChannelSwitchDevice,
    DynaliteDualPresetSwitchDevice,
    DynalitePresetSwitchDevice,
)
from .temperature import (
    DynalitePanelTemperatureDevice,
    DynalitePanelTemperaturePoller,
    decode_temperature,
)
from .timed_cover import TimedCover

# A temperature panel is identified by its device code and box
PanelKey = tuple[int, int]

# What a time cover needs, apart from the settings of its area
COVER_SETTINGS = (
    CONF_OPEN_PRESET,
    CONF_CLOSE_PRESET,
    CONF_STOP_PRESET,
    CONF_CHANNEL_COVER,
    CONF_DURATION,
    CONF_TILT_TIME,
)


class DynaliteNotification:
    """A notification from the network that is sent to the application."""

    def __init__(self, notification: str, data: dict[str, Any]):
        """Create a notification."""
        self.notification = notification
        self.data = data

    def __repr__(self):
        """Print a notification for logs."""
        return (
            "DynaliteNotification(notification="
            + self.notification
            + ", data="
            + str(self.data)
            + ")"
        )

    def __eq__(self, other):
        """Compare two notification, mostly for debug."""
        return self.notification == other.notification and self.data == other.data


class DynaliteDevices:
    """Manages a single Dynalite bridge."""

    def __init__(
        self,
        new_device_func: Callable[[list[DynaliteBaseDevice]], None],
        update_device_func: Callable[[DynaliteBaseDevice | None], None],
        notification_func: Callable[[DynaliteNotification], None],
        remove_device_func: Callable[[list[DynaliteBaseDevice]], None] | None = None,
    ) -> None:
        """Initialize the system.

        remove_device_func gets the devices that a new configuration does not
        include anymore. It also gets a device that has to be replaced, just
        before new_device_func gets the new one with the same unique ID. Without
        it, these devices are kept, and they are unavailable while they are not
        in the configuration.
        """
        self._host = ""
        self._port = 0
        self.name = None  # public
        self._poll_timer = 0.0
        self._default_fade = 0.0
        self._default_query_channel = 0
        self._active = ""
        self._auto_discover = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._new_device_func = new_device_func
        self._update_device_func = update_device_func
        self._notification_func = notification_func
        self._remove_device_func = remove_device_func
        self._configured = False
        self.connected = False  # public
        self._was_disconnected = False
        self._added_presets: dict[int, Any] = {}
        self._added_channels: dict[int, Any] = {}
        self._added_room_switches: dict[int, Any] = {}
        self._added_time_covers: dict[int, Any] = {}
        self._waiting_devices: list[DynaliteBaseDevice] = []
        self._timer_active = False
        self._timer_callbacks: set[Callable[[], None]] = set()
        self._area: dict[int, Any] = {}
        self._dynalite = Dynalite(broadcast_func=self.handle_event)
        self._resetting = False
        self._default_presets: dict[int, Any] = {}
        self.network = DynetNetwork(self)  # public
        self._areas: dict[int, Area] = {}
        self._panels: dict[PanelKey, Panel] = {}
        self._temperature_panels: dict[PanelKey, dict[str, Any]] = {}
        self._added_temperature_panels: dict[
            PanelKey, DynalitePanelTemperatureDevice
        ] = {}
        # self._area has the configured areas and everything found on the bus.
        # These say which presets and channels of each area are which. The value
        # of a found item is whether it was found with autodiscovery.
        self._configured_items: dict[int, dict[str, set[int]]] = {}
        self._discovered: dict[int, dict[str, dict[int, bool]]] = {}
        # last settings of areas that were removed, as devices may outlive them
        self._removed_areas: dict[int, Any] = {}
        self._covers: dict[int, TimedCover] = {}
        # dropped devices whose state the ones that replace them take over
        self._replaced: dict[str, Any] = {}
        self._temperature_poller = DynalitePanelTemperaturePoller()

    async def async_setup(self) -> bool:
        """Set up a Dynalite bridge based on host parameter in the config."""
        LOGGER.debug("bridge async_setup")
        self._loop = asyncio.get_running_loop()
        # Run the dynalite object. Assumes self.configure() has been called
        self._resetting = False
        self._was_disconnected = False
        self.connected = await self._dynalite.connect(self._host, self._port)
        return self.connected

    def configure(self, config: dict[str, Any]) -> None:
        """Configure a Dynalite bridge.

        When called again, the devices are brought in line with the new
        configuration. See also remove_device_func.
        """
        LOGGER.debug("bridge async_configure - %s", config)
        self._apply(DynaliteConfig(config))

    def configure_network(self, config: NetworkConfig) -> NetworkChanges:
        """Configure the network and return what changed.

        For DynetNetwork.configure. The connection keeps its settings.
        """
        LOGGER.debug("bridge configure_network - %s", config)
        connection = {
            CONF_NAME: self.name,
            CONF_HOST: self._host,
            CONF_PORT: self._port,
        }
        return self._apply(
            DynaliteConfig.from_network(config, connection if self._host else {})
        )

    def _apply(self, configurator: DynaliteConfig) -> NetworkChanges:
        """Bring everything in line with a configuration, and return what changed."""
        old_network = self._network_settings()
        self._configured = False
        old_states = self._visible_states()
        known = self._known_items()
        # insert the global values
        self._host = configurator.host
        self._port = configurator.port
        self.name = configurator.name
        self._auto_discover = configurator.auto_discover
        self._active = configurator.active
        self._poll_timer = configurator.poll_timer
        self._default_fade = configurator.default_fade
        self._default_query_channel = configurator.default_query_channel
        self._default_presets = configurator.default_presets
        self._merge_areas(configurator.area)
        self._temperature_panels = configurator.panels
        removed = self._drop_devices() if self._remove_device_func else []
        # now register the channels and presets
        for area in self._area:
            for channel in self._area[area][CONF_CHANNEL]:
                self.create_channel_if_new(area, channel)
            for preset in self._area[area][CONF_PRESET]:
                self.create_preset_if_new(area, preset)
        # and ask for the initial status of what is new, if needed
        self.request_area_states(known)
        # register the rooms (switches on presets 1/4)
        # all the devices should be created for channels and presets
        self.register_rooms()
        # register the time covers
        self.register_time_covers()
        # register the panel temperature sensors
        self.register_temperature_panels()
        # callback for all devices
        if removed:
            assert self._remove_device_func
            self._remove_device_func(removed)
        if self._waiting_devices:
            self._new_device_func(self._waiting_devices)
            self._waiting_devices = []
        self._replaced = {}
        self._configured = True
        # and tell about the ones that were there before and look different now
        new_states = self._visible_states()
        for device, old_state in old_states.items():
            if device in new_states and new_states[device] != old_state:
                self.update_device(device)
        return self._announce_changes(old_network)

    def _network_settings(self) -> dict[NetworkItem, Any]:
        """Return the settings of everything in the network."""
        result: dict[NetworkItem, Any] = {}
        for number, area in self.network.areas.items():
            config = self._area[number]
            result[area] = [
                config[conf] for conf in (CONF_NAME, CONF_FADE, CONF_QUERY_CHANNEL)
            ]
            for preset_number, preset in area.presets.items():
                settings = config[CONF_PRESET][preset_number]
                result[preset] = [
                    settings.get(conf) for conf in (CONF_NAME, CONF_FADE, CONF_LEVEL)
                ]
            for channel_number, channel in area.channels.items():
                settings = config[CONF_CHANNEL][channel_number]
                result[channel] = [settings[conf] for conf in (CONF_NAME, CONF_FADE)]
            if area.cover:
                result[area.cover] = [
                    self._poll_timer,
                    *(config[conf] for conf in COVER_SETTINGS),
                ]
        for key, panel in self.network.panels.items():
            settings = self._temperature_panels[key]
            result[panel] = [settings[conf] for conf in (CONF_NAME, CONF_STATE_TYPE)]
        return result

    def _announce_changes(self, old: dict[NetworkItem, Any]) -> NetworkChanges:
        """Tell the subscribers what changed in the network, and return it."""
        new = self._network_settings()
        changes = NetworkChanges(
            added=tuple(item for item in new if item not in old),
            updated=tuple(
                item for item in new if item in old and new[item] != old[item]
            ),
            removed=tuple(item for item in old if item not in new),
        )
        if changes:
            self.network.changed(changes)
        return changes

    def _merge_areas(self, configured: dict[int, Any]) -> None:
        """Set the areas to the configured ones plus what was found on the bus."""
        for area in self._configured_items:
            if area in configured:
                continue
            self._removed_areas[area] = self._area[area]
            # only the application's own areas need what it never got to see
            for items in self._discovered.get(area, {}).values():
                for item in [item for item in items if not items[item]]:
                    del items[item]
        self._configured_items = {
            area: {conf: set(area_config[conf]) for conf in (CONF_PRESET, CONF_CHANNEL)}
            for area, area_config in configured.items()
        }
        self._area = configured
        discovered = self._discovered
        self._discovered = {}
        for area, area_items in discovered.items():
            for conf, items in area_items.items():
                for item, auto_discovered in items.items():
                    if item not in self._configured_items.get(area, {}).get(conf, ()):
                        self._add_discovered(area, conf, item, auto_discovered)

    def _add_discovered(
        self, area: int, conf: str, item: int, auto_discovered: bool = False
    ) -> None:
        """Add a preset or channel that was found on the bus, with default settings.

        It is hidden without autodiscovery, and in an area with a template.
        """
        auto_discovered = auto_discovered or bool(self._auto_discover)
        self.ensure_area(area)
        area_config = self._area[area]
        hidden = CONF_TEMPLATE in area_config or not auto_discovered
        fade = area_config[CONF_FADE]
        if conf == CONF_PRESET:
            area_config[conf][item] = DynaliteConfig.configure_preset(
                item, self._default_presets.get(item, {}), fade, hidden
            )
        else:
            area_config[conf][item] = DynaliteConfig.configure_channel(
                item, {}, fade, hidden
            )
        self._discovered.setdefault(area, {CONF_PRESET: {}, CONF_CHANNEL: {}})
        self._discovered[area][conf][item] = auto_discovered

    def _find_again(self, area: int, conf: str, item: int) -> None:
        """Handle bus traffic for a device that is there already.

        It may have been removed from the configuration. Then it is found again,
        if autodiscovery would show it.
        """
        area_config = self._area.get(area, {})
        if (
            self._auto_discover
            and item not in area_config.get(conf, {})
            and CONF_TEMPLATE not in area_config
        ):
            self._add_discovered(area, conf, item)

    def _drop_devices(self) -> list[DynaliteBaseDevice]:
        """Drop the devices that have to go or be replaced, and return them.

        The new configuration has to be set already. Hidden devices are dropped
        too, but not returned, because the application does not know them.
        """
        dropped: list[DynaliteBaseDevice] = []
        for conf, table in (
            (CONF_CHANNEL, self._added_channels),
            (CONF_PRESET, self._added_presets),
        ):
            for area in list(table):
                items = self._area.get(area, {}).get(conf, {})
                for item, device in list(table[area].items()):
                    if item in items:
                        hidden = bool(items[item].get(CONF_HIDDEN_ENTITY))
                        category = items[item].get(CONF_CHANNEL_TYPE, device.category)
                        if (hidden, category.lower()) == (
                            device.hidden,
                            device.category,
                        ):
                            continue
                        self._replaced[device.unique_id] = device
                    del table[area][item]
                    dropped.append(device)
                if not table[area]:
                    del table[area]
        for template, templates in (
            (CONF_ROOM, self._added_room_switches),
            (CONF_TIME_COVER, self._added_time_covers),
        ):
            for area, device in list(templates.items()):
                area_config = self._area.get(area, {})
                same_template = area_config.get(CONF_TEMPLATE) == template
                if same_template and (
                    template == CONF_ROOM
                    or device.has_tilt == (area_config[CONF_TILT_TIME] != 0)
                ):
                    continue
                del templates[area]
                device.release_devices()
                if template == CONF_TIME_COVER and not same_template:
                    self._covers.pop(area).release()
                dropped.append(device)
        for key in set(self._added_temperature_panels) - set(self._temperature_panels):
            dropped.append(self._added_temperature_panels.pop(key))
        return [device for device in dropped if not device.hidden]

    def _visible_states(self) -> dict[DynaliteBaseDevice, tuple[Any, ...]]:
        """Return what an application sees of each device that it knows."""
        tables: list[dict[Any, Any]] = [
            *self._added_channels.values(),
            *self._added_presets.values(),
            self._added_room_switches,
            self._added_time_covers,
            self._added_temperature_panels,
        ]
        return {
            device: (
                device.available,
                device.name,
                device.area_name,
                device.get_master_area,
                getattr(device, "device_class", None),
                getattr(device, "is_on", None),
            )
            for table in tables
            for device in table.values()
            if not device.hidden
        }

    def _known_items(self) -> set[tuple[str, int, int]] | None:
        """Return what we already asked the state of, or saw on the bus since.

        An area is in there with its query channel, so that it is asked again
        when that changes. None means that we never asked for anything.
        """
        if self._active not in [ACTIVE_INIT, ACTIVE_ON]:
            return None
        known = {
            (CONF_AREA, area, self._area[area][CONF_QUERY_CHANNEL])
            for area in self._configured_items
        }
        for conf, table in (
            (CONF_PRESET, self._added_presets),
            (CONF_CHANNEL, self._added_channels),
        ):
            for area, devices in table.items():
                items = self._area.get(area, {}).get(conf, {})
                known.update((conf, area, item) for item in devices if item in items)
        return known

    def request_area_states(
        self, known: Collection[tuple[str, int, int]] | None = None
    ) -> None:
        """Ask for the preset and channel levels of every area, if active.

        With known, leave out the areas and channels that are in there.
        """
        if self._active not in [ACTIVE_INIT, ACTIVE_ON]:
            return
        for area, area_config in self._area.items():
            query_channel = area_config[CONF_QUERY_CHANNEL]
            if (
                known is None
                or (
                    area in self._configured_items
                    and (CONF_AREA, area, query_channel) not in known
                )
                or any(
                    (CONF_PRESET, area, preset) not in known
                    for preset in area_config[CONF_PRESET]
                )
            ):
                self.request_area_preset(area, query_channel)
            for channel in area_config[CONF_CHANNEL]:
                if known is None or (CONF_CHANNEL, area, channel) not in known:
                    self.request_channel_level(area, channel)

    def register_rooms(self) -> None:
        """Register the room switches from two normal presets each."""
        for area, area_config in self._area.items():
            if area_config.get(CONF_TEMPLATE, "") != CONF_ROOM:
                continue
            presets = self._added_presets[area]
            devices = {
                1: presets[area_config[CONF_ROOM_ON]],
                2: presets[area_config[CONF_ROOM_OFF]],
            }
            if area in self._added_room_switches:
                self._added_room_switches[area].set_devices(devices)
                continue
            new_device = DynaliteDualPresetSwitchDevice(area, self, False)
            new_device.set_devices(devices)
            self._added_room_switches[area] = new_device
            self.register_new_device(new_device)

    def register_time_covers(self) -> None:
        """Register the time covers from three presets and a channel each."""
        for area, area_config in self._area.items():
            if area_config.get(CONF_TEMPLATE, "") != CONF_TIME_COVER:
                continue
            presets = (
                area_config[CONF_OPEN_PRESET],
                area_config[CONF_CLOSE_PRESET],
                area_config[CONF_STOP_PRESET],
            )
            has_tilt = area_config[CONF_TILT_TIME] != 0
            if area not in self._covers:
                self._covers[area] = TimedCover(self.get_area(area), self)
            cover = self._covers[area]
            cover.configure(presets, self._poll_timer, has_tilt)
            devices = {
                num: self._added_presets[area][preset]
                for num, preset in enumerate(presets, 1)
            }
            if area_config[CONF_CHANNEL_COVER] != 0:
                devices[4] = self._added_channels[area][area_config[CONF_CHANNEL_COVER]]
            if area in self._added_time_covers:
                self._added_time_covers[area].set_devices(devices)
                continue
            device_class = (
                DynaliteTimeCoverWithTiltDevice if has_tilt else DynaliteTimeCoverDevice
            )
            new_device = device_class(area, self, cover, False)
            new_device.set_devices(devices)
            self._added_time_covers[area] = new_device
            self.register_new_device(new_device)

    def register_temperature_panels(self) -> None:
        """Register the panel temperature sensors and set which ones are polled."""
        for key, panel_config in self._temperature_panels.items():
            if key in self._added_temperature_panels:
                self._added_temperature_panels[key].set_state_type(
                    panel_config[CONF_STATE_TYPE]
                )
                continue
            device_code, box = key
            new_device = DynalitePanelTemperatureDevice(
                device_code, box, panel_config[CONF_STATE_TYPE], self
            )
            self._added_temperature_panels[key] = new_device
            self.register_new_device(new_device)
        self._temperature_poller.set_panels(self._polled_temperature_panels())

    def _polled_temperature_panels(self) -> list[DynalitePanelTemperatureDevice]:
        """Return the devices of the configured panels, in a stable order."""
        return [
            self._added_temperature_panels[key]
            for key in sorted(self._temperature_panels)
            if key in self._added_temperature_panels
        ]

    def forget_device(self, unique_id: str) -> bool:
        """Forget a device, so that it is created and announced again later.

        This is for an application that deleted the device on its side. The
        device is dropped from the library, and the next configure() that
        includes it, or autodiscovery, creates a new device object and passes
        it to new_device_func. Nothing is sent to the bus.

        Settings that the last configure() did not include, i.e. those of an
        area or item that is no longer configured, or that was found by
        autodiscovery, are forgotten with the device. So a later configure()
        does not bring it back, and bus traffic for it is handled like for any
        unknown device.

        A preset or channel that a room switch or time cover still uses is not
        forgotten; forget the room switch or time cover first.

        Return whether a device was forgotten.
        """
        old_network = self._network_settings()
        forgotten = self._forget_device(unique_id)
        if forgotten:
            self._announce_changes(old_network)
        return forgotten

    def _forget_device(self, unique_id: str) -> bool:
        """Forget a device, and return whether there was one to forget."""
        for conf, table in (
            (CONF_PRESET, self._added_presets),
            (CONF_CHANNEL, self._added_channels),
        ):
            for area, area_devices in table.items():
                for item, device in area_devices.items():
                    if device.unique_id == unique_id:
                        return self._forget_area_item(conf, table, area, item)
        for template, templates in (
            (CONF_ROOM, self._added_room_switches),
            (CONF_TIME_COVER, self._added_time_covers),
        ):
            for area, device in templates.items():
                if device.unique_id == unique_id:
                    del templates[area]
                    device.release_devices()
                    if template == CONF_TIME_COVER:
                        self._covers.pop(area).release()
                    return True
        for key, panel in self._added_temperature_panels.items():
            if panel.unique_id == unique_id:
                del self._added_temperature_panels[key]
                if key in self._temperature_panels:
                    self._temperature_poller.set_panels(
                        self._polled_temperature_panels()
                    )
                return True
        return False

    def _forget_area_item(
        self, conf: str, table: dict[int, Any], area: int, item: int
    ) -> bool:
        """Forget a preset or channel device, unless a template device uses it."""
        device = table[area][item]
        for templates in (self._added_room_switches, self._added_time_covers):
            template_device = templates.get(area)
            if template_device is not None and template_device.has_device(device):
                LOGGER.debug(
                    "Not forgetting %s - used by %s",
                    device.unique_id,
                    template_device.unique_id,
                )
                return False
        del table[area][item]
        if not table[area]:
            del table[area]
        if self._discovered.get(area, {}).get(conf, {}).pop(item, None) is not None:
            del self._area[area][conf][item]
            if not any(self._discovered[area].values()):
                del self._discovered[area]
                if area not in self._configured_items:
                    del self._area[area]
        return True

    def register_new_device(self, device: DynaliteBaseDevice) -> None:
        """Register a new device and group all the ones prior to CONFIGURED event together."""
        # after initial configuration, every new device gets sent on its own. The initial ones are bunched together
        if not device.hidden:
            if self._configured:
                self._new_device_func([device])
            else:  # send all the devices together when configured
                self._waiting_devices.append(device)

    def available(self, conf: str, area: int, item_num: int | str) -> bool:
        """Return whether a device on the bridge is available."""
        if not self.connected:
            return False
        if conf in [CONF_CHANNEL, CONF_PRESET]:
            return bool(self._area.get(area, {}).get(conf, {}).get(item_num, False))
        assert conf == CONF_TEMPLATE
        return self._area.get(area, {}).get(CONF_TEMPLATE, "") == item_num

    def update_device(self, device: DynaliteBaseDevice | None = None) -> None:
        """Update one or more devices."""
        if device and device.hidden:
            return
        self._update_device_func(device)

    def send_notification(self, notification: DynaliteNotification) -> None:
        """Update one or more devices."""
        self._notification_func(notification)

    def handle_event(self, event: DynetEvent) -> None:
        """Handle all events."""
        LOGGER.debug("handle_event - type=%s event=%s", event.event_type, event.data)
        if event.event_type == EVENT_CONNECTED:
            LOGGER.debug("Received CONNECTED message")
            self.connected = True
            if not self._resetting:
                assert self._loop
                self._temperature_poller.start(self._loop)
            self.update_device()
            if self._was_disconnected:
                # Things may have changed while we couldn't hear the bus
                self._was_disconnected = False
                self.request_area_states()
            self.network.connection_changed()
        elif event.event_type == EVENT_DISCONNECTED:
            LOGGER.debug("Received DISCONNECTED message")
            self.connected = False
            self._temperature_poller.stop()
            self._was_disconnected = True
            self.update_device()
            self.network.connection_changed()
        elif event.event_type == EVENT_PRESET:
            LOGGER.debug("Received PRESET message")
            assert event.data
            old_network = self._network_settings() if self._auto_discover else None
            self.handle_preset_selection(event)
            if old_network is not None:
                self._announce_changes(old_network)
            self.send_notification(
                DynaliteNotification(
                    NOTIFICATION_PRESET,
                    {
                        CONF_AREA: event.data[CONF_AREA],
                        CONF_PRESET: event.data[CONF_PRESET],
                    },
                )
            )
            self.network.preset_recalled(event.data[CONF_AREA], event.data[CONF_PRESET])
        elif event.event_type == EVENT_CHANNEL:
            LOGGER.debug("Received CHANNEL message")
            old_network = self._network_settings() if self._auto_discover else None
            self.handle_channel_change(event)
            if old_network is not None:
                self._announce_changes(old_network)
        elif event.event_type == EVENT_PHYSICAL_STATE:
            LOGGER.debug("Received PHYSICAL_STATE message")
            self.handle_physical_state(event)
        else:
            assert event.event_type == EVENT_PACKET
            assert event.data
            LOGGER.debug("Received PACKET message")
            self.send_notification(
                DynaliteNotification(
                    NOTIFICATION_PACKET, {NOTIFICATION_PACKET: event.data[EVENT_PACKET]}
                )
            )

    def ensure_area(self, area: int) -> None:
        """Configure a default area if it is not yet in config."""
        if area not in self._area:
            LOGGER.debug("adding area %s that is not in config", area)
            # consider adding default presets to new areas (XXX)
            self._area[area] = DynaliteConfig.configure_area(
                area, {}, self._default_fade, self._default_query_channel, {}, {}
            )

    def create_preset_if_new(self, area: int, preset: int) -> None:
        """Register a new preset."""
        LOGGER.debug("create_preset_if_new - area=%s preset=%s", area, preset)
        # if already configured, ignore
        if self._added_presets.get(area, {}).get(preset, False):
            self._find_again(area, CONF_PRESET, preset)
            return
        if preset not in self._area.get(area, {}).get(CONF_PRESET, {}):
            self._add_discovered(area, CONF_PRESET, preset)
        hidden = self._area[area][CONF_PRESET][preset].get(CONF_HIDDEN_ENTITY, False)
        new_device = DynalitePresetSwitchDevice(area, preset, self, hidden)
        old_device = self._replaced.pop(new_device.unique_id, None)
        new_device.set_level(1 if old_device and old_device.is_on else 0)
        self.register_new_device(new_device)
        if area not in self._added_presets:
            self._added_presets[area] = {}
        self._added_presets[area][preset] = new_device
        LOGGER.debug(
            "Creating Dynalite preset area=%s preset=%s hidden=%s", area, preset, hidden
        )

    def handle_preset_selection(self, event: DynetEvent) -> None:
        """Change the selected preset."""
        assert event.data
        LOGGER.debug("handle_preset_selection - event=%s", event.data)
        area = event.data[CONF_AREA]
        preset = event.data[CONF_PRESET]
        self.create_preset_if_new(area, preset)
        # Update all the preset devices
        for cur_preset_in_area in self._added_presets[area]:
            device = self._added_presets[area][cur_preset_in_area]
            if cur_preset_in_area == preset:
                device.set_level(1)
            else:
                device.set_level(0)
            self.update_device(device)
        self.get_area(area).preset_recalled(preset)
        # If active is set to full, query all channels in the area
        if self._active == ACTIVE_ON:
            for channel in self._area.get(area, {}).get(CONF_CHANNEL, {}):
                self.request_channel_level(area, channel)

    def create_channel_if_new(self, area: int, channel: int) -> None:
        """Register a new channel."""
        LOGGER.debug("create_channel_if_new - area=%s, channel=%s", area, channel)
        # if already configured, ignore
        if self._added_channels.get(area, {}).get(channel, False):
            self._find_again(area, CONF_CHANNEL, channel)
            return
        if channel not in self._area.get(area, {}).get(CONF_CHANNEL, {}):
            self._add_discovered(area, CONF_CHANNEL, channel)
        channel_config = self._area[area][CONF_CHANNEL][channel]
        LOGGER.debug("create_channel_if_new - channel_config=%s", channel_config)
        channel_type = channel_config.get(
            CONF_CHANNEL_TYPE, DEFAULT_CHANNEL_TYPE
        ).lower()
        hidden = channel_config.get(CONF_HIDDEN_ENTITY, False)
        if channel_type == "light":
            new_device: DynaliteChannelLightDevice | DynaliteChannelSwitchDevice = (
                DynaliteChannelLightDevice(area, channel, self, hidden)
            )
        elif channel_type == "switch":
            new_device = DynaliteChannelSwitchDevice(area, channel, self, hidden)
        else:
            LOGGER.info("unknown chnanel type %s - ignoring", channel_type)
            return
        old_device = self._replaced.pop(new_device.unique_id, None)
        if old_device:
            new_device.update_level(old_device.level, old_device.level)
        self.register_new_device(new_device)
        if area not in self._added_channels:
            self._added_channels[area] = {}
        self._added_channels[area][channel] = new_device
        LOGGER.debug("Creating Dynalite channel area=%s channel=%s", area, channel)

    def handle_channel_change(self, event: DynetEvent) -> None:
        """Change the level of a channel."""
        assert event.data
        LOGGER.debug("handle_channel_change - data=%s", event.data)
        area = event.data[CONF_AREA]
        channel = event.data.get(CONF_CHANNEL, None)
        if channel:
            self.create_channel_if_new(area, channel)
        action = event.data[CONF_ACTION]
        if action == CONF_ACTION_REPORT:
            actual_level = (255 - event.data[CONF_ACT_LEVEL]) / 254
            target_level = (255 - event.data[CONF_TRGT_LEVEL]) / 254
            assert channel
            self._update_channel(area, channel, actual_level, target_level)
        elif action == CONF_ACTION_CMD:
            target_level = (255 - event.data[CONF_TRGT_LEVEL]) / 254
            # when there is only a "set channel level" command, assume that this is both the actual and the target
            assert channel
            self._update_channel(area, channel, target_level, target_level)
        elif action == CONF_ACTION_STOP:
            if channel:
                channel_to_set = self._added_channels[area][channel]
                channel_to_set.stop_fade()
                self.update_device(channel_to_set)
            else:
                for channel in self._added_channels.get(area, {}):
                    channel_to_set = self._added_channels[area][channel]
                    channel_to_set.stop_fade()
                    self.update_device(channel_to_set)
        else:
            assert action == CONF_ACTION_PRESET
            preset_num = event.data[CONF_PRESET]
            area_preset = self._area.get(area, {}).get(CONF_PRESET, {})
            target_level = area_preset.get(preset_num, {}).get(CONF_LEVEL, -1)
            if target_level != -1:
                area_channels = self._added_channels.get(area, {})
                # without a channel, it is for all the channels in the area
                for cur_channel in [channel] if channel else area_channels:
                    self._update_channel(area, cur_channel, target_level, target_level)

    def _update_channel(
        self, area: int, channel: int, actual_level: float, target_level: float
    ) -> None:
        """Update the level of a channel, in its device and in the network."""
        device = self._added_channels[area][channel]
        device.update_level(actual_level, target_level)
        self.update_device(device)
        self.get_area(area).get_channel(channel).level_changed(actual_level)

    def handle_physical_state(self, event: DynetEvent) -> None:
        """Update a panel temperature from a physical state reply."""
        assert event.data
        key = (event.data[CONF_DEVICE_CODE], event.data[CONF_BOX])
        panel_config = self._temperature_panels.get(key)
        if (
            panel_config is None
            or panel_config[CONF_STATE_TYPE] != event.data[CONF_STATE_TYPE]
        ):
            return
        device = self._added_temperature_panels.get(key)
        if device is None:  # forgotten until the next configure()
            return
        temperature = decode_temperature(*event.data[CONF_STATE_VALUE])
        if temperature is None:
            LOGGER.debug("Invalid temperature reply - data=%s", event.data)
            return
        device.update_temperature(temperature)

    def add_timer_listener(self, callback_func: Callable[[], None]) -> None:
        """Add a listener to the timer and start if needed."""
        self._timer_callbacks.add(callback_func)
        if not self._timer_active:
            assert self._loop
            self._loop.call_later(self._poll_timer, self.timer_func)
            self._timer_active = True

    def remove_timer_listener(self, callback_func: Callable[[], None]) -> None:
        """Remove a listener from a timer."""
        self._timer_callbacks.discard(callback_func)

    def timer_func(self) -> None:
        """Call callbacks and either schedule timer or stop."""
        if self._timer_callbacks and not self._resetting:
            assert self._loop
            cur_callbacks = self._timer_callbacks.copy()
            for callback in cur_callbacks:
                callback()
            self._loop.call_later(self._poll_timer, self.timer_func)
        else:
            self._timer_active = False

    def set_channel_level(
        self, area: int, channel: int, level: float, fade: float
    ) -> None:
        """Set the level for a channel, always with its configured fade."""
        fade = self._settings(area)[CONF_CHANNEL][channel][CONF_FADE]
        self.fade_channel(area, channel, level, fade)

    def fade_channel(self, area: int, channel: int, level: float, fade: float) -> None:
        """Set the level for a channel with the given fade."""
        self._dynalite.set_channel_level(area, channel, level, fade)

    def select_preset(self, area: int, preset: int, fade: float) -> None:
        """Select a preset in an area."""
        self._dynalite.select_preset(area, preset, fade)

    def request_area_preset(self, area: int, query_channel: int | None) -> None:
        """Send a request to an area to report the preset."""
        if query_channel is None:
            if area in self._area:
                query_channel = self._area[area][CONF_QUERY_CHANNEL]
            else:
                query_channel = self._default_query_channel
        self._dynalite.request_area_preset(area, query_channel)

    def request_channel_level(self, area: int, channel: int) -> None:
        """Send a request to an area to report the preset."""
        self._dynalite.request_channel_level(area, channel)

    def request_physical_state(
        self, device_code: int, box: int, state_type: int
    ) -> None:
        """Send a request to a device to report a physical state."""
        self._dynalite.request_physical_state(device_code, box, state_type)

    def write_packet(self, packet: DynetPacket) -> None:
        """Send a raw Dynet packet to the gateway.

        The packet goes through the same internal write path as the library's
        own sends, so it is queued and throttled the same way. Like those sends,
        it never raises: a packet written before the connection is up, or while
        reconnecting, is queued and sent once connected; a packet written after
        async_reset goes to the closed connection and is dropped.
        """
        self._dynalite.write(packet)

    def get_area(self, area: int) -> Area:
        """Return the object for an area, always the same one."""
        if area not in self._areas:
            self._areas[area] = Area(area, self)
        return self._areas[area]

    def get_cover(self, area: int) -> TimedCover | None:
        """Return the timed cover of an area, if it is configured as one."""
        if self._area.get(area, {}).get(CONF_TEMPLATE) != CONF_TIME_COVER:
            return None
        return self._covers.get(area)

    def get_panel(self, device_code: int, box: int) -> Panel:
        """Return the object for a physical panel, always the same one."""
        key = (device_code, box)
        if key not in self._panels:
            self._panels[key] = Panel(device_code, box, self)
        return self._panels[key]

    def _item_numbers(self, area: int, conf: str) -> list[int]:
        """Return the configured and auto-discovered presets or channels."""
        discovered = self._discovered.get(area, {}).get(conf, {})
        return sorted(
            item
            for item in self._area.get(area, {}).get(conf, {})
            if discovered.get(item, True)
        )

    @property
    def area_numbers(self) -> list[int]:
        """Return the numbers of the areas that are configured or discovered."""
        return sorted(
            area
            for area in self._area
            if area in self._configured_items
            or self._item_numbers(area, CONF_PRESET)
            or self._item_numbers(area, CONF_CHANNEL)
        )

    @property
    def panel_keys(self) -> list[PanelKey]:
        """Return the device code and box of the configured panels."""
        return sorted(self._temperature_panels)

    def get_preset_numbers(self, area: int) -> list[int]:
        """Return the numbers of an area's configured or discovered presets."""
        return self._item_numbers(area, CONF_PRESET)

    def get_channel_numbers(self, area: int) -> list[int]:
        """Return the numbers of an area's configured or discovered channels."""
        return self._item_numbers(area, CONF_CHANNEL)

    @property
    def is_connected(self) -> bool:
        """Return whether there is a connection that is not being closed."""
        return self.connected and not self._resetting

    def check_connected(self) -> None:
        """Raise an error if a command could not be sent now."""
        if not self.is_connected:
            raise NotConnectedError("Not connected to the Dynalite gateway")

    def _settings(self, area: int) -> dict[str, Any]:
        """Return the settings of an area, or the last ones if it was removed."""
        return self._area.get(area) or self._removed_areas.get(area, {})

    def get_area_name(self, area: int) -> str:
        """Return the name of an area."""
        return self._settings(area).get(CONF_NAME, f"Area {area}")

    def get_channel_name(self, area: int, channel: int) -> str:
        """Return the name of a channel."""
        area_name = self.get_area_name(area)
        return f"{area_name} {self.get_channel_item_name(area, channel)}"

    def get_channel_item_name(self, area: int, channel: int) -> str:
        """Return the name of a channel, without its area."""
        channels = self._settings(area).get(CONF_CHANNEL, {})
        return channels.get(channel, {}).get(CONF_NAME, f"Channel {channel}")

    def get_channel_fade(self, area: int, channel: int) -> float:
        """Return the fade of a channel."""
        try:
            return self._settings(area)[CONF_CHANNEL][channel][CONF_FADE]
        except KeyError:
            return self._default_fade

    def get_preset_name(self, area: int, preset: int) -> str:
        """Return the name of a preset."""
        area_name = self.get_area_name(area)
        preset_name = self.get_preset_item_name(area, preset)
        if area_name == preset_name:
            return preset_name
        return f"{area_name} {preset_name}"

    def get_preset_item_name(self, area: int, preset: int) -> str:
        """Return the name of a preset, without its area."""
        presets = self._settings(area).get(CONF_PRESET, {})
        return presets.get(preset, {}).get(CONF_NAME, f"Preset {preset}")

    def get_preset_fade(self, area: int, preset: int) -> float:
        """Return the fade of a preset."""
        try:
            return self._settings(area)[CONF_PRESET][preset][CONF_FADE]
        except KeyError:
            return self._default_fade

    def get_multi_name(self, area: int) -> str:
        """Return the name of a multi-device."""
        return self.get_area_name(area)

    def get_device_class(self, area: int) -> str:
        """Return the class for a blind."""
        try:
            return self._settings(area)[CONF_DEVICE_CLASS]
        except KeyError:
            return DEFAULT_COVER_CLASS

    def get_cover_duration(self, area: int) -> float:
        """Return the class for a blind."""
        try:
            return self._settings(area)[CONF_DURATION]
        except KeyError:
            return 60

    def get_cover_tilt_duration(self, area: int) -> float:
        """Return the class for a blind."""
        try:
            return self._settings(area)[CONF_TILT_TIME]
        except KeyError:
            return 0

    def get_temperature_panel_name(self, device_code: int, box: int) -> str:
        """Return the name of a temperature panel."""
        panel_config = self._temperature_panels.get((device_code, box), {})
        return panel_config.get(CONF_NAME, f"Panel {box}")

    def temperature_panel_available(self, device_code: int, box: int) -> bool:
        """Return whether a temperature panel is configured and connected."""
        return self.connected and (device_code, box) in self._temperature_panels

    def get_master_area(self, area: int) -> str:
        """Get the master area when combining entities from different Dynet areas to the same area."""
        area_config = self._settings(area)
        master_area = self.get_area_name(area)
        if CONF_AREA_OVERRIDE in area_config:
            override_area = area_config[CONF_AREA_OVERRIDE]
            master_area = override_area if override_area.lower() != CONF_NONE else ""
        return master_area

    async def async_reset(self) -> None:
        """Reset the connections and timers."""
        self._resetting = True
        self._temperature_poller.stop()
        self.network.connection_changed()
        await self._dynalite.async_reset()
        while self._timer_active:
            await asyncio.sleep(0.1)
