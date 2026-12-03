# AI-RJ playout engine (Liquidsoap 2.2.x, pinned image savonet/liquidsoap:v2.2.4)
#
# Source priority, highest first (each level falls through to the next when unavailable):
#   1. live      harbor input "live" (presenter / caller), behind an optional broadcast delay with
#                a dump control (ENG-084, ENG-085)
#   2. guard     the programmed chain below, made unavailable by blank.strip after BLANK_MAX_S of
#                silence so the emergency rotation takes over (ENG-066)
#        programmed = queue "urgent" (orchestrator: urgent announcements, next track boundary)
#                   -> queue "radio" (orchestrator, over telnet)
#                   -> client program feed (optional: CLIENT_FEED_URL and/or harbor mount "client")
#                   -> safe playlist
#   3. emergency station-ID jingles (EMERGENCY_DIR) rotated with a second safe playlist
#   4. mksafe    last resort, so the output never stops
# Then: loudness hardening (LUFS normalize -> glue compressor -> limiter -> ceiling) and the outputs: Icecast MP3,
# Icecast AAC-LC, HLS (ENG-090, ENG-091). Every item that starts on air is POSTed to the API
# (ENG-093) from a background thread so a slow or dead API never touches the audio.
#
# Telnet (port 1234, internal only, no auth -- see k8s/07-networkpolicy.yaml):
#   radio.push <uri> / radio.queue         orchestrator queue (unchanged); request.on_air (global)
#   urgent.push <uri> / urgent.queue       urgent announcements: air at the next track boundary,
#                                          above "radio", even in safe mode; never cut a song
#   radio.skip                             (built-in) skip the current queue item
#   airj.skip                              same, via the source's skip() method (always present)
#   airj.safe_mode on|off                  skip the queue; play client feed / safe playlist
#   airj.emergency on|off                  force the emergency rotation now
#   airj.dump                              dump the delayed live audio (cut it before it airs)
#   airj.rearm                             allow the live input on air again after a dump
#   airj.remove <rid> [<rid> ...]          drop queued requests (orchestrator: Safe mode / Mute RJ)
#   airj.status                            one-line state summary
#   live.stop                              (built-in harbor command) disconnect the live source
# Role PLAYOUT_ROLE=standby runs the same script as a hot standby (no harbor, no API posts, no
# HLS, mounts standby.mp3/standby.aac); Icecast falls listeners back to it (icecast.xml.tmpl).

settings.log.level.set(3)
# Only for local tests as root; the official Docker image already runs as a non-root user.
settings.init.allow_root.set(environment.get(default="false", "LIQ_ALLOW_ROOT") == "true")
settings.server.telnet.set(true)
settings.server.telnet.bind_addr.set("0.0.0.0")
settings.server.telnet.port.set(1234)

def env_or(name, default) =
  environment.get(default=default, name)
end

# NAME, or the contents of the file named by NAME_FILE (Docker/Kubernetes secrets, ENG-099).
def secret(name, default) =
  path = env_or(name ^ "_FILE", "")
  if path != "" and file.exists(path) then
    string.trim(file.contents(path))
  else
    env_or(name, default)
  end
end

def env_flag(name, default) =
  env_or(name, default) == "true"
end

role = env_or("PLAYOUT_ROLE", "primary")
standby = role == "standby"

ic_host = env_or("ICECAST_HOST", "127.0.0.1")
ic_port = int_of_string(env_or("ICECAST_PORT", "8000"))
ic_pass = secret("ICECAST_SOURCE_PASSWORD", "hackme")
safe_dir = env_or("SAFE_DIR", "/data/safe")
emergency_dir = env_or("EMERGENCY_DIR", "/data/jingles")
blank_max = float_of_string(env_or("BLANK_MAX_S", "5."))
blank_threshold = float_of_string(env_or("BLANK_THRESHOLD_DB", "-45."))
mp3_mount = env_or("MP3_MOUNT", if standby then "standby.mp3" else "live.mp3" end)
aac_mount = env_or("AAC_MOUNT", if standby then "standby.aac" else "live.aac" end)
aac_enabled = env_flag("AAC_ENABLED", "true")
hls_dir = env_or("HLS_DIR", "")
hardening = env_flag("AUDIO_HARDENING", "true")
now_playing_url = if standby then "" else env_or("NOW_PLAYING_URL", "") end
internal_token = secret("INTERNAL_TOKEN", "")
harbor_enabled = env_flag("HARBOR_ENABLED", "true") and not standby
harbor_port = int_of_string(env_or("HARBOR_PORT", "8005"))
harbor_pass = secret("HARBOR_PASSWORD", "hackme-live")
delay_s = float_of_string(env_or("BROADCAST_DELAY_S", "7."))
# MUSIC_SOURCE=mirror: the orchestrator READS the live stream (its RJ / song state); no "client" fallback
# source is built even when CLIENT_FEED_URL is set. Its audio airs only through the relay switch (5b).
music_source = env_or("MUSIC_SOURCE", "library")
client_url = if music_source == "mirror" then "" else env_or("CLIENT_FEED_URL", "") end
# ...except as the listeners' choice: the console's "Listeners & RJ see: Live stream | On air" switch
# (airj.relay on|off) puts the live stream itself on air (on) or our own station (off). The orchestrator
# re-applies the console setting, so a restart only plays RELAY_DEFAULT for a few seconds.
relay_url = if music_source == "mirror" and not standby then env_or("CLIENT_FEED_URL", "") else "" end
relay_on = ref(env_flag("RELAY_DEFAULT", "true"))
relay_built = relay_url != ""
# Automatic AI-RJ takeover (AIRJ-127): the orchestrator reads `airj.inputs` - is the live stream / studio input
# connected, and has it been silent for TAKEOVER_SILENCE_S?
takeover_silence_s = float_of_string(env_or("TAKEOVER_SILENCE_S", "20."))
relay_silent = ref(false)
live_silent = ref(false)
relay_ready = ref(fun () -> false)
live_connected = ref(fun () -> false)
client_harbor = env_flag("CLIENT_HARBOR_ENABLED", "false") and not standby
client_pass = secret("CLIENT_HARBOR_PASSWORD", harbor_pass)
# Select flow (orchestrator MUSIC_SOURCE=select): an instrumental bed loops while nobody has picked a song;
# a queued talk or song cuts in at once and the bed comes back when the queue is empty.
wait_bed_dir = env_or("WAIT_BED_DIR", "")

# Operator state, flipped over telnet (the API/admin console can drive these).
safe_mode = ref(false)
emergency_forced = ref(false)
live_dumped = ref(false)

def tag(kind, s) =
  metadata.map(fun (_) -> [("rj_kind", kind)], s)
end

# 1) Main queue, filled by the orchestrator (id "radio" is what playout.py talks to)
radio = request.queue(id="radio")
queue_gate = switch(id="queue_gate", track_sensitive=true, [({not safe_mode()}, radio)])
# Urgent announcements: highest programmed priority, deliberately NOT gated by safe mode.
urgent = request.queue(id="urgent")
# Track-sensitive in both branches below: an urgent item waits for the current song/segment to
# end and never cuts it.

# 2) Safe playlist (fallible on its own; mksafe at the very end keeps the output alive)
safe = tag("safe", playlist(id="safe", mode="randomize", reload_mode="watch", safe_dir))

# 3) Optional client program feed (keeps the existing FM flow): relayed when the queue is empty,
#    before the safe playlist. Pull (CLIENT_FEED_URL) and/or push (harbor mount "client").
#    The pull runs behind buffer(), on its own clock: a stalled or misbehaving remote stream then only
#    drains the buffer (the station falls back to the safe playlist) instead of freezing the output
#    clock. Without it a feed stall once left the outputs silent with Liquidsoap at 100% CPU and
#    Icecast dropping the mounts on socket timeout.
client_pull =
  if client_url != "" then
    [tag("client", buffer(id="client_buf", fallible=true, buffer=3., max=20.,
                          input.http(id="client_http", client_url)))]
  else
    []
  end
client_push =
  if client_harbor then
    [tag("client", input.harbor(id="client", port=harbor_port, password=client_pass, "client"))]
  else
    []
  end
clients = list.append(client_pull, client_push)

programmed =
  if list.length(clients) > 0 then
    # A relayed feed has no track ends, so leave it as soon as the queue has audio again.
    # Side effect: a safe-playlist song may be cut when the queue refills (acceptable: filler).
    scheduled = fallback(id="scheduled", track_sensitive=true, [urgent, queue_gate])
    fallback(id="station", track_sensitive=false,
             [scheduled, fallback(id="client_or_safe", track_sensitive=false,
                                   list.append(clients, [safe]))])
  elsif wait_bed_dir != "" then
    scheduled = fallback(id="scheduled", track_sensitive=true, [urgent, queue_gate])
    bed = tag("bed", playlist(id="bed", mode="randomize", reload_mode="watch", wait_bed_dir))
    fallback(id="station", track_sensitive=false, [scheduled, bed, safe])
  else
    # Original behaviour: switch only at track boundaries, never cut a song.
    fallback(id="station", track_sensitive=true, [urgent, queue_gate, safe])
  end

# 4) Dead-air guard (ENG-066): after BLANK_MAX_S of silence the programmed chain becomes
#    unavailable (blank.strip keeps consuming it, and hands back as soon as there is sound).
#    With a relayed client feed the guard is off by default (FEED_BLANK_GUARD=false): a live feed has
#    its own short silences between tracks, and switching that feed out to the emergency rotation
#    twice froze the output clock (Liquidsoap at 100% CPU, Icecast dropped the mounts). A feed that
#    goes down still falls back to the safe playlist (client_or_safe above); the watchdog in 7b
#    restarts the process if the output ever stalls anyway.
feed_blank_guard = env_flag("FEED_BLANK_GUARD", "false")
guarded =
  if (list.length(clients) > 0 or wait_bed_dir != "") and not feed_blank_guard then
    programmed
  else
    blank.strip(id="blank_guard", max_blank=blank_max, threshold=blank_threshold, programmed)
  end
guard_gate = switch(id="guard_gate", track_sensitive=false, [({not emergency_forced()}, guarded)])
jingles = playlist(id="jingles", mode="randomize", reload_mode="watch", emergency_dir)
safe_backup = playlist(id="safe_backup", mode="randomize", reload_mode="watch", safe_dir)
emergency = tag("emergency", rotate(id="emergency", weights=[1, 3], [jingles, safe_backup]))

# 5) Live input with broadcast delay + dump (ENG-084, ENG-085)
live_sources =
  if harbor_enabled then
    live_raw = input.harbor(id="live", port=harbor_port, password=harbor_pass, "live")
    live_raw = blank.detect(id="live_silence", max_blank=takeover_silence_s, threshold=blank_threshold,
                            on_noise=fun () -> live_silent := false,
                            fun () -> live_silent := true, live_raw)
    live_connected := fun () -> live_raw.is_ready()
    # buffer() starts playing only once delay_s of audio is buffered, so everything airs delay_s
    # late; a dump cuts the delayed audio before it is heard.
    live_delayed =
      if delay_s > 0. then
        buffer(id="live_delay", fallible=true, buffer=delay_s, max=delay_s + 3., live_raw)
      else
        live_raw
      end
    # While dumped, a dummy output drains the delay buffer in real time so the dumped audio is
    # discarded instead of airing after airj.rearm (re-arm only after >= BROADCAST_DELAY_S).
    ignore(output.dummy(id="live_drain", fallible=true,
                        switch(track_sensitive=false, [({live_dumped()}, live_delayed)])))
    live_on_air = switch(id="live_gate", track_sensitive=false,
                         [({not live_dumped()}, live_delayed)])
    # A silent / muted caller falls back to programming after 10 s.
    [tag("live", blank.strip(id="live_blank", max_blank=10., threshold=blank_threshold, live_on_air))]
  else
    []
  end

# 5b) Mirror flow: the live stream relayed while the console says "Live stream". Our queue is not
#     pulled meanwhile (it resumes where it was on "On air"); a feed that drops falls back to our station.
station_out =
  if relay_url != "" then
    # blank.detect sits on the pulled stream (inside the buffer), so silence is seen even while our
    # station is on air and the relay is not
    relay_in = blank.detect(id="relay_silence", max_blank=takeover_silence_s, threshold=blank_threshold,
                            on_noise=fun () -> relay_silent := false,
                            fun () -> relay_silent := true,
                            input.http(id="relay_http", relay_url))
    relay_ready := fun () -> relay_in.is_ready()
    relay = tag("client", buffer(id="relay_buf", fallible=true, buffer=3., max=20., relay_in))
    fallback(id="relay_or_station", track_sensitive=false,
             [switch(id="relay_gate", track_sensitive=false, [({relay_on()}, relay)]), guard_gate])
  else
    guard_gate
  end

air = fallback(id="air", track_sensitive=false, list.append(live_sources, [station_out, emergency]))
air = mksafe(air)

# 6) Loudness hardening (ENG-066, AC: on-air loudness within -20..-12 LUFS at all times).
#    Every source is already file-normalised to -16 LUFS (music cache, rendered items, safe playlist,
#    emergency jingles: rj_poc.FINAL_LUFS / scripts/make_station_assets.py), so this stage only rides
#    what file normalisation cannot fix (live input, client feed, odd files) and holds the sum near
#    LOUDNESS_TARGET_LUFS (default -15, the middle of the AC window):
#    - normalize in LUFS (3 s window = EBU short-term), +/-6 dB, frozen below -40 (silence/pauses);
#    - RMS glue compressor (2:1 above -20) with +2 dB make-up, so compression does not pull the
#      level down (the old peak-mode 3:1 at -18 dBFS sat the output at -19.5..-20.2 LUFS);
#    - fast limiter at -3 dBFS, then a hard ceiling at -1.5 dBFS (clip of the rare overshoot the
#      limiter's attack lets through; about 1 sample in 100 000 on the test material).
#    Offline harness on the drill material (song, speech, 30 s silence, emergency rotation):
#    old chain I -19.5 LUFS, short-term p5 -20.6; this chain I -15.4, short-term p5..p95 -17.2..-14.8.
loudness_target = float_of_string(env_or("LOUDNESS_TARGET_LUFS", "-15."))
air =
  if hardening then
    s = normalize(id="agc", target=loudness_target, lufs=true, window=3., gain_min=-6., gain_max=6.,
                  threshold=-40., air)
    s = compress(id="glue", attack=20., release=300., ratio=2., threshold=-20., window=0.3, gain=2., s)
    s = compress(id="limiter", attack=1., release=50., ratio=20., threshold=-3., s)
    # amplify -> clip at +/-1.0 -> amplify back: a hard ceiling at -1.5 dBFS (10^(-1.5/20) = 0.841)
    amplify(0.841, clip(amplify(1.189, s)))
  else
    air
  end

# 7) Log + notify what goes to air (ENG-093). Never blocks the audio thread.
def post_now_playing(m) =
  if now_playing_url != "" then
    body = json.stringify({
      title=m["title"], artist=m["artist"], rj_kind=m["rj_kind"], rid=m["rid"], role=role
    })
    def send() =
      try
        resp = http.post(
          headers=[("Content-Type", "application/json"), ("X-Internal-Token", internal_token)],
          data=body, now_playing_url)
        log(level=4, "now-playing POST -> #{resp.status_code}")
      catch err do
        log(level=2, "now-playing POST failed (audio unaffected): #{err}")
      end
    end
    thread.run(fast=false, send)
  end
end

# 7b) Output watchdog: the source clock time of `air` advances while audio is produced. If it stops
#     for STALL_EXIT_S (default 30 s), exit so the container restart policy brings the station back
#     in seconds instead of leaving listeners on a dead mount. 0 disables it.
stall_exit_s = float_of_string(env_or("STALL_EXIT_S", "30."))
if stall_exit_s > 0. then
  last_t = ref(0.)
  last_wall = ref(time())
  def watchdog() =
    t = air.time()
    if t != last_t() then
      last_t := t
      last_wall := time()
    elsif time() - last_wall() > stall_exit_s then
      log(level=1, "WATCHDOG: no audio produced for #{stall_exit_s}s (output clock stalled) -> exiting for a restart")
      exit(1)
    end
  end
  thread.run(every=5., watchdog)
end

air.on_metadata(fun (m) -> log("ON AIR: #{m['rj_kind']} | #{m['artist']} - #{m['title']}"))
air.on_metadata(post_now_playing)

# 8) Telnet controls
def on_off(r, arg) =
  if arg == "on" then r := true elsif arg == "off" then r := false end
  if r() then "on" else "off" end
end
server.register(namespace="airj", usage="skip", description="Skip the current orchestrator queue item.",
                "skip", fun (_) -> begin radio.skip(); "skipped" end)
server.register(namespace="airj", usage="safe_mode on|off", description="Skip the orchestrator queue.",
                "safe_mode", fun (arg) -> on_off(safe_mode, arg))
server.register(namespace="airj", usage="emergency on|off", description="Force the emergency rotation.",
                "emergency", fun (arg) -> on_off(emergency_forced, arg))
server.register(namespace="airj", usage="relay on|off",
                description="Mirror flow: put the live stream on air (on) or our station (off).",
                "relay", fun (arg) -> on_off(relay_on, arg))
server.register(namespace="airj", usage="inputs",
                description="Takeover inputs: live stream relay ready/silent, studio input connected/silent.",
                "inputs", fun (_) -> begin
                  rready = relay_ready()
                  rr = string_of(rready())
                  rs = string_of(relay_silent())
                  lconn = live_connected()
                  lc = string_of(lconn())
                  ls = string_of(live_silent())
                  r = if relay_built then " relay_ready=" ^ rr ^ " relay_silent=" ^ rs else "" end
                  h = if harbor_enabled then " live_connected=" ^ lc ^ " live_silent=" ^ ls else "" end
                  string.trim(r ^ h)
                end)
server.register(namespace="airj", usage="dump", description="Cut the delayed live audio before it airs.",
                "dump", fun (_) -> begin live_dumped := true; "dumped" end)
server.register(namespace="airj", usage="rearm", description="Allow the live input on air again.",
                "rearm", fun (_) -> begin live_dumped := false; "armed" end)
# Drop queued (not yet playing) requests by rid: Safe mode / Mute RJ remove the RJ items the
# orchestrator already queued, so they stop within one item instead of after the whole buffer (ENG-058).
def remove_rids(arg) =
  rids = list.filter(fun (s) -> s != "", string.split(separator=" ", arg))
  queued = radio.queue()
  drop = list.filter(fun (r) -> list.mem(string_of(request.id(r)), rids), queued)
  radio.set_queue(list.filter(fun (r) -> not list.mem(string_of(request.id(r)), rids), queued))
  list.iter(request.destroy, drop)
  "removed #{list.length(drop)}"
end
server.register(namespace="airj", usage="remove <rid> [<rid> ...]",
                description="Remove queued requests (not the one playing).", "remove", remove_rids)
server.register(namespace="airj", usage="status", description="Operator state summary.",
                "status", fun (_) ->
                  "role=#{role} safe_mode=#{safe_mode()} emergency=#{emergency_forced()} " ^
                  "live_dumped=#{live_dumped()} delay_s=#{delay_s} harbor=#{harbor_enabled} " ^
                  "client_feed=#{list.length(clients) > 0} relay=#{relay_built} relay_on=#{relay_on()}")

# 9) Outputs. MP3 128 kbps (unchanged mount name) ...
output.icecast(
  %mp3(bitrate=128, samplerate=44100, stereo=true),
  host=ic_host, port=ic_port, password=ic_pass,
  mount=mp3_mount, name="AI-RJ Radio", description="AI-hosted radio (PoC)",
  genre="Various", public=false,
  air
)

# ... AAC-LC 64 kbps for mobile / data saver (ENG-090). HE-AAC needs fdk-aac, which the official
# image does not ship: see docs/runbooks/README.md "Codecs" for the custom-image route.
if aac_enabled then
  ignore(output.icecast(
    %ffmpeg(format="adts", %audio(codec="aac", b="64k", samplerate=44100, channels=2)),
    format="audio/aac", send_icy_metadata=true,
    host=ic_host, port=ic_port, password=ic_pass,
    mount=aac_mount, name="AI-RJ Radio (AAC)", description="AI-hosted radio (PoC)",
    genre="Various", public=false,
    air
  ))
end

# ... and HLS (ENG-091), written to HLS_DIR and served by the web nginx under /hls/.
if hls_dir != "" and not standby then
  # temp_dir on the same volume: playlists/segments are renamed into place atomically (the default
  # /tmp is another filesystem -> "Rename failed!" and non-atomic writes a player could read half-done).
  # persist_at: the media sequence and segment numbers survive a restart, and the first segment after
  # one carries #EXT-X-DISCONTINUITY, so players carry on instead of stalling on a sequence that went
  # back to 0. The state file is .json, which nginx does not serve (only .m3u8 / segments under /hls/).
  ignore(output.file.hls(
    playlist="live.m3u8", segment_duration=4., segments=6, segments_overhead=4,
    temp_dir=hls_dir, persist_at="hls_state.json",
    hls_dir,
    [("aac", %ffmpeg(format="mpegts", %audio(codec="aac", b="96k", samplerate=44100, channels=2)))],
    air
  ))
end
