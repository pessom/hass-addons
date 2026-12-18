# Home Assistant Addons by pessom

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

### myMPD

Internet radio with a full web interface: MPD plays the music library, myMPD manages library, playlists, smart playlists, queue, jukebox and timers from the Home Assistant sidebar (ingress), and Icecast streams it. A live DJ takes over the public stream and the listeners return to the playlist automatically.

**Supported architectures:** aarch64, amd64

**Ports:**
| Port | Protocol | Description |
|------|----------|-------------|
| 8100 | HTTP | Icecast: streams (`/radio.mp3`, optional `/radio.opus`), live DJ input (mount `/radio.mp3`), status page and web admin |
| 6600 | TCP | MPD protocol (optional, disabled by default; Home Assistant reaches it without the port) |
| 8099 | HTTP | myMPD without Home Assistant login (optional, disabled by default) |

**Key configuration options:**
- `music_folder` — music library: relative to `/media` (default `radio/music`) or an absolute path in `/media`, `/share` or the add-on config folder `/config`
- `replaygain` — loudness from ReplayGain tags
- `streams` — MP3 bitrate, optional Opus stream
- `live` — live DJ on the public mount
- `mpd_password` — for the Home Assistant MPD integration and MPD clients

The library is scanned and playback starts (jukebox mode) on the first start. Database, playlists, queue and myMPD settings are kept in the add-on data. See [`mympd_hass/DOCS.md`](mympd_hass/DOCS.md).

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

## License

MIT License
