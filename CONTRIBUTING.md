# Contributing

Bug reports, ideas and pull requests are welcome. Questions are better asked in
[Discussions](https://github.com/pessom/hass-addons/discussions).

## Reporting a problem

Open an [issue](https://github.com/pessom/hass-addons/issues/new/choose) with the
add-on version, your architecture, the options (without passwords) and the log.
Security problems are reported privately, see [SECURITY.md](SECURITY.md).

## Changing an add-on

1. Create a branch from `main`.
2. Make the change. Every directory `*_hass` is a separate add-on; services are
   started by s6-overlay from `rootfs/etc/s6-overlay/s6-rc.d`.
3. Bump `version` in `config.yaml`. The scheme is `<application version>-ha<revision>`:
   raise the revision for changes of the add-on itself, start again from `ha1` when
   the application version changes.
4. Describe the change in `CHANGELOG.md` of the add-on for its users.
5. Update `DOCS.md` when the behaviour changes. New options also need a description
   in `translations/en.yaml`.
6. Open a pull request. It can be merged when the `CI passed` check is green.

Changes must not lose the data of existing installations: everything persistent is
in `/data` or in the mapped folders, and has to work after an update.

## Tests

Docker, git, jq and Python 3 with PyYAML (or yq) are required.

```bash
# Build the version from main, write data, update to your version, check the data
tests/addon_upgrade.sh <addon>

# Smoke tests of Postfix
tests/postfix_hass/run.sh

# Unit tests of SDR Scan
tests/sdr_scan_hass/run.sh
```

Steps specific to an add-on are in `tests/<addon>/hooks.sh`. CI also runs the Home
Assistant add-on linter and ShellCheck.

To try an add-on in Home Assistant, push your branch to a fork and add
`https://github.com/<user>/hass-addons#<branch>` to the add-on repositories.

## Adding an add-on

Copy the structure of an existing one, add it to the matrix in
`.github/workflows/addons.yaml` and to the table in `README.md`, and write
`tests/<addon>/hooks.sh`.

## License

Contributions are published under the [MIT License](LICENSE.md).
