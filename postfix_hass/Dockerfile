ARG BUILD_FROM
FROM $BUILD_FROM

COPY rootfs /

RUN apk add --no-cache \
    postfix=3.11.8-r0 \
    postfix-pcre=3.11.8-r0 \
    cyrus-sasl=2.1.28-r9 \
    cyrus-sasl-login=2.1.28-r9 \
    cyrus-sasl-crammd5=2.1.28-r9

HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD ["/usr/local/bin/postfix-healthcheck"]
