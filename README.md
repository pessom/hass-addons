# Home Assistant Addons by pessom

[![Add-ons](https://github.com/pessom/hass-addons/actions/workflows/addons.yaml/badge.svg?branch=main)](https://github.com/pessom/hass-addons/actions/workflows/addons.yaml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE.md)

| Add-on | What it does | Architectures |
|---|---|---|
| [ClickHouse](#clickhouse) | Column-oriented database for sensor history | amd64 |
| [Liquidsoap](#liquidsoap) | Your own internet radio station | aarch64, amd64 |
| [Postfix](#postfix) | SMTP server and relay | aarch64, amd64 |
| [RabbitMQ](#rabbitmq) | Message broker | amd64 |
| [RTL-SDR TCP Server](#rtl-sdr-tcp-server) | An RTL-SDR dongle over the network | amd64 |
| [SDR Scan](#sdr-scan) | History of songs and texts from FM radio (RDS) | aarch64, amd64 |

## Installation

Add this repository to Home Assistant:

```
https://github.com/pessom/hass-addons
```

Navigate to **Settings → Add-ons → Add-on Store → ⋮ → Repositories**, paste the URL and click Add.

Every add-on has full documentation in its **Documentation** tab and option descriptions in the configuration UI. All add-on data is kept in the add-on data folder: it survives restarts and updates and is included in Home Assistant backups.

---

## Addons

### ClickHouse

High-performance column-oriented DBMS for storing and analyzing Home Assistant sensor history, events and automations.

**Supported architectures:** amd64

**Ports:**
| Port | Protocol | Description |
|------|----------|-------------|
| 8124 | HTTP | ClickHouse HTTP interface |
| 9000 | TCP | ClickHouse native protocol |
| 9004 | TCP | MySQL protocol (optional) |
| 9005 | TCP | PostgreSQL protocol (optional) |

**Key configuration options:**
- `http_port` / `tcp_port` / `mysql_port` / `postgresql_port` — configurable, optional ports
- `logging.level` — log level (trace/debug/information/warning/error)
- `logging.log_queries` — log all queries
- `performance.max_server_memory_usage` — RAM limit in bytes
- `performance.max_concurrent_queries` — max parallel queries
- `security.default_password` — password for the `default` user (stored as SHA256)
- `storage.max_table_size_to_drop` — protection against accidental DROP of large tables

Data is persisted in `/data/clickhouse/` and survives addon restarts and updates.

---

### Liquidsoap

Your own internet radio station: Liquidsoap automation streamed by Icecast. Plays music from the Home Assistant media folder with crossfade, loudness normalization, a schedule of playlists, jingles and live DJ takeover, and offers an HTTP API to control it from Home Assistant.

**Supported architectures:** aarch64, amd64

**Ports:**
| Port | Protocol | Description |
|------|----------|-------------|
| 8000 | HTTP | Icecast: streams (`/radio.mp3`, optional `/radio.aac`, `/radio.opus`), status page and web admin |
| 8005 | HTTP | Live input for DJ software (mount `/live`) |
| 8010 | HTTP | Control API: now playing, skip, queue, switch playlist |

**Key configuration options:**
- `music_folder` — folder with the main playlist: relative to `/media` (default `radio/music`) or an absolute path in `/media`, `/share` or the add-on config folder `/config`
- `playlist_mode` / `crossfade` / `normalize` — playback
- `schedule` — playlists by time of day and day of week
- `jingles` — a jingle every N tracks
- `live` — live DJ input
- `streams` — MP3 bitrate, optional AAC and Opus streams
- `custom_script` — run your own `radio.liq`

Passwords and the API token are generated on first start (shown in the log) and kept in the add-on data. See [`liquidsoap_hass/DOCS.md`](liquidsoap_hass/DOCS.md) for the full documentation and Home Assistant examples.

---

### Postfix

Full-featured SMTP server with support for relay, TLS and SASL authentication.

**Supported architectures:** aarch64, amd64

**Ports:**
| Port | Protocol | Description |
|------|----------|-------------|
| 25 | TCP | SMTP |
| 587 | TCP | SMTP Submission (optional) |
| 465 | TCP | SMTPS (optional) |

**Key configuration options:**
- `general.hostname` / `general.domain` / `general.origin` — server identity
- `network.relayhost` — upstream SMTP relay (e.g. `[smtp.gmail.com]:587`)
- `network.mynetworks` — trusted networks allowed to relay
- `tls.smtpd_level` / `tls.smtp_level` — TLS security level (none/may/encrypt)
- TLS certificates default to `/ssl/fullchain.pem` and `/ssl/privkey.pem` (shared HA SSL)
- `sasl.smtp_enabled` — SASL auth for outbound relay
- `sasl.smtpd_enabled` — SASL auth for inbound connections
- `ports.submission_enabled` / `ports.smtps_enabled` — enable ports 587/465

Mail aliases are stored in `/config/postfix/aliases` (editable via File Editor addon). A default file is created on first start.

Lookup tables must use `lmdb:` (or `texthash:`, `pcre:`, `regexp:`) — Berkeley DB `hash:`/`btree:` is not available since `3.11.8-ha1`. See [`postfix_hass/DOCS.md`](postfix_hass/DOCS.md) for the full documentation.

---

### RabbitMQ

Reliable and mature messaging and streaming broker.

**Supported architectures:** amd64

**Ports:**
| Port | Protocol | Description |
|------|----------|-------------|
| 5672 | TCP | AMQP (main protocol) |
| 15672 | TCP | Management UI (requires rabbitmq_management plugin) |
| 1883 | TCP | MQTT (requires rabbitmq_mqtt plugin) |
| 5552 | TCP | Stream (requires rabbitmq_stream plugin) |
| 15674 | TCP | Web STOMP (requires rabbitmq_web_stomp plugin) |
| 15675 | TCP | Web MQTT (requires rabbitmq_web_mqtt plugin) |
| 15692 | TCP | Prometheus metrics (requires rabbitmq_prometheus plugin) |
| 25672 | TCP | Erlang distribution / clustering |
| 61613 | TCP | STOMP (requires rabbitmq_stomp plugin) |

**Key configuration options:**
- `log_level` — log level (debug/info/warning/error/critical/none)
- `plugins` — enable/disable individual RabbitMQ plugins (management, mqtt, stomp, stream, prometheus, etc.)
- `users` — list of users with username, password and tags (administrator/management/monitoring/none)

Users are created or updated on every addon start. Data is persisted in `/data/rabbitmq/`.

---

### RTL-SDR TCP Server

Exposes a physically connected RTL-SDR dongle over the network via `rtl_tcp`, allowing SDR clients (SDR#, GQRX, SDR++) to connect remotely.

**Supported architectures:** amd64

**Ports:**
| Port | Protocol | Description |
|------|----------|-------------|
| 1234 | TCP | rtl_tcp server (configurable) |

**Key configuration options:**
- `port` — listening port (default: 1234)
- `gain` — tuner gain in dB (0 = AGC auto)
- `ppm` — frequency correction in PPM
- `device_index` — device index or serial number (useful when multiple dongles connected)
- `sample_rate` — sample rate in Hz (e.g. 2048000)
- `bias_t` — enable Bias-T power on antenna port (rtl-sdr.com v3/v4)
- `direct_sampling` — enable direct HF sampling (reception below 24 MHz)

Unset optional parameters are not passed to `rtl_tcp` — the application uses its own defaults.

Connect your SDR client to `<home-assistant-ip>:1234`.

---

### SDR Scan

Listens to FM radio with an RTL-SDR dongle (developed with RTL-SDR Blog V4) and keeps a history of station names, radio texts and songs received over RDS. Works offline.

![Songs received by SDR Scan](docs/images/sdr-scan-songs.png)

- Scans the FM band, receives all stations within 2 MHz at the same time
- Own RDS decoder in Rust for weak stations
- Songs with the number of plays, search and CSV download
- Jobs in a YAML file: schedule, priorities, permanent listening

**Supported architectures:** aarch64, amd64

**Key configuration options:**
- `device` — device index or serial number
- `gain` — tuner gain in dB, `auto`, or `best` to measure it for every station
- `receiver` — `wideband` or `classic` (one station at a time)
- `history_days` — how long the history is kept; songs are kept without a limit

The page is in Russian and available in the Home Assistant sidebar (ingress). The dongle can be used by one program at a time: stop RTL-SDR TCP Server first. See [`sdr_scan_hass/DOCS.md`](sdr_scan_hass/DOCS.md) for the documentation and [`sdr_scan_hass/DEVELOPMENT.md`](sdr_scan_hass/DEVELOPMENT.md) for how it works inside.

---

## Contributing

Report problems in [Issues](https://github.com/pessom/hass-addons/issues) and ask questions in [Discussions](https://github.com/pessom/hass-addons/discussions). [CONTRIBUTING.md](CONTRIBUTING.md) describes how to change and test an add-on, [SECURITY.md](SECURITY.md) how to report a vulnerability.

## License

[MIT](LICENSE.md). The bundled applications have their own licenses.
