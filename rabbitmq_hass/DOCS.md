# Home Assistant Add-on: RabbitMQ

[RabbitMQ](https://www.rabbitmq.com/) is a reliable messaging and streaming
broker supporting AMQP 0-9-1, AMQP 1.0, MQTT, STOMP and RabbitMQ Streams.

## Installation

1. Add the repository `https://github.com/pessom/hass-addons` in
   **Settings → Add-ons → Add-on Store → ⋮ → Repositories**.
2. Install the **RabbitMQ** add-on.
3. **Change the passwords** in the `users` option — the defaults are public.
4. Enable the plugins you need (e.g. `rabbitmq_management` for the web UI).
5. Start the add-on and check the **Log** tab.

## Configuration

| Option | Description |
|---|---|
| `log_level` | `debug`, `info`, `warning`, `error`, `critical` or `none`. |
| `plugins` | Plugins to enable, e.g. `rabbitmq_management` (web UI on port 15672), `rabbitmq_mqtt` (port 1883), `rabbitmq_stomp`, `rabbitmq_stream`, `rabbitmq_prometheus`. |
| `users` | Users created or updated on every start: `username`, `password` and `tags` (`administrator`, `management`, `policymaker`, `monitoring` or `none`). |

Users removed from the list are **not** deleted from RabbitMQ; remove them with
the management UI or `rabbitmqctl delete_user`.

## Ports

| Port | Description |
|---|---|
| 5672 | AMQP |
| 15672 | Management UI (`rabbitmq_management`) |
| 1883 | MQTT (`rabbitmq_mqtt`) |
| 5552 | Streams (`rabbitmq_stream`) |
| 61613 | STOMP (`rabbitmq_stomp`) |
| 15674 / 15675 | Web STOMP / Web MQTT |
| 15692 | Prometheus metrics (`rabbitmq_prometheus`) |
| 25672 | Erlang distribution, only needed for clustering and remote CLI tools. Disable it in the **Network** section if you do not need it. |

## Advanced configuration

On the first start the default `rabbitmq.conf`, `definitions.json` and
`conf.d/` are copied to `/data/config` and kept afterwards; only
`log.console.level` and `enabled_plugins` are managed by the add-on.

## Data and backups

Queues, messages, vhosts, users and the Erlang cookie are stored in
`/data/rabbitmq`. Everything survives restarts and updates and is part of
Home Assistant backups. The add-on is stopped while a backup is taken (cold
backup), so the node database in the backup is always consistent.

The RabbitMQ node name is derived from the add-on host name, which Home
Assistant keeps stable across updates. Restoring a backup on another Home
Assistant installation works as long as the add-on comes from the same
repository.

## Support

Please open an issue at <https://github.com/pessom/hass-addons/issues>.
