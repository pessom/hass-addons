ARG BUILD_FROM
FROM $BUILD_FROM

# MPD (player), myMPD (web interface), Icecast (streaming) and nginx (proxy
# for ingress) from Alpine.
# Versions are not pinned: Alpine removes superseded package revisions.
RUN apk add --no-cache mpd mympd icecast mailcap nginx \
    && (getent passwd mpd > /dev/null || adduser -S -D -H -G audio mpd) \
    && (getent passwd mympd > /dev/null || adduser -S -D -H mympd) \
    && (getent passwd icecast > /dev/null || adduser -S -D -H icecast) \
    && test -d /usr/share/icecast/web \
    && mpd --version > /dev/null \
    && mympd --version > /dev/null \
    && icecast -v > /dev/null \
    && nginx -v

COPY rootfs /

HEALTHCHECK --interval=30s --timeout=10s --start-period=120s --retries=3 \
    CMD ["/usr/local/bin/mympd-healthcheck"]
