"""Support for the temperature sensors of Dynalite panels.

A panel is asked for its temperature with a DEVICE (0x5C) "Request Physical
State" packet and answers with a "Reply Physical State" packet:
- request: 5C <device_code> <box> B7 <state_type> 00 00 <chk>
- reply:   5C <device_code> <box> B8 <state_type> <whole> <hundredths> <chk>
Bit 7 of <whole> is the sign. Hundredths over 99 make the reply invalid.
"""

import asyncio
from typing import TYPE_CHECKING

from .const import (
    LOGGER,
    TEMPERATURE_MAX_MISSES,
    TEMPERATURE_MIN_REQUEST_GAP,
    TEMPERATURE_POLL_PERIOD,
)
from .dynalitebase import DynaliteBaseDevice
from .network import Panel

if TYPE_CHECKING:  # pragma: no cover
    from .dynalite_devices import DynaliteDevices


def decode_temperature(whole: int, hundredths: int) -> float | None:
    """Decode the two value bytes of a temperature reply, or None if invalid."""
    if hundredths > 99:
        return None
    value = round((whole & 0x7F) + hundredths / 100, 2)
    return -value if whole & 0x80 else value


class DynalitePanelTemperatureDevice(DynaliteBaseDevice):
    """Representation of the temperature sensor of a Dynalite panel."""

    def __init__(
        self,
        device_code: int,
        box: int,
        state_type: int,
        bridge: "DynaliteDevices",
    ) -> None:
        """Initialize the sensor. Panels have no area, so the area is 0."""
        self._device_code = device_code
        self._box = box
        self._state_type = state_type
        self._temperature: float | None = None
        self._awaiting_reply = False
        self._misses = 0
        self._responding = True
        super().__init__(0, bridge, False)

    @property
    def category(self) -> str:
        """Return the category of the entity: light, switch, cover, or sensor."""
        return "sensor"

    @property
    def device_class(self) -> str:
        """Return the class of the sensor."""
        return "temperature"

    @property
    def device_code(self) -> int:
        """Return the Dynet device code of the panel."""
        return self._device_code

    @property
    def box(self) -> int:
        """Return the box number of the panel."""
        return self._box

    @property
    def state_type(self) -> int:
        """Return the physical state type that holds the temperature."""
        return self._state_type

    @property
    def name(self) -> str:
        """Return the name of the panel."""
        return self._bridge.get_temperature_panel_name(self._device_code, self._box)

    @property
    def item_name(self) -> str:
        """Return what is measured, without the name of the panel."""
        return "Temperature"

    @property
    def parent(self) -> Panel:
        """Return the panel, as its temperature does not belong to an area."""
        return self._bridge.get_panel(self._device_code, self._box)

    @property
    def area_name(self) -> str:
        """Return the name of the panel, as a panel has no area."""
        return self.name

    @property
    def get_master_area(self) -> str:
        """Return no master area, as a panel has no area."""
        return ""

    @property
    def unique_id(self) -> str:
        """Return the ID of this device."""
        return f"dynalite_device_{self._device_code:02x}_{self._box}_temperature"

    @property
    def available(self) -> bool:
        """Return if the panel is configured, connected, and replying."""
        return self._responding and self._bridge.temperature_panel_available(
            self._device_code, self._box
        )

    @property
    def temperature(self) -> float | None:
        """Return the last temperature in degrees Celsius, or None if unknown."""
        return self._temperature

    def set_state_type(self, state_type: int) -> None:
        """Change the physical state type, e.g. after a reconfiguration."""
        self._state_type = state_type

    def init_level(self, level: float) -> None:
        """Initialize the temperature, e.g. from a restored state."""
        self._temperature = float(level)

    def request_temperature(self) -> None:
        """Send a temperature request to the panel."""
        self._awaiting_reply = True
        self._bridge.request_physical_state(
            self._device_code, self._box, self._state_type
        )

    def cancel_request(self) -> None:
        """Forget a request that was sent, without counting it as missed."""
        self._awaiting_reply = False

    def check_reply(self) -> None:
        """Count a miss if the last request was not answered."""
        if not self._awaiting_reply:
            return
        self._awaiting_reply = False
        self._misses += 1
        LOGGER.debug(
            "No temperature from panel %s (%s in a row)", self.unique_id, self._misses
        )
        if self._misses >= TEMPERATURE_MAX_MISSES and self._responding:
            self._responding = False
            self._bridge.update_device(self)
            self.parent.stopped_responding()

    def update_temperature(self, temperature: float) -> None:
        """Handle a valid temperature reply."""
        self._awaiting_reply = False
        self._misses = 0
        changed = not self._responding or temperature != self._temperature
        self._responding = True
        self._temperature = temperature
        if changed:
            self._bridge.update_device(self)
        self.parent.temperature_reported(temperature)


class DynalitePanelTemperaturePoller:
    """Poll the panels for their temperature, one request at a time.

    Panels are asked round-robin, with at least TEMPERATURE_MIN_REQUEST_GAP
    between any two requests and each panel at most once per
    TEMPERATURE_POLL_PERIOD. With many panels the cycle stretches.
    """

    def __init__(self) -> None:
        """Initialize the poller."""
        self._panels: list[DynalitePanelTemperatureDevice] = []
        self._next_index = 0
        self._pending: DynalitePanelTemperatureDevice | None = None
        self._last_request: float | None = None
        self._last_panel_request: dict[str, float] = {}
        self._loop: asyncio.AbstractEventLoop | None = None
        self._handle: asyncio.TimerHandle | None = None

    @property
    def running(self) -> bool:
        """Return whether the poller is started."""
        return self._loop is not None

    @property
    def interval(self) -> float:
        """Return the time between two requests."""
        if not self._panels:
            return TEMPERATURE_POLL_PERIOD
        return max(
            TEMPERATURE_MIN_REQUEST_GAP, TEMPERATURE_POLL_PERIOD / len(self._panels)
        )

    def set_panels(self, panels: list[DynalitePanelTemperatureDevice]) -> None:
        """Set the panels to poll, and reschedule if running."""
        self._panels = list(panels)
        if self._panels:
            self._next_index %= len(self._panels)
        else:
            self._next_index = 0
        if self._loop is not None:
            loop = self._loop
            self.stop()
            self.start(loop)

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        """Start polling. Does nothing if already started."""
        if self._loop is not None:
            return
        self._loop = loop
        self._schedule(0)

    def stop(self) -> None:
        """Stop polling. A request without a reply yet is not counted as missed."""
        if self._handle is not None:
            self._handle.cancel()
            self._handle = None
        if self._pending is not None:
            self._pending.cancel_request()
            self._pending = None
        self._loop = None

    def _schedule(self, delay: float) -> None:
        """Schedule the next poll, keeping the gap from the last request."""
        assert self._loop
        if not self._panels:
            return
        if self._last_request is not None:
            delay = max(
                delay,
                self._last_request + TEMPERATURE_MIN_REQUEST_GAP - self._loop.time(),
            )
        self._handle = self._loop.call_later(max(delay, 0), self._poll)

    def _poll(self) -> None:
        """Check the previous request and send the next one."""
        assert self._loop
        self._handle = None
        if self._pending is not None:
            self._pending.check_reply()
            self._pending = None
        # only scheduled with panels - set_panels reschedules when they change
        now = self._loop.time()
        device = self._panels[self._next_index]
        last_device_request = self._last_panel_request.get(device.unique_id)
        if (
            last_device_request is not None
            and now < last_device_request + TEMPERATURE_POLL_PERIOD
        ):
            # Only after a reconfiguration: wait until the panel is due
            self._schedule(last_device_request + TEMPERATURE_POLL_PERIOD - now)
            return
        self._next_index = (self._next_index + 1) % len(self._panels)
        self._pending = device
        self._last_request = now
        self._last_panel_request[device.unique_id] = now
        device.request_temperature()
        self._schedule(self.interval)
