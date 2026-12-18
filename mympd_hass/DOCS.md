# Home Assistant Add-on: myMPD

An internet radio station you run from a web interface.
[MPD](https://www.musicpd.org/) plays your music library,
[myMPD](https://jcorporation.github.io/myMPD/) manages it from the Home
Assistant sidebar (library, playlists, queue, jukebox, schedule) and
[Icecast](https://icecast.org/) streams it to any player, browser or smart
speaker. A DJ can go live at any time and the listeners follow automatically.

For a fully automated station configured from the add-on options (schedule,
jingles, crossfade and an HTTP API), see the **Liquidsoap** add-on in this
repository.

## Installation

1. Add the repository `https://github.com/pessom/hass-addons` in
   **Settings → Add-ons → Add-on Store → ⋮ → Repositories**.
2. Install the **myMPD** add-on.
3. Put audio files (MP3, FLAC, Ogg, Opus, AAC/M4A, WAV, ...) in
   `/media/radio/music`, for example with the **Samba share** add-on, the
   **File editor** add-on or **Media → Local media → Manage** in Home Assistant.
4. Start the add-on. On the first start it scans the library, enables the
   jukebox and starts playing. The **Log** tab shows the generated passwords.
5. Open **Radio** in the sidebar (or **Open web UI**) and listen on
   `http://<home-assistant>:8100/radio.mp3`.

## Web interface

myMPD opens in the Home Assistant sidebar and uses the Home Assistant login.
Everything is managed there:

- **Browse** the library by folder, album, artist or tags, and search.
- **Queue**: play, skip, reorder, crossfade, random and repeat modes.
- **Playlists**: create and edit playlists; **smart playlists** fill
  themselves from tags (e.g. a genre or the newest songs).
- **Jukebox** (Queue → Jukebox): keeps adding random songs or albums, from
  the whole library or a playlist, so the station never stops. It is enabled
  on the first start.
- **Timers** (main menu → Timers): start a playlist at a given time and on
  given days, e.g. a morning playlist on weekdays at 07:00. This is the
  station schedule.
- **Update database** after adding music outside of `/media` (new files in
  `/media` are found automatically; network storage may need an update).

The settings, playlists, smart playlists, timers and the queue are kept in
the add-on data, so they survive restarts and updates and are part of
backups.

## Configuration

| Option | Description |
|---|---|
| `log_level` | `debug`, `info`, `warning` or `error`. Icecast logs only warnings and errors, except with `debug`. |
| `music_folder` | Music library. Default `radio/music` (see below). |
| `station_name`, `station_description`, `station_genre` | Station details sent to listeners. |
| `replaygain` | Even out the loudness with ReplayGain tags: `off`, `track`, `album` or `auto`. |
| `streams` | `mp3_bitrate`; `opus` and `opus_bitrate` for an extra Opus stream. |
| `live` | `enabled` and `password` of the live DJ (see below). |
| `mpd_password` | MPD password, for MPD clients and the Home Assistant MPD integration. |
| `admin_password` | Icecast web admin password (user `admin`). |
| `source_password` | Icecast password (user `source`) for extra sources on other mount points. The add-on itself does not need it. |
| `max_listeners` | Maximum listeners per stream, default 100. |

Passwords left empty are generated on the first start, kept in the add-on
data and printed in the log on every start. Set them in the options to use
your own.

`music_folder` accepts a path relative to `/media` (e.g. `radio/music`), or an
absolute path in `/media` (including network storage added in **Settings →
System → Storage**), `/share` or `/config` (this add-on's config folder,
`/addon_configs/<slug>_mympd_hass`). Other locations are refused at start. The
add-on only reads the library.

## Streams

| URL | Format |
|---|---|
| `http://<home-assistant>:8100/radio.mp3` | MP3, with live DJ takeover |
| `http://<home-assistant>:8100/radio.opus` | Opus in Ogg (`streams.opus`), playlist only |

`8100` is the default host port of Icecast; change it in the **Network**
section. `http://<home-assistant>:8100/` shows the Icecast status page and
listeners; the admin pages are under `/admin/` (user `admin`).

To play the station on a Home Assistant media player:

```yaml
action: media_player.play_media
target:
  entity_id: media_player.kitchen
data:
  media_content_id: http://homeassistant.local:8100/radio.mp3
  media_content_type: music
```

## Live DJ

With `live.enabled`, DJ software such as [BUTT](https://danielnoethen.de/butt/)
or [Mixxx](https://mixxx.org/) goes live on the public mount:

| Setting | Value |
|---|---|
| Server type | Icecast |
| Address / port | `<home-assistant>` / `8100` (the Icecast host port) |
| Mount | `radio.mp3` |
| User | `source` |
| Password | the live password from the log or options |
| Format | MP3, 44.1 kHz, stereo (like the playlist stream) |

The listeners of `/radio.mp3` move to the DJ at once and back to the
playlist when the DJ disconnects. MPD keeps playing meanwhile; pause it in
myMPD if the playlist should continue where it was.

## Home Assistant MPD integration

The [MPD integration](https://www.home-assistant.io/integrations/mpd/) adds a
media player for the station (play, pause, next, volume, playlists) for
dashboards and automations:

- **Host**: the add-on hostname from the add-on **Info** page (e.g.
  `xxxxxxxx-mympd-hass`)
- **Port**: `6600`
- **Password**: the MPD password from the log or options

Port 6600 does not need to be enabled in the **Network** section for Home
Assistant; enable it only for MPD clients on other devices (e.g. MPDroid,
Cantata, ncmpcpp).

## Ports

| Port | Default | Description |
|---|---|---|
| 8000 | 8100 | Icecast: streams, live DJ input, status page and web admin |
| 6600 | off | MPD protocol for MPD clients outside of Home Assistant |
| 8099 | off | myMPD without the Home Assistant login: anyone who can reach the port can control the station |

## Data

The add-on keeps the MPD database, playlists, queue and state, the myMPD
settings, and the generated passwords in its data folder. The myMPD image
cache is not part of backups. Music in `/media` and `/share` is not part of
the add-on backup; files in its config folder (`/config`) are.
