# shellcheck shell=bash
# shellcheck disable=SC2034 # variables are read by tests/addon_upgrade.sh
# shellcheck disable=SC2154 # WORK_DIR, MOCK and MOCK_IMAGE come from tests/addon_upgrade.sh
# Hooks for tests/addon_upgrade.sh: the station plays generated test tones.
# The generated credentials and the playlist chosen with the HTTP API are kept
# in /data and must survive the upgrade; the MP3, AAC and Opus streams must
# carry audio and the schedule must pick its playlist.

READY_TIMEOUT=180

# Test tones: two tracks in the main folder (/media), one in a scheduled
# folder given as an absolute path in /share
prepare() {
    docker run --rm -v "${WORK_DIR}/media:/media" -v "${WORK_DIR}/share:/share" \
        "${MOCK_IMAGE}" python3 -c '
import math, os, struct, wave

def tone(path, freq, seconds=30, rate=44100):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(rate)
        frames = bytearray()
        for i in range(seconds * rate):
            sample = int(8000 * math.sin(2 * math.pi * freq * i / rate))
            frames += struct.pack("<hh", sample, sample)
        out.writeframes(bytes(frames))

tone("/media/radio/music/tone-a.wav", 440)
tone("/media/radio/music/tone-b.wav", 660)
tone("/share/radio/evening/tone-c.wav", 880)
'
}

# Extra streams and a schedule slot that is always active
adjust_options() {
    jq '.streams.aac = true | .streams.opus = true
        | .schedule = [{name: "evening", folder: "/share/radio/evening", days: "mon-sun", start: "00:00", end: "24:00"}]'
}

api() {
    local ctr="${1}"
    shift
    docker exec "${ctr}" curl -fsS --max-time 10 \
        -H "Authorization: Bearer $(cat "${WORK_DIR}/api_token")" "$@"
}

stream_has_audio() {
    local bytes
    bytes=$(docker exec "${1}" sh -c \
        "curl -s --max-time 5 http://127.0.0.1:8000/${2} | head -c 8192 | wc -c")
    [[ "${bytes}" -ge 8192 ]] || {
        echo "stream ${2}: only ${bytes} bytes" >&2
        return 1
    }
}

ready() { docker exec "${1}" /usr/local/bin/liquidsoap-healthcheck; }

write_data() {
    local ctr="${1}"
    local file
    local live_password
    local path
    local page
    local ip
    local status
    docker exec "${ctr}" cat /data/secrets/api_token > "${WORK_DIR}/api_token"
    docker exec "${ctr}" cat /data/secrets/admin_password > "${WORK_DIR}/admin_password"

    stream_has_audio "${ctr}" radio.mp3 || return 1
    stream_has_audio "${ctr}" radio.aac || return 1
    stream_has_audio "${ctr}" radio.opus || return 1

    # Requests without the token are refused
    if docker exec "${ctr}" curl -fs -o /dev/null http://127.0.0.1:8010/api/status; then
        echo "API answered without a token" >&2
        return 1
    fi

    # The always active slot selects the "evening" playlist
    status=$(api "${ctr}" http://127.0.0.1:8010/api/status) || return 1
    jq -e '.playlist == "evening" and (.playlists | index("music") != null)' \
        <<< "${status}" > /dev/null || {
        echo "the schedule did not select the evening playlist: ${status}" >&2
        docker exec "${ctr}" sh -c 'date; cat /run/liquidsoap/config.json' >&2
        return 1
    }

    # Queue a track, skip, then force the main playlist (kept in /data)
    api "${ctr}" -X POST "http://127.0.0.1:8010/api/queue?file=radio/music/tone-b.wav" \
        | jq -e '.result == "queued"' > /dev/null || return 1
    api "${ctr}" -X POST "http://127.0.0.1:8010/api/queue?file=/share/radio/evening/tone-c.wav" \
        | jq -e '.result == "queued"' > /dev/null || return 1
    for file in ../etc/passwd /etc/passwd /share/../etc/passwd; do
        if api "${ctr}" -X POST "http://127.0.0.1:8010/api/queue?file=${file}" > /dev/null 2>&1; then
            echo "API queued ${file}" >&2
            return 1
        fi
    done
    api "${ctr}" -X POST http://127.0.0.1:8010/api/skip > /dev/null || return 1
    api "${ctr}" -X POST "http://127.0.0.1:8010/api/playlist?name=music&skip=true" \
        | jq -e '.playlist == "music"' > /dev/null || return 1

    # The live input port shows the DJ page, without the password
    live_password=$(docker exec "${ctr}" cat /data/secrets/live_password)
    for path in / /live; do
        page=$(docker exec "${ctr}" curl -fsS --max-time 5 "http://127.0.0.1:8005${path}") || return 1
        grep 'Off air' <<< "${page}" > /dev/null || {
            echo "live page ${path} does not show the live state" >&2
            return 1
        }
        if grep -F "${live_password}" <<< "${page}" > /dev/null; then
            echo "live page ${path} shows the password" >&2
            return 1
        fi
    done

    # A DJ takes over: a client in the mock container connects like BUTT
    # (SOURCE method) from outside the add-on container and sends the add-on's
    # own MP3 stream back to the live input
    ip=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "${ctr}")
    docker exec -d "${MOCK}" python3 -c '
import base64, socket, sys, urllib.request
host, password = sys.argv[1], sys.argv[2]
stream = urllib.request.urlopen(f"http://{host}:8000/radio.mp3")
dj = socket.create_connection((host, 8005))
auth = base64.b64encode(f"source:{password}".encode()).decode()
dj.sendall((f"SOURCE /live HTTP/1.0\r\nAuthorization: Basic {auth}\r\n"
            "Content-Type: audio/mpeg\r\nIce-Name: test DJ\r\n\r\n").encode())
print("live input:", dj.recv(1024), flush=True)
while data := stream.read(4096):
    dj.sendall(data)
' "${ip}" "${live_password}"
    for _ in $(seq 20); do
        api "${ctr}" http://127.0.0.1:8010/api/status | jq -e '.live' > /dev/null && break
        sleep 1
    done
    api "${ctr}" http://127.0.0.1:8010/api/status | jq -e '.live' > /dev/null || {
        echo "live DJ connection was not detected" >&2
        return 1
    }
    docker exec "${ctr}" curl -fsS --max-time 5 http://127.0.0.1:8005/ | grep 'On air' > /dev/null || {
        echo "live page does not show the DJ on air" >&2
        return 1
    }
    docker exec "${MOCK}" pkill -f 'import base64' || true

    # Icecast admin works with the generated password
    docker exec "${ctr}" curl -fs -o /dev/null \
        -u "admin:$(cat "${WORK_DIR}/admin_password")" http://127.0.0.1:8000/admin/stats
}

verify_data() {
    local ctr="${1}"
    # The stored token and admin password are still valid
    api "${ctr}" http://127.0.0.1:8010/api/status \
        | jq -e '.forced_playlist == "music" and .playlist == "music"' > /dev/null || return 1
    docker exec "${ctr}" curl -fs -o /dev/null \
        -u "admin:$(cat "${WORK_DIR}/admin_password")" http://127.0.0.1:8000/admin/stats \
        || return 1
    stream_has_audio "${ctr}" radio.mp3
}
