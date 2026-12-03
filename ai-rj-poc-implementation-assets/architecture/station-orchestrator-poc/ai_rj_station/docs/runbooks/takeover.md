# Automatic AI-RJ takeover (the human RJ is missing)

**Goal: listeners never hear a dead or RJ-less program. The AI RJ holds the program until the RJ is back or
the program ends.** (AIRJ-127)

Applies to `MUSIC_SOURCE=mirror`: the station follows the client's live stream (`CLIENT_FEED_URL`), and the
admin On air tab has the **Listeners & RJ see: Live stream | On air** switch (AIRJ-131). Takeover flips that
same switch automatically. There is no second audio path.

## 1. How it works

```
HUMAN_LIVE --(RJ missing)--> SUSPECT --(still missing)--> AI_TAKEOVER --(RJ back)--> HANDBACK --> HUMAN_LIVE
```

| State | Listeners hear | Console |
|---|---|---|
| `HUMAN_LIVE` | The live stream (relayed by Liquidsoap) | Normal card |
| `SUSPECT` | The live stream; a trigger is being confirmed | Chip "RJ may be missing: checking (reason)" |
| `AI_TAKEOVER` | Our station: the bridge line, then the program's songs, links from its own script every N songs, an outro near the end | Orange banner "AI RJ has taken over …" |
| `HANDBACK` | Our current item finishes, then the live stream | Badge "RJ is back: handing back after this item" |

**Triggers** (the code is in `orchestrator/takeover.py` and `Station._takeover_tick` in `orchestrator/station.py`):

| Reason | Fires when | Wait |
|---|---|---|
| `unreachable` | Reading the live stream fails for 2 polls (at least 10 s), or Liquidsoap reports `relay_ready=false` | `TAKEOVER_SILENCE_S` more in SUSPECT |
| `silent` | Liquidsoap's blank detector on the live stream (or on the studio input while it is connected) reports `TAKEOVER_SILENCE_S` of silence | `TAKEOVER_SILENCE_S` more in SUSPECT |
| `no_rj` | No RJ talk on the live stream for `MIRROR_SONGS_ONLY_MAX_S` | None (already waited) |
| `no_rj_at_start` | No RJ heard in the first `TAKEOVER_START_GRACE_MIN` minutes of a program | None |
| `emergency` | Someone pressed **Emergency: hand over to AI** | None |

"The RJ is talking" means the live stream's title is an RJ name with no artist (`feed.is_rj_title`, e.g.
"RJ Usha"), or its title has been empty for `FEED_RJ_MIN_S`. A studio (harbor) input that is connected
and not silent also counts as the RJ being present.

**When takeover starts:**
1. `listener_source` is set to `onair` and Liquidsoap gets `airj.relay off`.
2. The **bridge line** goes to the urgent queue: "Our RJ will be back soon…" in the program's language
   (the `language_style` of its intro script: tamil / english / tanglish). It is rendered when the program
   slot starts, so takeover never waits for the LLM or TTS. If it isn't ready, takeover starts without it
   (log line `takeover: no bridge line ready`).
3. Our item left paused under the relay is dropped. The program then runs its own sequence: one song, a
   link, songs, with a link every `talk_every_n_songs` (`SELECT_TALK_EVERY`, default 3, when the program
   sets none), and an outro in the last minutes.
4. An audit entry `takeover.start` is written with the reason and program, plus a WARNING log line
   `TAKEOVER takeover.start: …`. The metric `airj_takeover_active` becomes 1, and the alert
   `AIRJTakeoverActive` fires after 1 minute (severity warning).

**Handback:** the RJ is heard again on a reachable, non-silent stream after the takeover began. With
`TAKEOVER_HANDBACK=boundary` (the default) our item on air finishes first; nothing new is queued meanwhile.
With `immediate`, the switch happens at once.

**Program end is a hard stop:** at the next slot the takeover ends (audit `takeover.end`, reason "program
ended"). Listeners go back to the live stream, and the next program starts its own checks from scratch.

**State survives restarts:** it is stored in the settings row `takeover_state`, and the orchestrator
restores it on start (log line `takeover state restored`). A restored takeover does not replay the bridge.

## 2. Console actions (On air tab: admins, and the RJ of the program on air)

| Button | Effect | Audit |
|---|---|---|
| **Emergency: hand over to AI** | AI takes over now and stays until Hand back now or the program ends (the RJ's return is ignored) | `takeover.request.emergency` (API) + `takeover.start` |
| **Hand back now** | Back to the live stream now. Automation stays off for the rest of this program, so it can't take over again at once | `takeover.request.handback` + `takeover.handback` |
| **Keep AI until end** | The RJ's return is ignored until the program ends | `takeover.request.keep` + `takeover.keep` |
| **Live stream / On air** (switch) | Manual choice; overrides the automation until the program ends. The chip "Automatic takeover paused until this program ends" shows this | `onair.source` + `takeover.manual` |

API: `POST /api/admin/onair/takeover {"action": "emergency"|"handback"|"keep"}` (permission `onair.control`).
The orchestrator applies it on its next tick.

## 3. Settings (`.env`; see `.env.example`)

| Setting | Default | Meaning |
|---|---|---|
| `TAKEOVER_ENABLED` | `true` | `false` = only the console buttons take over |
| `TAKEOVER_SILENCE_S` | `20` | Unreachable / silent this long → AI. Also read by Liquidsoap (blank detector) |
| `TAKEOVER_START_GRACE_MIN` | `10` | No RJ this long after a program starts → AI (`0` = off) |
| `MIRROR_SONGS_ONLY_MAX_S` | `1800` | No RJ talk this long → AI (`0` = off) |
| `TAKEOVER_HANDBACK` | `boundary` | `boundary` = finish our item, `immediate` = at once |

After changing them: `docker compose up -d orchestrator liquidsoap`.

## 4. Drill (do it in a quiet hour; about 5 minutes)

**A. Emergency button (no config change):**
1. On air tab → **Emergency: hand over to AI** → confirm.
2. Within a few seconds: the banner shows, listeners hear the bridge line, then our songs. Check
   `docker compose logs --tail 20 orchestrator | grep TAKEOVER`.
3. Press **Hand back now**. Listeners hear the live stream again.

**B. Live stream drops (automatic):** point the station at an address that doesn't answer, for this run
only (shell variables override `.env`; nothing is edited):
```bash
CLIENT_FEED_URL=http://10.255.255.1:9/ docker compose up -d orchestrator liquidsoap
docker compose logs -f orchestrator | grep -E "TAKEOVER|takeover"
# expect within ~30-40 s:  TAKEOVER takeover.start: the live stream / RJ input is unreachable
docker compose up -d orchestrator liquidsoap      # restore the real CLIENT_FEED_URL from .env
```
Once the real stream is back, the AI hands back when its RJ talks. To hand back straight away, press
**Hand back now**.

**C. Silent studio input (when `HARBOR_ENABLED=true`):** connect a test source to the harbor, then mute it:
```bash
ffmpeg -re -i some.mp3 -c:a libmp3lame -f mp3 icecast://source:$HARBOR_PASSWORD@localhost:8005/live
```
Stop ffmpeg, or feed it silence (`-f lavfi -i anullsrc`). After `TAKEOVER_SILENCE_S` the studio input stops
counting as "RJ present", and the live stream's own state decides. Liquidsoap's 10 s `live_blank` fallback
already moves the audio back to our station.

**Check after every drill:**
- `curl -s localhost:8080/metrics | grep airj_takeover` shows `airj_takeover_active 0`.
- `GET /api/admin/onair/state` → `takeover.state` is `HUMAN_LIVE`.
- The switch shows **Live stream** (unless you wanted On air).

## 5. Troubleshooting

| Symptom | Check | Fix |
|---|---|---|
| AI took over but the live RJ is on air | `docker compose logs orchestrator \| grep "live signal"`: does the live stream's title name the RJ ("RJ …") when they talk? | The client's encoder must send the RJ name as the title during talk breaks, or raise `MIRROR_SONGS_ONLY_MAX_S` / `TAKEOVER_START_GRACE_MIN`. A long run of songs only is a real `no_rj` trigger |
| It keeps taking over at every program start | `no_rj_at_start` in the audit log | The live station starts with songs: raise `TAKEOVER_START_GRACE_MIN` |
| Never takes over | `TAKEOVER_ENABLED`; `MUSIC_SOURCE=mirror`; the chip "Automatic takeover paused…" (a manual switch this slot) | Wait for the next program, or press Emergency |
| No bridge line | `docker compose logs orchestrator \| grep bridge` | TTS was down when the slot started; the next slot renders it again. Takeover still works |
| Banner stuck after the program ended | `orchestrator_stale` chip on the card | Orchestrator not running: `docker compose restart orchestrator` (the state is restored, and the slot check ends an old takeover) |
| `airj.inputs` errors in the orchestrator log (debug level) | `docker compose logs liquidsoap` | An older station.liq without `airj.inputs`: recreate Liquidsoap. Takeover then relies on the stream metadata only |

Not supported yet: automatic takeover in the `library` / `select` / `feed` flows (there, Liquidsoap's
10 s harbor fallback still moves the audio, but there is no bridge, banner or audit). Takeover when the
studio input is the only source (no live stream to follow).
