# Home Assistant Add-on: ClickHouse

[ClickHouse](https://clickhouse.com/) is a fast column-oriented database. Use
it as long-term storage for sensor history, events and automations and query
it from Grafana, Superset or any SQL client.

## Installation

1. Add the repository `https://github.com/pessom/hass-addons` in
   **Settings → Add-ons → Add-on Store → ⋮ → Repositories**.
2. Install the **ClickHouse** add-on.
3. **Set a password** for the `default` user (`security.default_password`).
   Without it anyone in your network can access the database.
4. Start the add-on and check the **Log** tab.

## Connecting

| Interface | Port | Example |
|---|---|---|
| HTTP | 8124 | `curl 'http://homeassistant.local:8124/?query=SELECT%201' -u default:<password>` |
| Native TCP | 9000 | `clickhouse-client --host homeassistant.local --password <password>` |
| MySQL protocol | 9004 | enable with `mysql_port: 9004` |
| PostgreSQL protocol | 9005 | enable with `postgresql_port: 9005` |

## Configuration

| Option | Description |
|---|---|
| `http_port`, `tcp_port` | Ports of the HTTP and native interfaces. Leave empty to disable. |
| `mysql_port`, `postgresql_port` | Enable the MySQL / PostgreSQL compatible interfaces. |
| `logging.level` | `trace`, `debug`, `information`, `warning` or `error`. |
| `logging.log_queries` | Write every query to `system.query_log`. |
| `performance.*` | `max_connections`, `max_concurrent_queries`, `max_server_memory_usage` (bytes), `max_server_memory_usage_to_ram_ratio`, `background_pool_size`. |
| `security.default_password` | Password of the `default` user (stored as SHA-256). |
| `storage.max_table_size_to_drop`, `storage.max_partition_size_to_drop` | Protection against accidental `DROP` of large tables and partitions (bytes, `0` disables). |

### Advanced configuration

The add-on generates `config.d/hass.xml` from the options above on every start.
For anything else, put your own XML files into
`/data/config/clickhouse-server/config.d/` (server settings) or
`/data/config/clickhouse-server/users.d/` (users and profiles); they are kept
across restarts and updates.

`config.xml` and `users.xml` in that folder are replaced with the defaults of
the bundled ClickHouse version on every start, so they always match the
server. If one of them was changed before, the previous file is kept once as
`config.xml.legacy` / `users.xml.legacy`.

## Data and backups

| Path | Content |
|---|---|
| `/data/clickhouse/data` | Databases, tables, SQL-defined users and grants. |
| `/data/config` | Server and client configuration. |

All data lives in the add-on data folder, survives restarts and updates and is
part of Home Assistant backups. The add-on is stopped while a backup is taken
(cold backup), so the database files in the backup are always consistent.

## Support

Please open an issue at <https://github.com/pessom/hass-addons/issues>.
