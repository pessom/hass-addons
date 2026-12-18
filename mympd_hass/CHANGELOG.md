<!-- https://developers.home-assistant.io/docs/add-ons/presentation#keeping-a-changelog -->

## 25.1.1-ha4

- Fix: errors in the log on every song ("error setting shout metadata", "legacy ... metadata update command") and no song titles in the Opus stream: MPD serves its streams locally over HTTP and Icecast relays them with the song titles inside the stream
- `source_password` is no longer used by MPD: it is only needed for extra sources on other mount points

## 25.1.1-ha3

- Fix: music on network storage (Settings → System → Storage) could not be read ("Permission denied"): MPD and myMPD now run as root, like the add-on itself
- A clear warning in the log when the music folder is missing or not readable
- Fix: missing covers in the sidebar (ingress) showed broken images: nginx in front of myMPD adds the ingress path to its redirects (e.g. to the "no cover" placeholder)
- Fix: listeners did not see the song titles ("error setting shout metadata"): MPD streams to a local Icecast port that accepts its title updates

## 25.1.1-ha2

- Fix: the add-on was restarted every few minutes while MPD did not play (e.g. an empty library): the health check now requires the MPD stream only during playback
- Quieter log: Icecast logs only warnings and errors, except with `log_level: debug`

## 25.1.1-ha1

- First release: myMPD 25.1.1 web interface for MPD 0.24.20, streamed by Icecast 2.5.0 (Alpine 3.24)
- Music library from `/media`, `/share` or the add-on config folder
- myMPD in the Home Assistant sidebar (ingress): library, playlists, smart playlists, queue, jukebox, timers for a schedule
- MP3 stream, optional Opus stream
- Live DJ takeover on the public mount, with automatic return to the playlist
- MPD port for the Home Assistant MPD integration
- Database, playlists, queue and myMPD settings are kept in `/data`; passwords are generated on first start
- The library is scanned and playback starts on the first start (jukebox mode)
