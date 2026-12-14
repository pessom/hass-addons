# Home Assistant Add-on: Liquidsoap

Your own internet radio station. [Liquidsoap](https://www.liquidsoap.info/)
plays your music from the Home Assistant media folder, with crossfades,
loudness normalization, jingles, a schedule and live DJ shows, and
[Icecast](https://icecast.org/) streams it to any player, browser or smart
speaker.

## Installation

1. Add the repository `https://github.com/pessom/hass-addons` in
   **Settings → Add-ons → Add-on Store → ⋮ → Repositories**.
2. Install the **Liquidsoap** add-on.
3. Put audio files (MP3, FLAC, Ogg, Opus, AAC/M4A, WAV, ...) in
   `/media/radio/music`, for example with the **Samba share** add-on, the
   **File editor** add-on or **Media → Local media → Manage** in Home Assistant.
4. Start the add-on and open the **Log** tab: it shows the generated Icecast
   admin password, live DJ password and API token.
5. Listen on `http://<home-assistant>:8000/radio.mp3`.

## Configuration

| Option | Description |
|---|---|
| `log_level` | `debug`, `info`, `warning` or `error`. |
| `station_name`, `station_description`, `station_genre` | Station details sent to listeners. |
| `music_folder` | Folder with the main playlist, including subfolders. Default `radio/music` (see [Folders](#folders)). |
| `playlist_mode` | `randomize` (shuffle, every track once per round), `normal` (in order) or `random`. |
| `crossfade` | Crossfade between tracks in seconds, `0` to disable. |
| `normalize` | Even out the loudness between tracks. |
| `jingles` | `enabled`, `folder` (default `radio/jingles`) and `every`: one jingle every N tracks. |
| `live` | `enabled` and `password` of the live DJ input (see below). |
| `schedule` | Playlists by time of day (see below). |
| `streams` | `mp3_bitrate`; `aac`/`aac_bitrate` and `opus`/`opus_bitrate` for extra streams. |
| `admin_password` | Icecast web admin password (user `admin`). |
| `source_password` | Password Liquidsoap uses to stream to Icecast. |
| `api_token` | Token of the HTTP API. |
| `max_listeners` | Maximum listeners per stream, default 100. |
| `custom_script` | Run your own Liquidsoap script (see below). |

Passwords and the API token left empty are generated on the first start,
kept in the add-on data (so they survive restarts, updates and are part of
backups) and printed in the log on every start. Set them in the options to
use your own.

### Folders

`music_folder`, `jingles.folder` and the `folder` of schedule entries accept:

| Value | Folder |
|---|---|
| `radio/music` (relative) | `/media/radio/music`: the Home Assistant media folder, including network storage added in **Settings → System → Storage** |
| `/media/...` | the same, written as an absolute path |
| `/share/...` | the shared add-on folder, e.g. `/share/radio/jingles` |
| `/config/...` | this add-on's config folder (`/addon_configs/<slug>_liquidsoap_hass`), e.g. `/config/jingles` |

Other locations are refused at start. The add-on only reads these folders.
New files are picked up within 5 minutes.

### Schedule

Each entry plays a folder during a time slot; outside of every slot the main
playlist plays:

```yaml
schedule:
  - name: morning
    folder: radio/morning
    start: "06:00"
    end: "10:00"
    days: mon-fri
  - name: night
    folder: radio/chill
    mode: normal
    start: "23:00"
    end: "06:00"
```

- `name`: lowercase letters, digits and `_`; `music` is the main playlist.
- `folder`: as described in [Folders](#folders).
- `start`/`end`: `HH:MM` in the Home Assistant time zone; `24:00` is midnight.
  A slot that ends before it starts runs over midnight.
- `days` (optional): `mon`..`sun`, ranges and lists, e.g. `mon-fri`, `sat,sun`.
- `mode` (optional): playlist mode of this folder, default `playlist_mode`.
- Several entries may use the same `name` for different slots; the first
  entry sets its folder.

The playlist switches at the end of the current track.

### Live DJ

With `live.enabled`, DJ software such as [BUTT](https://danielnoethen.de/butt/)
or [Mixxx](https://mixxx.org/) can go live:

| Setting | Value |
|---|---|
| Server type | Icecast |
| Address / port | `<home-assistant>` / `8005` |
| Mount | `live` |
| User | `source` |
| Password | the live password from the log or options |

The live show takes over at once and the playlist resumes when the DJ
disconnects. Opening `http://<home-assistant>:8005/` in a browser shows
whether a DJ is on air and these settings (without the password).

## Streams

| URL | Format |
|---|---|
| `http://<home-assistant>:8000/radio.mp3` | MP3 (always on) |
| `http://<home-assistant>:8000/radio.aac` | AAC (`streams.aac`) |
| `http://<home-assistant>:8000/radio.opus` | Opus in Ogg (`streams.opus`) |

`http://<home-assistant>:8000/` shows the Icecast status page and listeners;
the admin pages are under `/admin/` (user `admin`).

To play the station on a Home Assistant media player:

```yaml
action: media_player.play_media
target:
  entity_id: media_player.kitchen
data:
  media_content_id: http://homeassistant.local:8000/radio.mp3
  media_content_type: music
```

## HTTP API

The API listens on port 8010. Every request except `/api/health` needs the
API token, as an `Authorization: Bearer <token>` header or a `token` query
parameter.

| Request | Description |
|---|---|
| `GET /api/status` | Now playing (`artist`, `title`, `album`, `filename`), current playlist, playlists, live state, queue length. |
| `POST /api/skip` | Skip the current track. |
| `POST /api/queue?file=<path>` | Play a file next: a path inside `/media` (relative, e.g. `radio/music/song.mp3`), an absolute path in `/media`, `/share` or `/config`, or an `http(s)` URL. |
| `POST /api/playlist?name=<name>` | Play a playlist (`music` or a schedule name) until it is reset; `name=auto` follows the schedule again. Add `skip=true` to switch at once. The choice is kept across restarts. |
| `GET /api/health` | Health check, no token. |

Home Assistant example (`configuration.yaml`, token in `secrets.yaml`):

```yaml
rest:
  - resource: http://localhost:8010/api/status
    headers:
      Authorization: !secret radio_api_auth   # "Bearer <token>"
    scan_interval: 10
    sensor:
      - name: Radio now playing
        value_template: "{{ value_json.now_playing.artist }} - {{ value_json.now_playing.title }}"
        json_attributes:
          - playlist
          - live
          - queue

rest_command:
  radio_skip:
    url: http://localhost:8010/api/skip
    method: POST
    headers:
      Authorization: !secret radio_api_auth
  radio_playlist:
    url: "http://localhost:8010/api/playlist?name={{ name }}&skip=true"
    method: POST
    headers:
      Authorization: !secret radio_api_auth
```

Then call `rest_command.radio_playlist` with `name: morning` from a script,
automation or dashboard button.

## Custom script

Enable `custom_script` to run `radio.liq` from the add-on config folder
(`/addon_configs/<slug>_liquidsoap_hass/radio.liq`, reachable with the Samba
or File editor add-on). It is created from the default script on the first
start and is never overwritten, so it can use anything Liquidsoap offers
(see the [Liquidsoap documentation](https://www.liquidsoap.info/doc-2.4.7/)).
The options are still turned into `/run/liquidsoap/config.json` and
`/run/liquidsoap/streams.liq`, which the script may use.

Add-on updates do not change your script: compare it with the new default
script in the add-on repository when updating.

## Ports

| Port | Description |
|---|---|
| 8000 | Icecast: streams, status page and web admin |
| 8005 | Live DJ input and DJ info page (only with `live.enabled`) |
| 8010 | HTTP control API |

Disable a port in the **Network** section if you do not need it outside of
Home Assistant. Home Assistant can still reach the add-on by its hostname,
shown on the add-on **Info** page (e.g. `http://xxxxxxxx-liquidsoap-hass:8010`
instead of `http://localhost:8010` in the examples above).

## Data

The add-on keeps the generated passwords and the playlist chosen with the
API in its data folder. Music in `/media` and `/share` is not part of the
add-on backup; files in its config folder (`/config`) are.
