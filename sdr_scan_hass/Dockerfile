ARG BUILD_FROM
FROM $BUILD_FROM AS build

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        build-essential ca-certificates cargo cmake git libliquid-dev libsndfile1-dev \
        libusb-1.0-0-dev meson ninja-build nlohmann-json3-dev pkg-config

# https://github.com/rtlsdrblog/rtl-sdr-blog, V1.4.1: supports RTL-SDR Blog V4
ARG RTLSDR_COMMIT="67d4a4ed54e964be128a69c05bf95625a16c52d2"
RUN git clone https://github.com/rtlsdrblog/rtl-sdr-blog /src/rtl-sdr \
    && cd /src/rtl-sdr \
    && git checkout "${RTLSDR_COMMIT}" \
    && cmake -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/usr/local \
        -DCMAKE_INSTALL_LIBDIR=lib -DDETACH_KERNEL_DRIVER=ON \
    && cmake --build build -j2 \
    && DESTDIR=/out cmake --install build

# https://github.com/windytan/redsea, v1.3.1
ARG REDSEA_COMMIT="4cc27df9939798e800c4ff7cb484be6d9bf68b4d"
RUN git clone https://github.com/windytan/redsea /src/redsea \
    && cd /src/redsea \
    && git checkout "${REDSEA_COMMIT}" \
    && meson setup build \
    && ninja -C build -j2 redsea \
    && install -D build/redsea /out/usr/local/bin/redsea

# Splits the wideband capture into stations
COPY sdr-core /src/sdr-core
RUN cd /src/sdr-core \
    && cargo build --release --locked --offline --bin sdr-core \
    && install -D target/release/sdr-core /out/usr/local/bin/sdr-core

FROM $BUILD_FROM

ENV LANG=C.UTF-8 \
    LC_ALL=C.UTF-8

SHELL ["/bin/bash", "-o", "pipefail", "-c"]

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        libliquid1 libsndfile1 libusb-1.0-0 python3 python3-aiohttp python3-yaml tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY --from=build /out/usr/local/ /usr/local/
# Fail the build, not the first start, when a shared library is missing
RUN ldconfig \
    && redsea --version \
    && for tool in rtl_fm rtl_power rtl_sdr sdr-core; do \
        if ldd "/usr/local/bin/${tool}" | grep "not found"; then exit 1; fi; \
    done

COPY rootfs /

HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=3 \
    CMD ["/usr/local/bin/sdr-scan-healthcheck"]
