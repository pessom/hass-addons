<!-- https://developers.home-assistant.io/docs/add-ons/presentation#keeping-a-changelog -->

## 4.2.7-ha2

- Backups are now taken with the add-on stopped (`backup: cold`), so the node database in a backup is always consistent
- Fix: `log_level` `critical` or `none`, or an empty `log_level`, made the add-on fail on startup
- Fix: port 25672 description (Erlang distribution, not epmd)
- Remove redundant `boot: auto` (it is the default)
- Add add-on documentation (`DOCS.md`) and option descriptions for the configuration UI

## 4.2.7-ha1

- Update RabbitMQ 4.2.6 → 4.2.7 — `4.2.6-r0` was removed from the Alpine 3.23 repository, so the image could not be built anymore
- Move the s6-overlay `user` bundle to `/etc/s6-overlay/user-bundles.d` — removes the "defining user bundles in /etc/s6-overlay/s6-rc.d is deprecated" warning on startup

## 4.2.6-ha1

- Update base image to amd64-base:3.23 (Alpine 3.23)
- Update RabbitMQ 3.13.7 → 4.2.6

## 3.13.7-ha1

- Versioning scheme changed to match bundled RabbitMQ version (3.13.7)
- Add startup/boot for automatic start with Home Assistant
- Fix: s6 type/up files missing newline
- Fix: rabbitmq/run and rabbitmq/finish not executable
- Fix: unreachable log line after exec in rabbitmq/run
- Fix: init script config copy logic broken for subsequent starts
- Fix: replace hardcoded sleep 15s with rabbitmqctl await_startup loop (60s timeout)
- Fix: log_level from HA config now applied to rabbitmq.conf
- Fix: log_level schema expanded (was only info|error)

## 0.0.1

- Run rabbitmq in a Home Assistant add-on
