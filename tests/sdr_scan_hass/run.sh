#!/usr/bin/env bash
# ==============================================================================
# Builds sdr_scan_hass and runs its unit tests inside the image, so they use the
# packaged Python libraries and the real redsea decoder.
#
# Usage: tests/sdr_scan_hass/run.sh
# Environment:
#   ARCH  build.yaml architecture to use (default: amd64)
# Requirements: docker
# ==============================================================================
set -euo pipefail

ROOT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
ARCH="${ARCH:-amd64}"
IMAGE="local/sdr_scan_hass:unit"
BUILD_FROM=$(sed -n "s/^  ${ARCH}: //p" "${ROOT_DIR}/sdr_scan_hass/build.yaml")

docker build --build-arg "BUILD_FROM=${BUILD_FROM}" --build-arg "BUILD_ARCH=${ARCH}" \
    -t "${IMAGE}" "${ROOT_DIR}/sdr_scan_hass"

docker run --rm --entrypoint /bin/bash -e PYTHONDONTWRITEBYTECODE=1 \
    -v "${ROOT_DIR}:/repo:ro" -w /repo "${IMAGE}" -euc '
        command -v redsea
        apt-get update -qq
        apt-get install -y -qq --no-install-recommends python3-pytest > /dev/null
        python3 -m pytest -q -rs -p no:cacheprovider tests/sdr_scan_hass
    '
