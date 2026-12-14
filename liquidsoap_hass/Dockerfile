ARG BUILD_FROM
FROM $BUILD_FROM

ARG BUILD_ARCH
# https://github.com/savonet/liquidsoap/releases
ARG LIQUIDSOAP_VERSION="2.4.7"
ARG LIQUIDSOAP_BUILD="debian-trixie-ocaml5.4.0-3"
# https://packages.debian.org/trixie-backports/icecast2
ARG ICECAST_RELEASE="trixie-backports"

ENV LANG=C.UTF-8 \
    LC_ALL=C.UTF-8

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

RUN case "${BUILD_ARCH}" in \
        amd64) deb_arch="amd64" ;; \
        aarch64) deb_arch="arm64" ;; \
        *) echo "Unsupported architecture: ${BUILD_ARCH}" >&2; exit 1 ;; \
    esac \
    && echo "deb http://deb.debian.org/debian ${ICECAST_RELEASE} main" \
        > /etc/apt/sources.list.d/backports.list \
    && apt-get update \
    && curl -fsSL -o /tmp/liquidsoap.deb \
        "https://github.com/savonet/liquidsoap/releases/download/v${LIQUIDSOAP_VERSION}/liquidsoap_${LIQUIDSOAP_VERSION}-${LIQUIDSOAP_BUILD}_${deb_arch}.deb" \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        /tmp/liquidsoap.deb \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        -t "${ICECAST_RELEASE}" icecast2 media-types \
    && rm -rf /tmp/liquidsoap.deb /var/lib/apt/lists/* \
    && (getent passwd liquidsoap > /dev/null \
        || useradd --system --home-dir /data/liquidsoap --no-create-home \
            --shell /usr/sbin/nologin --groups audio liquidsoap) \
    && liquidsoap --version \
    && icecast2 -v

COPY rootfs /

HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD ["/usr/local/bin/liquidsoap-healthcheck"]
