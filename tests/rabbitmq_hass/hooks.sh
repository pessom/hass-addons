# shellcheck shell=bash
# shellcheck disable=SC2034 # variables are read by tests/addon_upgrade.sh
# Hooks for tests/addon_upgrade.sh: a vhost (stored in the node database) and
# the users from the options must survive the upgrade. The container hostname
# is kept between both phases, like the Supervisor does, because the RabbitMQ
# node name and its database directory are derived from it.

READY_TIMEOUT=180

ready() {
    docker exec "${1}" rabbitmq-diagnostics -q check_running \
        && docker logs "${1}" 2>&1 | grep 'users-rabbitmq script completed' > /dev/null
}

write_data() { docker exec "${1}" rabbitmqctl add_vhost upgrade_test; }

# Every plugin offered in the add-on options must exist in the bundled
# RabbitMQ, otherwise enabling it would prevent the broker from starting
plugins_exist() {
    local available
    local plugin
    local status=0
    available=$(docker exec "${1}" rabbitmq-plugins list -m) || return 1
    for plugin in $(jq -r '.plugins | keys[]' "${WORK_DIR}/options-new.json"); do
        if ! grep -x "${plugin}" <<< "${available}" > /dev/null; then
            echo "plugin ${plugin} from config.yaml does not exist in this RabbitMQ version" >&2
            status=1
        fi
    done
    return "${status}"
}

verify_data() {
    docker exec "${1}" rabbitmqctl -q list_vhosts | grep -x 'upgrade_test' > /dev/null \
        && docker exec "${1}" rabbitmqctl authenticate_user admin admin_password > /dev/null \
        && plugins_exist "${1}"
}
