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

# Rust tests and the synthetic signal generator need the toolchain of the build stage
TOOLS=$(mktemp -d)
trap 'rm -rf "${TOOLS}"' EXIT
docker build --quiet --target build --build-arg "BUILD_FROM=${BUILD_FROM}" --build-arg "BUILD_ARCH=${ARCH}" \
    -t "${IMAGE}-build" "${ROOT_DIR}/sdr_scan_hass" > /dev/null
docker run --rm --entrypoint /bin/bash -v "${TOOLS}:/tools" -w /src/sdr-core "${IMAGE}-build" -euc '
        cargo test --release --locked --offline
        cargo build --release --locked --offline --example fm_synth
        install -m 755 target/release/examples/fm_synth /tools/
        chown -R '"$(id -u):$(id -g)"' /tools
    '

docker run --rm --entrypoint /bin/bash -e PYTHONDONTWRITEBYTECODE=1 \
    -v "${ROOT_DIR}:/repo:ro" -v "${TOOLS}:/tools:ro" -w /repo "${IMAGE}" -euc '
        export PATH="/tools:${PATH}"
        command -v redsea sdr-core fm_synth
        apt-get update -qq
        apt-get install -y -qq --no-install-recommends python3-pytest > /dev/null
        python3 -m pytest -q -rs -p no:cacheprovider tests/sdr_scan_hass
    '
