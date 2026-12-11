<!-- https://developers.home-assistant.io/docs/add-ons/presentation#keeping-a-changelog -->

## 2.0.2-ha4

- Fix: s6 `up` file of `init-rtl-tcp` was missing the trailing newline required by s6-rc
- Remove redundant `boot: auto` (it is the default)
- Add add-on documentation (`DOCS.md`) and option descriptions for the configuration UI

## 2.0.2-ha3

- Move the s6-overlay `user` bundle to `/etc/s6-overlay/user-bundles.d` — removes the "defining user bundles in /etc/s6-overlay/s6-rc.d is deprecated" warning on startup

## 2.0.2-ha2

- Fix: devices field updated to new list-of-paths format (removes deprecated src:dst:mode format)

## 2.0.2-ha1

- Versioning scheme changed to match bundled rtl-sdr version (2.0.2)
- Update base image to amd64-base:3.23 (Alpine 3.23)

## 0.0.1

- Initial release: run rtl_tcp to expose RTL-SDR dongle over the network
