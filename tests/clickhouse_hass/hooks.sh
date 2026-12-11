# shellcheck shell=bash
# shellcheck disable=SC2034 # variables are read by tests/addon_upgrade.sh
# Hooks for tests/addon_upgrade.sh: a MergeTree table must survive the upgrade.

READY_TIMEOUT=180

ch() { docker exec "${1}" clickhouse-client --query "${2}"; }

ready() { ch "${1}" 'SELECT 1'; }

write_data() {
    ch "${1}" 'CREATE TABLE IF NOT EXISTS default.upgrade_test (x UInt32) ENGINE = MergeTree ORDER BY x' \
        && ch "${1}" 'INSERT INTO default.upgrade_test VALUES (42)'
}

verify_data() {
    [[ "$(ch "${1}" 'SELECT sum(x) FROM default.upgrade_test')" == "42" ]]
}
