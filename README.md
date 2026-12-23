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
