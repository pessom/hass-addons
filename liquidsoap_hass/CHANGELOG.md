<!-- https://developers.home-assistant.io/docs/add-ons/presentation#keeping-a-changelog -->

## 2.4.7-ha3

- Fix: schedule entries without `days` were active on Sundays only instead of every day
- Fix: an empty station description or genre was sent to listeners as "null"
- Fix: music on network storage (Settings → System → Storage) could not be read: Liquidsoap now runs as root, like the add-on itself
- A warning in the log when a music folder is not readable

## 2.4.7-ha2

- The live input port (8005) shows a page for DJs in a browser: live state, connection settings for DJ software and links to the stream, instead of "page not found"

## 2.4.7-ha1

- First release: Liquidsoap 2.4.7 radio automation streamed by Icecast 2.5.0
- Playlists from folders in `/media`, `/share` or the add-on config folder, shuffle or in order, crossfade and loudness normalization
- Schedule of playlists by time of day and day of week
- Jingles every N tracks
- Live DJ input that takes over the playlist while connected
- MP3 stream, optional AAC and Opus streams
- HTTP API for Home Assistant: now playing, skip, queue a track, switch playlist
- Passwords and API token are generated on first start and kept in `/data`
- Custom `radio.liq` script for advanced setups
