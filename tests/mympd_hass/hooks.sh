# shellcheck shell=bash
# shellcheck disable=SC2034 # variables are read by tests/addon_upgrade.sh
# shellcheck disable=SC2154 # WORK_DIR, MOCK and MOCK_IMAGE come from tests/addon_upgrade.sh
# Hooks for tests/addon_upgrade.sh: the station plays generated test tones.
# A stored playlist, the crossfade setting, the myMPD jukebox setting and the
# generated passwords are kept in /data and must survive the upgrade; MPD must
# be playing again afterwards. The MPD, Icecast and myMPD ports are checked
# from another container, like Home Assistant and listeners reach them.

READY_TIMEOUT=240

prepare() {
    docker run --rm -v "${WORK_DIR}/media:/media" "${MOCK_IMAGE}" python3 -c '
import math, os, struct, wave

def info(key, value):
    data = value.encode() + b"\0"
    if len(data) % 2:
        data += b"\0"
    return key + struct.pack("<I", len(data)) + data

def tone(path, freq, title, seconds=30, rate=44100):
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
    # Title and artist tags (RIFF LIST INFO chunk)
    tags = b"INFO" + info(b"INAM", title) + info(b"IART", "Test Artist")
    with open(path, "r+b") as out:
        out.seek(0, 2)
        out.write(b"LIST" + struct.pack("<I", len(tags)) + tags)
        size = out.tell() - 8
        out.seek(4)
        out.write(struct.pack("<I", size))

for name, freq in (("tone-a", 440), ("tone-b", 660), ("tone-c", 880)):
    tone(f"/media/radio/music/{name}.wav", freq, f"Tone {name[-1].upper()}")
'
}

adjust_options() { jq '.streams.opus = true'; }

addon_ip() {
    docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "${1}"
}

# mpd <ctr> <command>...: run MPD commands from the mock container over TCP
# with the add-on MPD password and print the answers
mpd() {
    local ctr="${1}"
    shift
    docker exec -i "${MOCK}" python3 - "$(addon_ip "${ctr}")" \
        "$(cat "${WORK_DIR}/mpd_password")" "$@" << 'EOF'
import socket, sys

host, password, commands = sys.argv[1], sys.argv[2], sys.argv[3:]
conn = socket.create_connection((host, 6600), timeout=30)
reader = conn.makefile("r", encoding="utf-8")
assert reader.readline().startswith("OK MPD")

def send(command):
    conn.sendall((command + "\n").encode())
    lines = []
    while True:
        line = reader.readline().rstrip("\n")
        if line == "OK":
            return lines
        if line.startswith("ACK"):
            sys.exit(f"{command}: {line}")
        lines.append(line)

send(f'password "{password}"')
for command in commands:
    print("\n".join(send(command)))
EOF
}

# http_bytes <ctr> <port> <path>: bytes received from the add-on in 5 seconds
http_bytes() {
    docker exec "${MOCK}" python3 -c '
import sys, urllib.request
data = b""
try:
    with urllib.request.urlopen(sys.argv[1], timeout=5) as resp:
        while len(data) < 16384:
            chunk = resp.read(4096)
            if not chunk:
                break
            data += chunk
except Exception as error:
    print(error, file=sys.stderr)
print(len(data))
' "http://$(addon_ip "${1}"):${2}${3}"
}

stream_has_audio() {
    local bytes
    bytes=$(http_bytes "${1}" 8000 "${2}")
    [[ "${bytes}" -ge 16384 ]] || {
        echo "stream ${2}: only ${bytes} bytes" >&2
        return 1
    }
}

# stream_title <ctr>: the song title in the ICY metadata of /radio.mp3
stream_title() {
    docker exec "${MOCK}" python3 -c '
import re, sys, urllib.request
request = urllib.request.Request(sys.argv[1], headers={"Icy-MetaData": "1"})
with urllib.request.urlopen(request, timeout=10) as resp:
    interval = int(resp.headers["icy-metaint"])
    for _ in range(20):
        resp.read(interval)
        meta = resp.read(resp.read(1)[0] * 16).rstrip(b"\0").decode()
        match = re.search(r"StreamTitle=\x27(.*?)\x27;", meta)
        if match:
            print(match.group(1))
            break
' "http://$(addon_ip "${1}"):8000/radio.mp3"
}

ready() {
    docker exec "${1}" /usr/local/bin/mympd-healthcheck \
        && docker exec "${1}" /usr/local/bin/mpc-lite status | grep -x 'state: play' > /dev/null
}

write_data() {
    local ctr="${1}"
    local page
    local live_password
    local location
    local title
    docker exec "${ctr}" cat /data/secrets/mpd_password > "${WORK_DIR}/mpd_password"
    docker exec "${ctr}" cat /data/secrets/admin_password > "${WORK_DIR}/admin_password"
    live_password=$(docker exec "${ctr}" cat /data/secrets/live_password)

    # The first start scanned the library and the jukebox filled the queue
    mpd "${ctr}" stats | grep -x 'songs: 3' > /dev/null || {
        echo "the library was not scanned" >&2
        return 1
    }

    # Listeners see the song titles in both streams
    title=$(stream_title "${ctr}") || return 1
    grep -E '^Test Artist - Tone [ABC]$' <<< "${title}" > /dev/null || {
        echo "/radio.mp3: no song title, got '${title}'" >&2
        docker logs "${ctr}" 2>&1 | grep -iE 'relay|EROR|WARN' | tail -n 30 >&2
        return 1
    }
    title=$(docker exec "${MOCK}" python3 -c '
import json, sys, urllib.request
stats = json.load(urllib.request.urlopen(sys.argv[1], timeout=10))["icestats"]
sources = stats.get("source", [])
for source in sources if isinstance(sources, list) else [sources]:
    if source.get("listenurl", "").endswith("/radio.opus"):
        print(source.get("title", ""))
' "http://$(addon_ip "${ctr}"):8000/status-json.xsl") || return 1
    grep -E 'Tone [ABC]$' <<< "${title}" > /dev/null || {
        echo "/radio.opus: no song title, got '${title}'" >&2
        docker exec "${MOCK}" wget -qO- "http://$(addon_ip "${ctr}"):8000/status-json.xsl" >&2
        docker logs "${ctr}" 2>&1 | grep -iE 'relay|opus|ogg|EROR' | tail -n 30 >&2
        return 1
    }

    # Listeners get the MPD stream through the public mount (fallback)
    stream_has_audio "${ctr}" /radio.mp3 || return 1
    stream_has_audio "${ctr}" /radio.opus || return 1

    # myMPD answers on the ingress port
    page=$(docker exec "${MOCK}" python3 -c '
import gzip, sys, urllib.request
body = urllib.request.urlopen(sys.argv[1], timeout=10).read()
if body[:2] == b"\x1f\x8b":  # myMPD serves its files gzip compressed
    body = gzip.decompress(body)
print(body.decode())
' "http://$(addon_ip "${ctr}"):8099/") || return 1
    grep -i 'mympd' <<< "${page}" > /dev/null || {
        echo "myMPD did not serve its web interface" >&2
        return 1
    }

    # Behind ingress, redirects (e.g. to the "no cover" placeholder) keep the
    # ingress path
    location=$(docker exec "${MOCK}" python3 -c '
import http.client, sys
conn = http.client.HTTPConnection(sys.argv[1], 8099, timeout=10)
conn.request("GET", "/albumart-thumb?offset=0&uri=tone-a.wav",
             headers={"X-Ingress-Path": "/api/hassio_ingress/test"})
print(conn.getresponse().getheader("Location", ""))
' "$(addon_ip "${ctr}")") || return 1
    [[ "${location}" == /api/hassio_ingress/test/assets/* ]] || {
        echo "redirect without the ingress path: '${location}'" >&2
        return 1
    }

    # Data kept by MPD: a stored playlist and the crossfade setting
    mpd "${ctr}" 'playlistadd "upgrade_test" "tone-a.wav"' 'crossfade 3' > /dev/null || return 1

    # A DJ takes over the public mount. It sends its own audio (silent MP3
    # frames in real time): the MPD stream would move to the DJ mount itself.
    docker exec -d "${MOCK}" python3 -c '
import base64, socket, sys, time
host, password = sys.argv[1], sys.argv[2]
# MPEG-1 Layer III, 128 kbps, 44.1 kHz, stereo: 417 bytes, 26.1 ms per frame
frame = bytes([0xFF, 0xFB, 0x90, 0x64]) + bytes(413)
dj = socket.create_connection((host, 8000))
auth = base64.b64encode(f"source:{password}".encode()).decode()
dj.sendall((f"SOURCE /radio.mp3 HTTP/1.0\r\nAuthorization: Basic {auth}\r\n"
            "Content-Type: audio/mpeg\r\nIce-Name: test DJ\r\n\r\n").encode())
print("live:", dj.recv(1024), flush=True)
while True:
    dj.sendall(frame * 38)
    time.sleep(0.99)
' "$(addon_ip "${ctr}")" "${live_password}"
    for _ in $(seq 20); do
        docker exec "${ctr}" curl -fs http://127.0.0.1:8000/status-json.xsl \
            | jq -e '[.icestats.source] | flatten | map(select(.listenurl // "" | endswith("/radio.mp3"))) | length > 0' \
                > /dev/null && break
        sleep 1
    done
    docker exec "${ctr}" curl -fs http://127.0.0.1:8000/status-json.xsl \
        | jq -e '[.icestats.source] | flatten | map(select(.listenurl // "" | endswith("/radio.mp3"))) | length > 0' \
            > /dev/null || {
        echo "the live DJ did not take over /radio.mp3" >&2
        docker exec "${ctr}" curl -fs http://127.0.0.1:8000/status-json.xsl >&2
        return 1
    }
    stream_has_audio "${ctr}" /radio.mp3 || return 1
    docker exec "${MOCK}" pkill -f 'test DJ' || true

    # Icecast admin works with the generated password
    docker exec "${ctr}" curl -fs -o /dev/null \
        -u "admin:$(cat "${WORK_DIR}/admin_password")" http://127.0.0.1:8000/admin/stats
}

verify_data() {
    local ctr="${1}"
    mpd "${ctr}" listplaylists | grep -x 'playlist: upgrade_test' > /dev/null || {
        echo "stored playlist lost" >&2
        return 1
    }
    mpd "${ctr}" status | grep -x 'xfade: 3' > /dev/null || {
        echo "crossfade setting lost" >&2
        return 1
    }
    [[ "$(docker exec "${ctr}" cat /data/mympd/state/default/jukebox_mode)" == "1" ]] || {
        echo "myMPD jukebox setting lost" >&2
        return 1
    }
    docker exec "${ctr}" curl -fs -o /dev/null \
        -u "admin:$(cat "${WORK_DIR}/admin_password")" http://127.0.0.1:8000/admin/stats \
        || return 1
    stream_has_audio "${ctr}" /radio.mp3
}
