# shellcheck shell=bash
# shellcheck disable=SC2034 # variables are read by tests/addon_upgrade.sh
# Hooks for tests/addon_upgrade.sh: there is no RTL-SDR dongle in CI, so the
# survey job must fail with a clear error, which stays in the run history. The
# edited jobs.yaml and the history must survive the upgrade.

READY_TIMEOUT=60

api() { docker exec "${1}" curl -fsS --max-time 10 -H 'X-Requested-With: sdr-scan' "${@:2}"; }

ready() { docker exec "${1}" /usr/local/bin/sdr-scan-healthcheck; }

survey_failed() {
    api "${1}" http://127.0.0.1:8099/api/runs \
        | jq -e 'any(.[]; .job == "fm_survey" and .status == "failed"
            and (.error | contains("No supported devices found")))' > /dev/null
}

write_data() {
    docker exec "${1}" sh -c \
        'printf "  - {name: upgrade_test, steps: [scan]}\n" >> /config/jobs.yaml' || return 1
    api "${1}" -X POST http://127.0.0.1:8099/api/reload > /dev/null || return 1
    api "${1}" -X POST http://127.0.0.1:8099/api/jobs/fm_survey/start > /dev/null || return 1
    for _ in $(seq 20); do
        survey_failed "${1}" && upload_own_database "${1}" && return 0
        sleep 1
    done
    return 1
}

# The database downloaded from the page is uploaded again: the next start uses it
upload_own_database() {
    # The previous version may not have this yet
    docker exec "${1}" test -f /opt/sdr-scan/sdrscan/transfer.py || return 0
    api "${1}" -o /tmp/moved.db http://127.0.0.1:8099/api/database \
        && api "${1}" --data-binary @/tmp/moved.db http://127.0.0.1:8099/api/database > /dev/null \
        && docker exec "${1}" touch /data/sdr-scan/expect-previous
}

verify_data() {
    if docker exec "${1}" test -f /data/sdr-scan/expect-previous; then
        docker exec "${1}" test -f /data/sdr-scan/previous.db || return 1
    fi
    survey_failed "${1}" \
        && api "${1}" http://127.0.0.1:8099/api/status \
        | jq -e '.config_error == null and any(.jobs[]; .name == "upgrade_test")' > /dev/null
}
