# python-dynalite-devices
A library that uses pydynalite and creates devices

## Panel temperature sensors

Panels that measure temperature (e.g. Antumbra) can be read with the
`temperature` config key. Each configured panel becomes a device with
`category == "sensor"`, polled by the library:

```python
config = {
    "host": "10.0.0.200",
    "temperature": {
        "device_code": 0xFD,  # optional, default 0xFD (Antumbra)
        "state_type": 0x12,  # optional, default 0x12
        "panel": {
            "26": {"name": "Living room"},  # name is optional, default "Panel 26"
            "27": {"device_code": 0x80},  # per-panel override of the defaults
        },
    },
}
```

`panel` may also be a plain list of boxes, e.g. `[26, 27]`. Bytes may be given
as ints or as strings (`"253"`, `"0xFD"`).

Each device has `temperature` (°C as a float, or `None` before the first reply),
`available`, `name`, `unique_id` (`dynalite_device_<device code hex>_<box>_temperature`),
`box`, `device_code` and `state_type`. The library asks one panel at a time
(`5C <device_code> <box> B7 <state_type> 00 00 <chk>`), round-robin, at least 3
seconds between requests and each panel at most once a minute, while connected.
A panel becomes unavailable after 3 unanswered requests in a row, and available
again on its next valid reply. Changes are reported through `update_device_func`.

## What a device belongs to

Each device says what it belongs to, so an application can group and name
devices without parsing `unique_id` or `name`:

| Property | Value |
|---|---|
| `parent` | The `Area` or `Panel` (from `dynalite_devices_lib.network`) that the device belongs to |
| `item_name` | The name within the parent, such as `Channel 3` or `Temperature`. `None` for a room switch or time cover, which stands for its whole area |

An `Area` has a `number` and a `name`. A `Panel` is a physical panel, with a
`device_code`, `box` and `name`. Devices with the same parent share the same
object, and its name follows the configuration. `unique_id` and `name` are
unchanged.

## Areas, presets, channels, covers and panels

`DynaliteDevices.network` describes the Dynet network itself, instead of the
devices made from it. It uses the same connection and configuration, and is the
start of the API planned in
[#33](https://github.com/dynalite-community/python-dynalite-devices/issues/33):

```python
area = devices.network.areas[12]
area.presets[3].name  # "Dim"
area.current_preset  # Preset, or None if not known yet
await area.recall_preset(3)  # with the configured fade
await area.recall_preset(3, fade=2)  # in 2 seconds
unsubscribe = area.subscribe(on_change)  # when current_preset changes

channel = area.channels[3]
channel.level  # 0.0 to 1.0, or None if not known yet
await channel.set_level(0.5)  # with the configured fade
await channel.set_level(0.5, fade=2)  # in 2 seconds, up to 5.1
unsubscribe = channel.subscribe(on_change)  # when level changes

cover = area.cover  # TimedCover, or None if the area is not a time cover
cover.position  # 0.0 (closed) to 1.0, or None if not known yet
cover.tilt  # 0.0 to 1.0, or None without tilt
cover.motion  # Motion.OPENING, CLOSING or STOPPED
await cover.open()  # or close() or stop()
await cover.set_position(0.8)  # returns when it is there. Also set_tilt()
unsubscribe = cover.subscribe(on_change)  # when any of these change

panel = devices.network.panels[0xFD, 5]  # by device code and box
panel.temperature  # in degrees Celsius, or None if not known yet
panel.responding  # False after 3 unanswered requests in a row
unsubscribe = panel.subscribe(on_change)  # when either changes
```

`areas`, `presets` and `channels` hold what is configured or was discovered.
Unlike the devices, commands raise `NotConnectedError` when there is no connection
to the gateway, instead of queueing the command. Recalling a preset does not
change `level`: the levels in a preset are stored in the Dynalite devices, so they
are only known once a channel reports its level.

A cover does not report its position, so the library estimates it from how long
the cover moves. An application that keeps the position over a restart can give it
back with `cover.restore(position, tilt)`, which moves nothing.

`panels` holds the panels configured for panel temperatures, polled as described
above.

## Changing the configuration

Call `DynaliteDevices.configure()` again to apply a new configuration without
reconnecting. New devices go to `new_device_func`, and devices that look different
(a new name, for example) to `update_device_func`. With `active` set to `init` or
`on`, only new areas and channels are asked for their state.

Pass `remove_device_func` to also be told about devices that are gone:

```python
devices = DynaliteDevices(new, update, notify, remove_device_func=remove)
```

It gets a list of the devices that are no longer configured. A device that has to
be replaced, such as a channel that changes from a light to a switch, is in there
too. The new one, with the same `unique_id`, goes to `new_device_func` right after.

Without `remove_device_func`, those devices are kept. They are unavailable until
they are configured again, and never replaced.

Devices found by autodiscovery stay, even when it is turned off later, until they
are forgotten or the library is restarted.

### Typed configuration

`devices.network.configure()` takes a typed configuration, and says what changed:

```python
from dynalite_devices_lib.network_config import (
    AreaConfig,
    ChannelConfig,
    NetworkConfig,
)

config = NetworkConfig(
    areas={12: AreaConfig(name="Kids room", channels={3: ChannelConfig(name="Lamp")})},
)
changes = devices.network.configure(config)
changes.added  # the new areas, presets, channels, covers and panels
changes.updated  # the ones with other settings
changes.removed
```

It replaces what `DynaliteDevices.configure()` set, apart from the address and name
of the gateway. `devices.network.subscribe_changes(callback)` passes on the same
changes, and also what autodiscovery finds and what is forgotten.

### Following the whole network

```python
network = devices.network
network.connected  # whether there is a connection to the gateway
unsubscribe = network.subscribe_connection(on_connection)  # True or False
unsubscribe = network.subscribe_presets(on_preset)  # PresetRecalled(area=12, preset=3)
```

`subscribe_presets` passes on every preset that is recalled or reported, also when
the area was already at that preset or is not configured. To follow the current
preset of one area, use `area.subscribe`.

## Forgetting a device

`DynaliteDevices.forget_device(unique_id)` drops a device from the library, for
an application that deleted it on its side. The next `configure()` that still
includes it, or autodiscovery, creates a new device object and passes it to
`new_device_func` again. Nothing is sent to the bus. It returns whether a device
was forgotten.

Settings that the last `configure()` did not include (a removed area or
channel, or one found by autodiscovery) are forgotten with the device, so a
later `configure()` does not bring it back. A preset or channel that a room
switch or time cover still uses is not forgotten; forget the room switch or
time cover first.

## Releasing

Releases are published to [PyPI](https://pypi.org/project/dynalite-devices/)
by the `Release` workflow (`.github/workflows/release.yml`), using PyPI trusted
publishing, so no API token is stored anywhere. PyPI trusts this repository's
`release.yml` workflow running in the `pypi` environment. If you rename
either, update the trusted publisher on PyPI to match.

1. **Bump the version** in `dynalite_devices_lib/__version__.py`, in a pull
   request titled `Release X.Y.Z`. Merge it once CI passes.
2. **Publish a GitHub release** from `master`. The tag must be `v` followed by
   the exact version, for example `v0.1.53`:

   ```sh
   gh release create v0.1.53 --target master --title "0.1.53" --generate-notes
   ```

   The workflow checks that the tag matches the version, runs the tests,
   builds the sdist and wheel, publishes them to PyPI and attaches them to
   the GitHub release. If any step fails, nothing is published. Fix the
   problem, then delete the release and its tag and create them again.
3. **Check the result:** `pip install dynalite-devices==0.1.53` in a clean
   virtual environment.

PyPI never accepts the same version twice, so a broken release is fixed by
releasing a new version, not by replacing files.
