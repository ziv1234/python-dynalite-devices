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
