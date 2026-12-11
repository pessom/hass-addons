# shellcheck shell=bash
# shellcheck disable=SC2034 # variables are read by tests/addon_upgrade.sh
# Hooks for tests/addon_upgrade.sh: there is no RTL-SDR dongle in CI, so
# rtl_tcp exits right after start. The add-on is ready once the init script has
# built the arguments and the service tried to start rtl_tcp. It keeps no data.

READY_TIMEOUT=60
EXPECT_RUNNING=0

ready() { docker logs "${1}" 2>&1 | grep 'Starting rtl_tcp' > /dev/null; }
