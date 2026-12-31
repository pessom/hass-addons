# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repo is

A Home Assistant add-on repository. Each subdirectory is a standalone add-on that can be installed via the HA add-on store by adding `https://github.com/pessom/hass-addons` as a custom repository.

## Add-ons

| Directory | Description | Supported arch |
|---|---|---|
| `clickhouse_hass` | ClickHouse DBMS for storing HA sensor/event history | amd64 only |
| `liquidsoap_hass` | Internet radio: Liquidsoap automation + Icecast streaming | aarch64, amd64 |
| `postfix_hass` | Postfix SMTP server with TLS and SASL support | aarch64, amd64 |
| `rabbitmq_hass` | RabbitMQ messaging broker | amd64 only |
| `rtlsdr_hass` | RTL-SDR dongle exposed via rtl_tcp | amd64 only |
| `sdr_scan_hass` | Scheduled FM scanning and RDS reception on an RTL-SDR dongle | aarch64, amd64 |

## Versioning

Version scheme: `<bundled_app_version>-ha<revision>`. Examples: `3.8.13-ha1`, `25.1.2.3-ha4`.

- Bump revision (`-ha1` → `-ha2`) for addon-only changes (scripts, config)
- Reset revision to `-ha1` when bundled app version changes
- **Always bump version** in `config.yaml` and add entry to `CHANGELOG.md` with every change

## Add-on structure

Each add-on follows the same layout:

```
<addon>/
  config.yaml       # HA metadata: slug, version, ports, options schema
  build.yaml        # Base images per arch (ghcr.io/home-assistant/<arch>-base:3.19)
  Dockerfile        # Builds on top of BUILD_FROM base image; copies rootfs/
  CHANGELOG.md
  rootfs/           # Overlaid onto the container filesystem
    etc/
      s6-overlay/   # s6-overlay v3 service supervision
        s6-rc.d/
          init-<svc>/   # oneshot: runs once on startup, sets up config/dirs
          <svc>/        # longrun: runs the daemon itself
        user-bundles.d/
          user/contents.d/  # empty files named after services started at boot
```

### s6-overlay service pattern

Every add-on uses two s6 services chained via `dependencies.d/`:

1. **`init-<svc>`** (oneshot) — reads `bashio::config` values, creates data dirs, generates config files. Data is always persisted under `/data/` (survives container restarts).
2. **`<svc>`** (longrun) — starts the actual daemon in foreground via `exec`. The `finish` script halts the container on non-zero exit.

Scripts use `#!/command/with-contenv bashio` and the `bashio::` helper library for config access and logging.

**Critical s6 requirements:**
- `type` and `up` files must end with a newline (`\n`)
- `run` and `finish` scripts must be executable (`chmod +x`)
- Always use `exec` before the daemon command in longrun `run` scripts
- `init: false` must be set in `config.yaml` for s6-overlay v3
- Services are added to the `user` bundle in `/etc/s6-overlay/user-bundles.d/user/contents.d/` — defining the bundle in `s6-rc.d/user` is deprecated

### Optional config parameters

Parameters that should not be passed to the app when unset use `?` suffix in schema:

```yaml
schema:
  gain: float?   # not passed to app if empty
```

In init scripts, check with `bashio::config.has_value` before using:

```bash
if bashio::config.has_value 'gain'; then
    ARGS="${ARGS} -g $(bashio::config 'gain')"
fi
```

### First-run file provisioning pattern

For user-editable config files (e.g. postfix aliases):
- Ship a default file in `rootfs/etc/<app>/`
- On first start: if file absent in `/config/<app>/` → copy from image
- On every start: always use the file from `/config/<app>/`

## Building / testing

CI (`.github/workflows/addons.yaml`; its `CI passed` job is the check required to merge into `main`, so every new job must be in its `needs`) runs for every add-on: the HA add-on linter, ShellCheck, s6 file checks and `tests/addon_upgrade.sh`, which builds the previous version from `main`, writes test data, upgrades to the current version on the same `/data` and verifies the data (add-on specific steps in `tests/<addon>/hooks.sh`). Run it locally with `tests/addon_upgrade.sh <addon>` (requires Docker).

There is no local build toolchain. Add-ons are built by Home Assistant CI when pushed to GitHub. To test locally:

```bash
docker build \
  --build-arg BUILD_FROM=ghcr.io/home-assistant/amd64-base:3.19 \
  -t local/<addon>:test \
  ./<addon>
```

`sdr_scan_hass` is an own Python application (`rootfs/opt/sdr-scan`) with a wideband demodulator and an RDS decoder in Rust (`sdr-core`); its tests run inside the built image: `tests/sdr_scan_hass/run.sh`.

## Key conventions

- **`startup: services`** — required for all addons; do not set `boot: auto` (it is the default and the HA add-on linter rejects it)
- **`backup: cold`** — required for add-ons that keep a database in `/data` (clickhouse, rabbitmq, sdr_scan), so backups are consistent
- **Base images** are Alpine (`<arch>-base`), except `sdr_scan_hass` (`<arch>-base-debian:trixie`, for its Rust toolchain and Python packages) and `liquidsoap_hass`: Liquidsoap is not packaged for Alpine, so it uses `<arch>-base-debian:trixie` with the official Liquidsoap `.deb` and Icecast from `trixie-backports`
- **Ownership of persistent files** must be set by user name (`chown postfix:postfix`), never by numeric id — Alpine assigns system uids dynamically
- **Add-on files**: every add-on has `DOCS.md` and `translations/en.yaml` (keys must match the `schema`)
- **Health checks** use the Docker `HEALTHCHECK` directive in the `Dockerfile`; the `watchdog` option in `config.yaml` is obsolete and rejected by the linter
- **`usb: true`** — required for addons accessing USB devices (rtlsdr_hass, sdr_scan_hass)
- **Port descriptions** use title case: `"HTTP port"`, `"TCP (native) port"`, not `"http port"`
- **ClickHouse config** is regenerated from scratch on every start into `config.d/hass.xml` — never use `xmlstarlet -s` (causes duplicates on restart)
- **Postfix config** is generated from `main.cf.tmpl` and `master.cf.tmpl` on every start
- **TLS certificates** default to `/ssl/fullchain.pem` and `/ssl/privkey.pem` (HA shared SSL via `map: ssl`)
- **SASL credentials** for postfix written to `/share/postfix/sasl_passwd` (via `map: share`)
- **Mail aliases** stored in `/config/postfix/aliases` (via `map: config`), editable via File Editor addon
