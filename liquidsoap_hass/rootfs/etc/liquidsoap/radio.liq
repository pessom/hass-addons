# ==============================================================================
# Radio station of the Liquidsoap Home Assistant add-on
#
# init-liquidsoap generates two files from the add-on options on every start:
#   /run/liquidsoap/config.json  settings (folders, schedule, passwords, ...)
#   /run/liquidsoap/streams.liq  Icecast streams (one icecast_stream(...) call each)
#
# With the `custom_script` option enabled the add-on runs radio.liq from its
# config folder (/addon_configs/<slug>/radio.liq) instead of this file. It is
# created as a copy of this file and can be changed freely.
# ==============================================================================

let json.parse (cfg :
  {
    log_level: int,
    station: {name: string, description: string, genre: string},
    icecast: {port: int, password: string},
    playlists: [{name: string, folder: string, mode: string}],
    slots: [{playlist: string, days: [int], start: int, stop: int}],
    crossfade: float,
    normalize: bool,
    jingles: {enabled: bool, folder: string, every: int},
    live: {enabled: bool, port: int, password: string},
    api: {port: int, token: string},
    state_dir: string
  }
) = file.contents("/run/liquidsoap/config.json")

settings.log.stdout := true
settings.log.file := false
settings.log.level := cfg.log_level
settings.server.telnet := false

# Value of an HTTP request header (names are compared case-insensitively)
def request_header(req, name) =
  found =
    list.filter(
      fun (h) -> string.case(lower=true, fst(h)) == name, req.headers
    )
  if list.is_empty(found) then "" else snd(list.hd(found)) end
end

# ── Playlists ────────────────────────────────────────────────────────────────
# One playlist per media folder; "music" (the main folder) is always first.
# New files are picked up when the folder is rescanned (every 5 minutes).
playlists =
  list.map(
    fun (p) ->
      (
        p.name,
        playlist(
          id="playlist_#{p.name}",
          mode=p.mode,
          reload=300,
          reload_mode="seconds",
          p.folder
        )
      ),
    cfg.playlists
  )
playlist_names = list.map(fst, playlists)
main_playlist = snd(list.hd(playlists))

# ── Schedule ─────────────────────────────────────────────────────────────────
# A slot is active on its days (0 = Sunday ... 6 = Saturday, empty = every
# day) between start and stop, in minutes since midnight. A slot whose stop is
# before its start runs over midnight and belongs to the day it starts on.
def slot_active(slot) =
  t = time.local()
  minute = t.hour * 60 + t.min
  today = t.week_day
  yesterday = if today == 0 then 6 else today - 1 end
  def on_day(day) =
    list.is_empty(slot.days) or list.mem(day, slot.days)
  end
  if
    slot.start < slot.stop
  then
    on_day(today) and minute >= slot.start and minute < slot.stop
  else
    (on_day(today) and minute >= slot.start)
  or
    (on_day(yesterday) and minute < slot.stop)
  end
end

# Playlist chosen with the HTTP API: it overrides the schedule until it is
# reset, and is kept across restarts.
state_file = "#{cfg.state_dir}/playlist"
forced =
  ref(
    if
      file.exists(state_file)
    then
      string.trim(file.contents(state_file))
    else
      ""
    end
  )

def set_forced(name) =
  forced := name
  file.write(data=name, state_file)
end

def current_playlist() =
  name = forced()
  if
    name != "" and list.mem(name, playlist_names)
  then
    name
  else
    active = list.filter(slot_active, cfg.slots)
    if list.is_empty(active) then "music" else list.hd(active).playlist end
  end
end

scheduled =
  switch(
    id="schedule",
    track_sensitive=true,
    list.map(fun (p) -> ({current_playlist() == fst(p)}, snd(p)), playlists)
  )

# Requests pushed with the HTTP API play before the playlists; the main
# playlist is the fallback when the scheduled folder has nothing to play.
requests = request.queue(id="requests")
automation =
  fallback(
    id="automation", track_sensitive=true, [requests, scheduled, main_playlist]
  )

# ── Jingles, transitions and loudness ───────────────────────────────────────
automation =
  if
    cfg.jingles.enabled
  then
    jingles =
      playlist(
        id="jingles",
        mode="randomize",
        reload=300,
        reload_mode="seconds",
        cfg.jingles.folder
      )
    (
      rotate(
        id="jingles_rotation",
        weights=[1, cfg.jingles.every],
        [jingles, automation]
      )
    :
      source
    )
  else
    (automation : source)
  end

automation =
  if
    cfg.crossfade > 0.
  then
    (
      crossfade(
        id="crossfade",
        duration=cfg.crossfade,
        fade_in=cfg.crossfade,
        fade_out=cfg.crossfade,
        automation
      )
    :
      source
    )
  else
    automation
  end

automation =
  normalize(id="normalize", enabled=getter(cfg.normalize), automation)

# ── Live DJ ──────────────────────────────────────────────────────────────────
# DJ software connects to the "live" mount with user "source" and the live
# password; the live show takes over at once and the automation resumes when
# it disconnects.
live_on = ref(false)

# A browser opening the live input port gets the live state and the settings
# for DJ software (without the password) instead of an error.
def live_page(req, response) =
  host = r/:[0-9]+$/.replace(fun (_) -> "", request_header(req, "host"))
  host = string.escape.html(if host == "" then "localhost" else host end)
  station = string.escape.html(cfg.station.name)
  state =
    if
      live_on()
    then
      "On air: a DJ is connected"
    else
      "Off air: the playlist is playing"
    end
  response.html(
    "<!DOCTYPE html>
<html lang=\"en\">
<head>
<meta charset=\"utf-8\">
<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">
<title>#{station} - live input</title>
<style>
body { font-family: system-ui, sans-serif; max-width: 40rem; margin: 2rem auto; padding: 0 1rem; color: #222; }
table { border-collapse: collapse; }
td { padding: .3rem 1rem .3rem 0; }
td:first-child { color: #666; }
code { background: #f2f2f2; padding: .1rem .3rem; border-radius: 3px; }
.state { font-weight: bold; }
</style>
</head>
<body>
<h1>#{station}</h1>
<p class=\"state\">#{state}</p>
<h2>Go live</h2>
<p>Connect your DJ software (BUTT, Mixxx, ...) with these settings; the live
show takes over the playlist while it is connected.</p>
<table>
<tr><td>Server type</td><td>Icecast</td></tr>
<tr><td>Address</td><td><code>#{host}</code></td></tr>
<tr><td>Port</td><td><code>#{cfg.live.port}</code></td></tr>
<tr><td>Mount</td><td><code>live</code></td></tr>
<tr><td>User</td><td><code>source</code></td></tr>
<tr><td>Password</td><td>the live password from the add-on log or options</td></tr>
</table>
<h2>Listen</h2>
<p><a href=\"http://#{host}:#{cfg.icecast.port}/radio.mp3\">Stream</a> &middot;
<a href=\"http://#{host}:#{cfg.icecast.port}/\">Icecast status</a></p>
</body>
</html>
"
  )
end

radio =
  if
    cfg.live.enabled
  then
    live =
      input.harbor(
        id="live", port=cfg.live.port, password=cfg.live.password, "live"
      )
    live.on_connect(
      synchronous=true,
      fun (_) ->
        begin
          live_on := true
          log.important(label="live", "Live DJ connected")
        end
    )
    live.on_disconnect(
      synchronous=true,
      fun () ->
        begin
          live_on := false
          log.important(label="live", "Live DJ disconnected")
        end
    )
    # The page and the live input share the port. Liquidsoap fails with "address
    # in use" when both open it at the same moment, so the page is added a second
    # after the live input has started.
    def add_live_page() =
      harbor.http.register(port=cfg.live.port, method="GET", "/", live_page)
      harbor.http.register(port=cfg.live.port, method="GET", "/live", live_page)
    end
    thread.when(
      every=0.5,
      once=true,
      {live.is_up()},
      fun () -> thread.run(delay=1., add_live_page)
    )
    (fallback(id="live_fallback", track_sensitive=false, [live, automation])
    :
      source
    )
  else
    (automation : source)
  end

# Silence when there is nothing to play, so the streams never stop
radio = mksafe(radio)

now_playing = ref([])
radio.on_metadata(synchronous=true, fun (m) -> now_playing := m)

# ── Icecast streams ──────────────────────────────────────────────────────────
def icecast_stream(~stream_id, mount, stream_format) =
  output.icecast(
    id=stream_id,
    host="127.0.0.1",
    port=cfg.icecast.port,
    password=cfg.icecast.password,
    mount=mount,
    name=cfg.station.name,
    description=cfg.station.description,
    genre=cfg.station.genre,
    stream_format,
    radio
  )
end

%include "/run/liquidsoap/streams.liq"

# ── HTTP API ─────────────────────────────────────────────────────────────────
# Requests need the API token, as "Authorization: Bearer <token>" or ?token=.
def authorized(req) =
  request_header(req, "authorization") == "Bearer #{cfg.api.token}"
or
  req.query["token"] == cfg.api.token
end

# body: JSON text from json.stringify (each call may use another record type)
def reply(response, code, body) =
  response.status_code(code)
  response.content_type("application/json; charset=utf-8")
  response.data(body)
end

def station_status() =
  m = now_playing()
  {
    station=cfg.station.name,
    playlist=current_playlist(),
    forced_playlist=forced(),
    playlists=playlist_names,
    live=live_on(),
    queue=requests.length(),
    now_playing=
      {
        artist=m["artist"],
        title=m["title"],
        album=m["album"],
        filename=m["filename"]
      }
  }
end

def api_health(_, response) =
  reply(response, 200, json.stringify({status="ok"}))
end

def api_status(req, response) =
  if
    authorized(req)
  then
    reply(response, 200, json.stringify(station_status()))
  else
    reply(response, 401, json.stringify({error="unauthorized"}))
  end
end

def api_skip(req, response) =
  if
    authorized(req)
  then
    source.skip(automation)
    reply(response, 200, json.stringify({result="skipped"}))
  else
    reply(response, 401, json.stringify({error="unauthorized"}))
  end
end

# file: a path inside /media, /share or /config (relative paths are inside
# /media) or an http(s) URL
def api_queue(req, response) =
  target = req.query["file"]
  uri =
    if
      r/^(\/|https?:\/\/)/.test(target)
    then
      target
    else
      "/media/#{target}"
    end
  is_remote = r/^https?:\/\//.test(uri)
  is_local =
    r/^\/(media|share|config)\//.test(uri)
  and
    not string.contains(substring="..", uri)
  and
    file.exists(uri)
  if
    not authorized(req)
  then
    reply(response, 401, json.stringify({error="unauthorized"}))
  elsif
    target != "" and (is_remote or is_local)
  then
    requests.push.uri(uri)
    reply(response, 200, json.stringify({result="queued", uri=uri}))
  else
    reply(
      response,
      400,
      json.stringify(
        {
          error=
            "file must be an existing file in /media, /share or /config, or an http(s) URL"
        }
      )
    )
  end
end

# name: a playlist name, or "auto" to follow the schedule again;
# skip=true switches at once instead of after the current track
def api_playlist(req, response) =
  name = req.query["name"]
  if
    not authorized(req)
  then
    reply(response, 401, json.stringify({error="unauthorized"}))
  elsif
    name == "auto" or list.mem(name, playlist_names)
  then
    set_forced(if name == "auto" then "" else name end)
    if req.query["skip"] == "true" then source.skip(automation) end
    reply(response, 200, json.stringify({result="ok", playlist=current_playlist()}))
  else
    reply(response, 400, json.stringify({error="unknown playlist", playlists=playlist_names}))
  end
end

harbor.http.register(
  port=cfg.api.port, method="GET", "/api/health", api_health
)
harbor.http.register(
  port=cfg.api.port, method="GET", "/api/status", api_status
)
harbor.http.register(port=cfg.api.port, method="POST", "/api/skip", api_skip)
harbor.http.register(
  port=cfg.api.port, method="POST", "/api/queue", api_queue
)
harbor.http.register(
  port=cfg.api.port, method="POST", "/api/playlist", api_playlist
)
