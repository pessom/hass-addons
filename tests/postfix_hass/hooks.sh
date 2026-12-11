# shellcheck shell=bash
# shellcheck disable=SC2034 # variables are read by tests/addon_upgrade.sh
# Hooks for tests/addon_upgrade.sh: a message on hold in the persistent queue
# (/data/postfix) must survive the upgrade and stay readable by the new image.

READY_TIMEOUT=90

ready() { docker exec "${1}" /usr/local/bin/postfix-healthcheck; }

queued() { docker exec "${1}" postqueue -j | grep 'upgrade@example.test' > /dev/null; }

write_data() {
    # 192.0.2.1 (TEST-NET-1) is unroutable, so the message stays in the queue
    docker exec "${1}" sh -c \
        "printf 'Subject: upgrade test\n\nhello\n' | sendmail -f upgrade@example.test 'upgrade@[192.0.2.1]'" \
        || return 1
    for _ in $(seq 30); do
        queued "${1}" && break
        sleep 1
    done
    docker exec "${1}" postsuper -h ALL > /dev/null 2>&1
    docker exec "${1}" postqueue -j | grep '"queue_name": *"hold"' > /dev/null
}

verify_data() {
    docker exec "${1}" postqueue -j | grep '"queue_name": *"hold"' | grep 'upgrade@example.test' > /dev/null \
        || return 1
    # Release the message: the new image must be able to read the queue file
    docker exec "${1}" postsuper -H ALL > /dev/null 2>&1
    # Released mail goes to the deferred queue: flush it instead of waiting
    # for the next queue run
    docker exec "${1}" postqueue -f > /dev/null 2>&1
    for _ in $(seq 90); do
        if docker logs "${1}" 2>&1 | grep -E 'to=<upgrade@\[192\.0\.2\.1\]>.*status=deferred' > /dev/null; then
            return 0
        fi
        sleep 1
    done
    return 1
}
