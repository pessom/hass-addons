#!/usr/bin/env bash
# ==============================================================================
# Upgrade and data persistence test for any add-on in this repository.
#
# Simulates what the Supervisor does when a user updates an add-on:
#   1. builds the previous version of the add-on (from PREVIOUS_REF) and the
#      current one;
#   2. starts the previous version with its default options, waits until it is
#      ready and writes test data (hook: write_data);
#   3. stops it gracefully and starts the current version on the same /data
#      (same hostname, stored options merged with the new defaults);
#   4. checks that the add-on is ready again and the data is still there
#      (hook: verify_data), and that s6-overlay reports no deprecations.
#
# Add-on specific behaviour lives in tests/<addon>/hooks.sh, which may define:
#   READY_TIMEOUT     seconds to wait for readiness (default 120)
#   EXPECT_RUNNING    0 if the add-on is expected to stop (e.g. no hardware)
#   prepare           prepares test files in ${WORK_DIR} (e.g. media) once
#   adjust_options    jq filter applied to the options of both versions
#   ready <ctr>       succeeds when the add-on is ready
#   write_data <ctr>  writes test data
#   verify_data <ctr> succeeds when the test data survived the upgrade
#
# Usage: tests/addon_upgrade.sh <addon_dir>
# Environment:
#   ARCH          build.yaml architecture to use (default: amd64)
#   PREVIOUS_REF  git ref of the previous version (default: origin/main);
#                 when the add-on does not exist there, the current version
#                 is used for both phases (restart persistence test)
#   MOCK_IMAGE    image used to run mock_supervisor.py (default: python:3-alpine)
# Requirements: docker, git, jq, yq or python3 with PyYAML
# ==============================================================================
set -euo pipefail

ROOT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
ADDON="${1:?usage: $0 <addon_dir>}"
ADDON_DIR="${ROOT_DIR}/${ADDON}"
ARCH="${ARCH:-amd64}"
PREVIOUS_REF="${PREVIOUS_REF:-origin/main}"
MOCK_IMAGE="${MOCK_IMAGE:-python:3-alpine}"
NEW_IMAGE="local/${ADDON}:new"
OLD_IMAGE="local/${ADDON}:previous"
NETWORK="${ADDON}_upgrade_$$"
HOSTNAME_="local-${ADDON//_/-}"

READY_TIMEOUT=120
EXPECT_RUNNING=1
prepare() { return 0; }
adjust_options() { cat; }
ready() { return 0; }
write_data() { return 0; }
verify_data() { return 0; }
if [[ -f "${ROOT_DIR}/tests/${ADDON}/hooks.sh" ]]; then
    # shellcheck source=/dev/null
    source "${ROOT_DIR}/tests/${ADDON}/hooks.sh"
fi

CONTAINER=""
MOCK=""
FAILED=0
WORK_DIR=$(mktemp -d "${TMPDIR:-/tmp}/${ADDON}.XXXXXX")

log() { printf '\n==> %s\n' "$*"; }
pass() { printf '  ok    %s\n' "$*"; }
fail() {
    printf '  FAIL  %s\n' "$*"
    FAILED=1
}

stop_container() {
    if [[ -n "${CONTAINER}" ]]; then
        docker stop -t 60 "${CONTAINER}" > /dev/null 2>&1 || true
        docker rm -f "${CONTAINER}" > /dev/null 2>&1 || true
        CONTAINER=""
    fi
    if [[ -n "${MOCK}" ]]; then
        docker rm -f "${MOCK}" > /dev/null 2>&1 || true
        MOCK=""
    fi
}

cleanup() {
    stop_container
    docker network rm "${NETWORK}" > /dev/null 2>&1 || true
    # Files in the work dir are created by root inside the container
    # (with the mock image: the add-on image may have failed to build)
    docker run --rm --entrypoint /bin/sh -v "${WORK_DIR}:/work" "${MOCK_IMAGE}" \
        -c 'rm -rf /work/*' > /dev/null 2>&1 || true
    rm -rf "${WORK_DIR}"
}
trap cleanup EXIT

yaml_options_to_json() {
    if command -v yq > /dev/null; then
        yq -o=json '.options // {}' "${1}"
    else
        python3 -c 'import json, sys, yaml; print(json.dumps(yaml.safe_load(open(sys.argv[1])).get("options") or {}))' "${1}"
    fi | adjust_options
}

build() {
    local dir="${1}"
    local image="${2}"
    local build_from
    build_from=$(sed -n "s/^  ${ARCH}: //p" "${dir}/build.yaml")
    if [[ -z "${build_from}" ]]; then
        echo "Architecture ${ARCH} is not defined in ${dir}/build.yaml" >&2
        return 1
    fi
    docker build --quiet --build-arg "BUILD_FROM=${build_from}" --build-arg "BUILD_ARCH=${ARCH}" \
        -t "${image}" "${dir}" > /dev/null
}

container_running() {
    [[ "$(docker inspect -f '{{.State.Running}}' "${CONTAINER}" 2> /dev/null)" == "true" ]]
}

# start <image> <options.json>
start() {
    MOCK=$(docker run -d --network "${NETWORK}" --network-alias supervisor \
        -v "${ROOT_DIR}/tests/mock_supervisor.py:/mock_supervisor.py:ro" \
        -v "${2}:/options.json:ro" \
        "${MOCK_IMAGE}" python3 /mock_supervisor.py /options.json)
    for _ in $(seq 30); do
        docker logs "${MOCK}" 2>&1 | grep 'ready' > /dev/null && break
        sleep 1
    done
    CONTAINER=$(docker run -d --network "${NETWORK}" --hostname "${HOSTNAME_}" \
        -e SUPERVISOR_TOKEN=upgrade-test \
        -v "${WORK_DIR}/data:/data" \
        -v "${WORK_DIR}/ssl:/ssl" \
        -v "${WORK_DIR}/share:/share" \
        -v "${WORK_DIR}/config:/config" \
        -v "${WORK_DIR}/media:/media" \
        "${1}")
}

wait_ready() {
    for _ in $(seq "${READY_TIMEOUT}"); do
        if ready "${CONTAINER}" > /dev/null 2>&1; then
            return 0
        fi
        if [[ "${EXPECT_RUNNING}" -eq 1 ]] && ! container_running; then
            return 1
        fi
        sleep 1
    done
    return 1
}

dump_log() {
    log "Container log (${1})"
    docker logs "${CONTAINER}" 2>&1 | tail -n 80
}

# ── Prepare images and options ────────────────────────────────────────────────
mkdir -p "${WORK_DIR}/data" "${WORK_DIR}/ssl" "${WORK_DIR}/share" "${WORK_DIR}/config" \
    "${WORK_DIR}/media" \
    "${WORK_DIR}/previous"
docker network create "${NETWORK}" > /dev/null
prepare

log "Building ${ADDON} (current)"
build "${ADDON_DIR}" "${NEW_IMAGE}"
yaml_options_to_json "${ADDON_DIR}/config.yaml" > "${WORK_DIR}/options-new.json"

if git -C "${ROOT_DIR}" cat-file -e "${PREVIOUS_REF}:${ADDON}/config.yaml" 2> /dev/null; then
    git -C "${ROOT_DIR}" archive "${PREVIOUS_REF}" "${ADDON}" | tar -x -C "${WORK_DIR}/previous"
    PREVIOUS_VERSION=$(sed -n 's/^version: //p' "${WORK_DIR}/previous/${ADDON}/config.yaml")
    log "Building ${ADDON} ${PREVIOUS_VERSION} (${PREVIOUS_REF})"
    build "${WORK_DIR}/previous/${ADDON}" "${OLD_IMAGE}"
    yaml_options_to_json "${WORK_DIR}/previous/${ADDON}/config.yaml" > "${WORK_DIR}/options-old.json"
else
    log "${ADDON} does not exist in ${PREVIOUS_REF}: testing a restart of the current version"
    PREVIOUS_VERSION="current"
    docker tag "${NEW_IMAGE}" "${OLD_IMAGE}"
    cp "${WORK_DIR}/options-new.json" "${WORK_DIR}/options-old.json"
fi
CURRENT_VERSION=$(sed -n 's/^version: //p' "${ADDON_DIR}/config.yaml")

# The Supervisor keeps the stored options and adds defaults for new keys
jq -s '.[0] * .[1]' "${WORK_DIR}/options-new.json" "${WORK_DIR}/options-old.json" \
    > "${WORK_DIR}/options-upgraded.json"

# ── Phase 1: previous version writes data ─────────────────────────────────────
log "Phase 1: ${ADDON} ${PREVIOUS_VERSION}"
start "${OLD_IMAGE}" "${WORK_DIR}/options-old.json"
if ! wait_ready && [[ "${PREVIOUS_VERSION}" != "current" ]]; then
    # A broken previous release cannot be fixed by this change: report it and
    # still verify that data written by the current version survives a restart
    printf '  WARN  previous version %s does not start, testing a restart of the current version\n' \
        "${PREVIOUS_VERSION}"
    echo "::warning::${ADDON} ${PREVIOUS_VERSION} (${PREVIOUS_REF}) does not start"
    docker logs "${CONTAINER}" 2>&1 | tail -n 20
    stop_container
    PREVIOUS_VERSION="current"
    cp "${WORK_DIR}/options-new.json" "${WORK_DIR}/options-upgraded.json"
    docker run --rm --entrypoint /bin/sh -v "${WORK_DIR}/data:/work" "${NEW_IMAGE}" \
        -c 'rm -rf /work/*' > /dev/null
    start "${NEW_IMAGE}" "${WORK_DIR}/options-new.json"
fi
if wait_ready; then
    pass "previous version is ready"
    if write_data "${CONTAINER}"; then
        pass "test data written"
    else
        fail "test data written"
    fi
else
    fail "previous version is ready"
fi
[[ "${FAILED}" -ne 0 ]] && dump_log "phase 1"
stop_container

# ── Phase 2: current version on the same /data ────────────────────────────────
log "Phase 2: ${ADDON} ${CURRENT_VERSION} (upgrade from ${PREVIOUS_VERSION})"
start "${NEW_IMAGE}" "${WORK_DIR}/options-upgraded.json"
if wait_ready; then
    pass "current version is ready"
    if verify_data "${CONTAINER}"; then
        pass "test data survived the upgrade"
    else
        fail "test data survived the upgrade"
    fi
else
    fail "current version is ready"
fi
LOG=$(docker logs "${CONTAINER}" 2>&1)
if grep -E 'rc.init: warning: .*deprecated' <<< "${LOG}" > /dev/null; then
    fail "no s6-overlay deprecation warnings"
else
    pass "no s6-overlay deprecation warnings"
fi
if grep -E '\] FATAL: ' <<< "${LOG}" > /dev/null; then
    fail "no FATAL errors in the add-on log"
else
    pass "no FATAL errors in the add-on log"
fi
if [[ "${EXPECT_RUNNING}" -eq 1 ]]; then
    if container_running; then
        pass "add-on is still running"
    else
        fail "add-on is still running"
    fi
fi
[[ "${FAILED}" -ne 0 ]] && dump_log "phase 2"

if [[ "${FAILED}" -ne 0 ]]; then
    log "${ADDON}: upgrade test FAILED"
    exit 1
fi
log "${ADDON}: upgrade test passed"
