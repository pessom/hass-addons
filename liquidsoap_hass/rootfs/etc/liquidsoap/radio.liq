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
def icecast_stream(~id, mount, encoder) =
  output.icecast(
    id=id,
    host="127.0.0.1",
    port=cfg.icecast.port,
    password=cfg.icecast.password,
    mount=mount,
    name=cfg.station.name,
    description=cfg.station.description,
    genre=cfg.station.genre,
    encoder,
    radio
  )
end

%include "/run/liquidsoap/streams.liq"

# ── HTTP API ─────────────────────────────────────────────────────────────────
# Requests need the API token, as "Authorization: Bearer <token>" or ?token=.
def request_header(request, name) =
  found =
    list.filter(
      fun (h) -> string.case(lower=true, fst(h)) == name, request.headers
    )
  if list.is_empty(found) then "" else snd(list.hd(found)) end
end

def authorized(request) =
  request_header(request, "authorization") == "Bearer #{cfg.api.token}"
or
  request.query["token"] == cfg.api.token
end

def reply(response, code, data) =
  response.status_code(code)
  response.json(data)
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
  reply(response, 200, {status="ok"})
end

def api_status(request, response) =
  if
    authorized(request)
  then
    reply(response, 200, station_status())
  else
    reply(response, 401, {error="unauthorized"})
  end
end

def api_skip(request, response) =
  if
    authorized(request)
  then
    source.skip(automation)
    reply(response, 200, {result="skipped"})
  else
    reply(response, 401, {error="unauthorized"})
  end
end

# file: a path inside /media, /share or /config (relative paths are inside
# /media) or an http(s) URL
def api_queue(request, response) =
  target = request.query["file"]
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
    not authorized(request)
  then
    reply(response, 401, {error="unauthorized"})
  elsif
    target != "" and (is_remote or is_local)
  then
    requests.push.uri(uri)
    reply(response, 200, {result="queued", uri=uri})
  else
    reply(
      response,
      400,
      {
        error=
          "file must be an existing file in /media, /share or /config, or an http(s) URL"
      }
    )
  end
end

# name: a playlist name, or "auto" to follow the schedule again;
# skip=true switches at once instead of after the current track
def api_playlist(request, response) =
  name = request.query["name"]
  if
    not authorized(request)
  then
    reply(response, 401, {error="unauthorized"})
  elsif
    name == "auto" or list.mem(name, playlist_names)
  then
    set_forced(if name == "auto" then "" else name end)
    if request.query["skip"] == "true" then source.skip(automation) end
    reply(response, 200, {result="ok", playlist=current_playlist()})
  else
    reply(response, 400, {error="unknown playlist", playlists=playlist_names})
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
