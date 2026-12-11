# Home Assistant Add-on: RTL-SDR TCP Server

Shares an RTL-SDR USB dongle connected to your Home Assistant host over the
network with [`rtl_tcp`](https://osmocom.org/projects/rtl-sdr/wiki), so SDR
clients such as SDR#, GQRX or SDR++ can use it remotely.

## Installation

1. Add the repository `https://github.com/pessom/hass-addons` in
   **Settings → Add-ons → Add-on Store → ⋮ → Repositories**.
2. Plug in the RTL-SDR dongle and install the **RTL-SDR TCP Server** add-on.
3. Start the add-on and connect your SDR client to
   `<home-assistant-ip>:1234` (source type *RTL-SDR TCP*).

## Configuration

| Option | `rtl_tcp` argument | Description |
|---|---|---|
| `port` | `-p` | Listening port inside the add-on (map it in the **Network** section). |
| `gain` | `-g` | Tuner gain in dB; empty or `0` means automatic gain. |
| `ppm` | `-P` | Frequency correction in ppm. |
| `device_index` | `-d` | Index or serial number of the dongle when several are connected. |
| `sample_rate` | `-s` | Sample rate in Hz, e.g. `2048000`. |
| `bias_t` | `-T` | Power an active antenna / LNA via the coax cable (RTL-SDR Blog v3/v4). |
| `direct_sampling` | `-D` | Direct sampling for HF reception below ~24 MHz. |

Options that are not set are not passed to `rtl_tcp`, so its own defaults apply.

## Troubleshooting

- **`No supported devices found`** — the dongle is not visible to the add-on.
  Re-plug it and restart the add-on; on the host the kernel DVB driver
  (`dvb_usb_rtl28xxu`) must not claim the device.
- Only one client can be connected to `rtl_tcp` at a time.

The add-on stores no data.

## Support

Please open an issue at <https://github.com/pessom/hass-addons/issues>.
