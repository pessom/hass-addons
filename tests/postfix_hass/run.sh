#!/usr/bin/env bash
# ==============================================================================
# Smoke tests for the postfix_hass add-on.
#
# Builds the add-on image and starts it the way the Supervisor does (s6-overlay
# /init, /data, /ssl, /share and /config mounted, options served by a mocked
# Supervisor API, see tests/mock_supervisor.py) for every scenario in
# tests/postfix_hass/scenarios/, then checks that:
#   - the generated configuration passes `postfix check`;
#   - no Berkeley DB (hash:/btree:) table is referenced;
#   - SMTP answers on port 25 and accepts a message into the queue;
#   - the Docker health check reports the container as healthy;
#   - scenario specific features work (TLS, submission, SMTPS, SASL, lmdb maps).
#
# Usage: tests/postfix_hass/run.sh [scenario...]
# Environment:
#   ARCH        build.yaml architecture to use (default: amd64)
#   IMAGE       image tag (default: local/postfix_hass:test)
#   SKIP_BUILD  set to 1 to reuse an already built IMAGE
#   MOCK_IMAGE  image used to run mock_supervisor.py (default: python:3-alpine)
# Requirements: docker, python3, openssl
# ==============================================================================
set -euo pipefail

ROOT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
ADDON_DIR="${ROOT_DIR}/postfix_hass"
TEST_DIR="${ROOT_DIR}/tests/postfix_hass"
ARCH="${ARCH:-amd64}"
IMAGE="${IMAGE:-local/postfix_hass:test}"
MOCK_IMAGE="${MOCK_IMAGE:-python:3-alpine}"

CONTAINER=""
MOCK=""
NETWORK=""
WORK_DIR=""
FAILED=0

log() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
pass() { printf '\033[0;32m  ok\033[0m   %s\n' "$*"; }
fail() {
    printf '\033[0;31m  FAIL\033[0m %s\n' "$*"
    FAILED=1
}

cleanup() {
    if [[ -n "${CONTAINER}" ]]; then
        docker rm -f "${CONTAINER}" > /dev/null 2>&1 || true
        CONTAINER=""
    fi
    if [[ -n "${MOCK}" ]]; then
        docker rm -f "${MOCK}" > /dev/null 2>&1 || true
        MOCK=""
    fi
    if [[ -n "${NETWORK}" ]]; then
        docker network rm "${NETWORK}" > /dev/null 2>&1 || true
        NETWORK=""
    fi
    if [[ -n "${WORK_DIR}" ]]; then
        # Files in the work dir are created by root inside the container
        docker run --rm --entrypoint /bin/sh -v "${WORK_DIR}:/work" "${IMAGE}" \
            -c 'rm -rf /work/*' > /dev/null 2>&1 || true
        rm -rf "${WORK_DIR}"
        WORK_DIR=""
    fi
}
trap cleanup EXIT

# smtp_check <port> <plain|starttls|smtps> <recipient or ->
smtp_check() {
    python3 - "$@" << 'PYTHON'
import smtplib
import ssl
import sys

port, mode, rcpt = int(sys.argv[1]), sys.argv[2], sys.argv[3]
ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE

if mode == "smtps":
    smtp = smtplib.SMTP_SSL("127.0.0.1", port, context=ctx, timeout=15)
else:
    smtp = smtplib.SMTP("127.0.0.1", port, timeout=15)

code, _ = smtp.ehlo("smoke.test")
assert code == 250, f"EHLO failed: {code}"
if mode == "starttls":
    assert smtp.has_extn("starttls"), "STARTTLS is not offered"
    smtp.starttls(context=ctx)
    code, _ = smtp.ehlo("smoke.test")
    assert code == 250, f"EHLO after STARTTLS failed: {code}"
if rcpt != "-":
    refused = smtp.sendmail(
        "smoke@example.test", [rcpt], "Subject: smoke test\r\n\r\nhello\r\n"
    )
    assert not refused, f"recipient refused: {refused}"
smtp.quit()
PYTHON
}

host_port() {
    docker port "${CONTAINER}" "${1}/tcp" | head -n1 | awk -F: '{print $NF}'
}

# wait_for_log <regex> [timeout seconds]
wait_for_log() {
    local timeout="${2:-30}"
    for _ in $(seq "${timeout}"); do
        # grep without -q: an early exit would SIGPIPE docker logs under pipefail
        if docker logs "${CONTAINER}" 2>&1 | grep -E -- "${1}" > /dev/null; then
            return 0
        fi
        sleep 1
    done
    return 1
}

# wait_for_healthy [timeout seconds]
wait_for_healthy() {
    local status
    for _ in $(seq "${1:-90}"); do
        status=$(docker inspect -f '{{.State.Health.Status}}' "${CONTAINER}")
        case "${status}" in
            healthy) return 0 ;;
            unhealthy) return 1 ;;
        esac
        sleep 1
    done
    return 1
}

check() {
    local description="${1}"
    shift
    if "$@" > /dev/null 2>&1; then
        pass "${description}"
    else
        fail "${description}"
    fi
}

# ── Scenario specific preparation ─────────────────────────────────────────────
prepare_full() {
    mkdir -p "${WORK_DIR}/config/postfix"
    printf 'info@alias.example.test root@localhost\n' > "${WORK_DIR}/config/postfix/virtual"
    printf '192.0.2.1 REJECT\n' > "${WORK_DIR}/config/postfix/client_access"
    openssl req -x509 -newkey rsa:2048 -nodes -days 1 \
        -subj "/CN=mail.example.test" \
        -keyout "${WORK_DIR}/ssl/privkey.pem" \
        -out "${WORK_DIR}/ssl/fullchain.pem" > /dev/null 2>&1
}

# ── Scenario specific checks ──────────────────────────────────────────────────
verify_default() {
    check "message to root@localhost is accepted" \
        smtp_check "$(host_port 25)" plain root@localhost
    check "message is queued" \
        wait_for_log 'qmgr.*from=<smoke@example.test>'
}

verify_full() {
    check "STARTTLS is offered on port 25" \
        smtp_check "$(host_port 25)" starttls -
    check "submission (587) offers STARTTLS" \
        smtp_check "$(host_port 587)" starttls -
    check "SMTPS (465) accepts implicit TLS" \
        smtp_check "$(host_port 465)" smtps -
    check "SASL relay credentials are stored as lmdb table" \
        docker exec "${CONTAINER}" test -f /share/postfix/sasl_passwd.lmdb
    check "SASL relay credentials can be looked up" \
        sh -c "docker exec '${CONTAINER}' postmap -q '[relay.example.test]:587' lmdb:/share/postfix/sasl_passwd | grep -qx 'relay-user:relay-secret'"
    check "smtp_sasl_password_maps uses lmdb:" \
        sh -c "docker exec '${CONTAINER}' postconf -h smtp_sasl_password_maps | grep -q '^lmdb:/share/postfix/sasl_passwd$'"
    check "hash:/btree: options are migrated with a warning" \
        sh -c "docker logs '${CONTAINER}' 2>&1 | grep -q 'Berkeley DB tables'"
    check "virtual_alias_maps is rewritten to lmdb:" \
        sh -c "docker exec '${CONTAINER}' postconf -h virtual_alias_maps | grep -q '^lmdb:/config/postfix/virtual$'"
    check "virtual alias table is built" \
        sh -c "docker exec '${CONTAINER}' postmap -q info@alias.example.test lmdb:/config/postfix/virtual | grep -qx 'root@localhost'"
    check "client access table is built" \
        docker exec "${CONTAINER}" test -f /config/postfix/client_access.lmdb
    check "message to a virtual alias is accepted" \
        smtp_check "$(host_port 25)" starttls info@alias.example.test
    check "virtual alias is resolved" \
        wait_for_log 'to=<root@localhost>, orig_to=<info@alias.example.test>'
}

# ── Generic checks ────────────────────────────────────────────────────────────
run_scenario() {
    local scenario="${1}"
    local options="${TEST_DIR}/scenarios/${scenario}.json"

    log "Scenario: ${scenario}"

    WORK_DIR=$(mktemp -d "${TMPDIR:-/tmp}/postfix_hass.XXXXXX")
    mkdir -p "${WORK_DIR}/data" "${WORK_DIR}/ssl" "${WORK_DIR}/share" "${WORK_DIR}/config"
    cp "${options}" "${WORK_DIR}/data/options.json"
    if declare -F "prepare_${scenario}" > /dev/null; then
        "prepare_${scenario}"
    fi

    NETWORK="postfix_hass_test_${scenario}_$$"
    docker network create "${NETWORK}" > /dev/null
    MOCK=$(docker run -d --network "${NETWORK}" --network-alias supervisor \
        -v "${ROOT_DIR}/tests/mock_supervisor.py:/mock_supervisor.py:ro" \
        -v "${options}:/options.json:ro" \
        "${MOCK_IMAGE}" python3 /mock_supervisor.py /options.json)
    for _ in $(seq 30); do
        if docker logs "${MOCK}" 2>&1 | grep 'ready' > /dev/null; then
            break
        fi
        sleep 1
    done

    CONTAINER=$(docker run -d \
        --network "${NETWORK}" \
        -e SUPERVISOR_TOKEN=smoke-test \
        -v "${WORK_DIR}/data:/data" \
        -v "${WORK_DIR}/ssl:/ssl:ro" \
        -v "${WORK_DIR}/share:/share" \
        -v "${WORK_DIR}/config:/config" \
        -p 127.0.0.1::25 -p 127.0.0.1::587 -p 127.0.0.1::465 \
        "${IMAGE}")

    local started=0
    for _ in $(seq 60); do
        if [[ "$(docker inspect -f '{{.State.Running}}' "${CONTAINER}")" != "true" ]]; then
            break
        fi
        if smtp_check "$(host_port 25)" plain - > /dev/null 2>&1; then
            started=1
            break
        fi
        sleep 1
    done

    if [[ "${started}" -eq 1 ]]; then
        pass "SMTP answers on port 25"
        check "postfix check passes" docker exec "${CONTAINER}" postfix check
        check "no Berkeley DB tables in main.cf" \
            sh -c "! docker exec '${CONTAINER}' postconf -n | grep -Eq '(hash|btree):'"
        check "postfix is running" docker exec "${CONTAINER}" postfix status
        check "health check script succeeds" \
            docker exec "${CONTAINER}" /usr/local/bin/postfix-healthcheck
        if declare -F "verify_${scenario}" > /dev/null; then
            "verify_${scenario}"
        fi
        check "container becomes healthy" wait_for_healthy 90
        if docker logs "${CONTAINER}" 2>&1 | grep -E 'postfix.*(fatal|panic):' > /dev/null; then
            fail "no fatal errors in the log"
        else
            pass "no fatal errors in the log"
        fi
    else
        fail "SMTP answers on port 25"
    fi

    if [[ "${FAILED}" -ne 0 ]]; then
        log "Container log (${scenario})"
        docker logs "${CONTAINER}" 2>&1 | tail -n 100
    fi

    cleanup
}

# ── Main ──────────────────────────────────────────────────────────────────────
if [[ "${SKIP_BUILD:-0}" != "1" ]]; then
    BUILD_FROM=$(sed -n "s/^  ${ARCH}: //p" "${ADDON_DIR}/build.yaml")
    if [[ -z "${BUILD_FROM}" ]]; then
        echo "Architecture ${ARCH} is not defined in build.yaml" >&2
        exit 1
    fi
    log "Building ${IMAGE} from ${BUILD_FROM}"
    docker build --build-arg "BUILD_FROM=${BUILD_FROM}" -t "${IMAGE}" "${ADDON_DIR}"
fi

log "Postfix $(docker run --rm --entrypoint postconf "${IMAGE}" -h mail_version)"

if [[ "$#" -gt 0 ]]; then
    SCENARIOS=("$@")
else
    SCENARIOS=()
    for file in "${TEST_DIR}"/scenarios/*.json; do
        SCENARIOS+=("$(basename "${file}" .json)")
    done
fi

for scenario in "${SCENARIOS[@]}"; do
    run_scenario "${scenario}"
done

if [[ "${FAILED}" -ne 0 ]]; then
    log "Smoke tests FAILED"
    exit 1
fi
log "All smoke tests passed"
