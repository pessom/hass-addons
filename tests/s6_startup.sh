#!/usr/bin/env bash
# ==============================================================================
# s6-overlay startup test for any add-on in this repository.
#
# Builds the add-on image, starts it with an empty option set served by a
# mocked Supervisor API (tests/mock_supervisor.py) and checks that s6-overlay
# picks up the `user` bundle: every service listed in
# /etc/s6-overlay/user-bundles.d/user/contents.d whose dependencies are met is
# started, and no deprecation warning about the bundle location is printed.
# The services themselves may fail without real options; that is not checked.
#
# Usage: tests/s6_startup.sh <addon_dir>
# Environment:
#   ARCH        build.yaml architecture to use (default: amd64)
#   MOCK_IMAGE  image used to run mock_supervisor.py (default: python:3-alpine)
# ==============================================================================
set -euo pipefail

ROOT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
ADDON="${1:?usage: $0 <addon_dir>}"
ADDON_DIR="${ROOT_DIR}/${ADDON}"
ARCH="${ARCH:-amd64}"
MOCK_IMAGE="${MOCK_IMAGE:-python:3-alpine}"
IMAGE="local/${ADDON}:s6-test"
NETWORK="${ADDON}_s6_test_$$"
BUNDLE_DIR="${ADDON_DIR}/rootfs/etc/s6-overlay/user-bundles.d/user/contents.d"

CONTAINER=""
MOCK=""
WORK_DIR=$(mktemp -d "${TMPDIR:-/tmp}/${ADDON}.XXXXXX")
FAILED=0

cleanup() {
    [[ -n "${CONTAINER}" ]] && docker rm -f "${CONTAINER}" > /dev/null 2>&1 || true
    [[ -n "${MOCK}" ]] && docker rm -f "${MOCK}" > /dev/null 2>&1 || true
    docker network rm "${NETWORK}" > /dev/null 2>&1 || true
    rm -rf "${WORK_DIR}"
}
trap cleanup EXIT

if [[ ! -d "${BUNDLE_DIR}" ]]; then
    echo "FAIL: ${BUNDLE_DIR#"${ROOT_DIR}/"} does not exist"
    exit 1
fi

BUILD_FROM=$(sed -n "s/^  ${ARCH}: //p" "${ADDON_DIR}/build.yaml")
echo "==> Building ${IMAGE} from ${BUILD_FROM}"
docker build --quiet --build-arg "BUILD_FROM=${BUILD_FROM}" -t "${IMAGE}" "${ADDON_DIR}" > /dev/null

echo '{}' > "${WORK_DIR}/options.json"
docker network create "${NETWORK}" > /dev/null
MOCK=$(docker run -d --network "${NETWORK}" --network-alias supervisor \
    -v "${ROOT_DIR}/tests/mock_supervisor.py:/mock_supervisor.py:ro" \
    -v "${WORK_DIR}/options.json:/options.json:ro" \
    "${MOCK_IMAGE}" python3 /mock_supervisor.py /options.json)
for _ in $(seq 30); do
    docker logs "${MOCK}" 2>&1 | grep 'ready' > /dev/null && break
    sleep 1
done

CONTAINER=$(docker run -d --network "${NETWORK}" -e SUPERVISOR_TOKEN=s6-test "${IMAGE}")

# Wait until s6 has processed the user bundle (or the container stopped)
for _ in $(seq 60); do
    if docker logs "${CONTAINER}" 2>&1 | grep -E 's6-rc: (info: service legacy-services|warning: unable to start)' > /dev/null; then
        break
    fi
    [[ "$(docker inspect -f '{{.State.Running}}' "${CONTAINER}")" == "true" ]] || break
    sleep 1
done
LOG=$(docker logs "${CONTAINER}" 2>&1)

if grep -q 'defining user bundles in /etc/s6-overlay/s6-rc.d is deprecated' <<< "${LOG}"; then
    echo "FAIL: s6-overlay reports the deprecated user bundle location"
    FAILED=1
else
    echo "ok    no deprecated user bundle warning"
fi

# At least one service of the user bundle must have been started by s6-rc
started=0
for service in "${BUNDLE_DIR}"/*; do
    name=$(basename "${service}")
    if grep -q "s6-rc: info: service ${name}: starting" <<< "${LOG}"; then
        echo "ok    service ${name} was started"
        started=1
    fi
done
if [[ "${started}" -eq 0 ]]; then
    echo "FAIL: none of the user bundle services was started"
    FAILED=1
fi

if [[ "${FAILED}" -ne 0 ]]; then
    echo "==> Container log"
    echo "${LOG}" | tail -n 60
    exit 1
fi
echo "==> ${ADDON}: s6 startup test passed"
