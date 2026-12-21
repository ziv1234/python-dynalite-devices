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
