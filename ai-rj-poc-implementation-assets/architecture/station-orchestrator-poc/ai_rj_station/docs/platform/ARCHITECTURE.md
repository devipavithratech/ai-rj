# AI-RJ Radio Platform: programs, songs, AI/human RJ

Design for the three-role platform (Listener, Admin, RJ) on top of the existing AI-RJ station. The
station already has the playout chain (Liquidsoap -> Icecast/HLS), the orchestrator (scheduling, script
generation, TTS, audio QA), the FastAPI API with admin accounts, and the React player and admin
console. This plan adds programs and playlists in the database, a song library organised by mood
folders, per-program script settings, a playback controller with an explicit `rj_talking` state, an RJ
console with a browser microphone, and a public program list.

Delivered in phases; each p
hase is reviewed before the next starts.

| Phase | Scope | Status |
|---|---|---|
| 1 | DB schema (Alembic 0004), YAML -> DB program migration (idempotent, dry-run, validation), programs API and registry read from the DB | done |
| 2 | Song library: upload, scan, mood folders, metadata editing, playlists, assign to programs | next |
| 3 | Script settings per program: templates with variables, tone, language, talk frequency, intro/outro, preview (text + TTS) | |
| 4 | Playback controller: `rj_talking` state machine, mode handling (AI_RJ / MANUAL / DEFAULT), lock, WebSocket state | |
| 5 | RJ console: song browser by mood, queue, browser-mic talk-over, AI controls, mode toggle; `rj` role | |
| 6 | Listener program list (live / upcoming filter, RJ/AI badge) | |

## 1. Decisions and assumptions

| Topic | Decision | Why |
|---|---|---|
| Backend | FastAPI (REST + WebSocket `/ws/...` + SSE), Python 3.12 | Existing API |
| Database | PostgreSQL 16 in compose/k8s; SQLite for tests and local PoC | Existing `models/db.py` is portable across both |
| Migrations | Alembic (`orchestrator/models/migrations`), applied on start (`DB_AUTO_MIGRATE`) | Existing; revisions 0001-0003 |
| Song storage | Local folder `DATA_DIR/music/<mood>/` or S3/MinIO (`STORAGE_BACKEND`); metadata in DB | Existing `storage.py` |
| TTS | Router: Edge TTS (default), Azure / ElevenLabs / Piper optional, espeak offline fallback | Existing `tts/router.py` |
| Scripts | Templates with variables; optional LLM rewrite (Claude) behind the same guardrails | Existing LLM factory + guardrails |
| Auth | Listener: public, no account. Admin: existing roles. RJ: new `rj` role (email/password), limited to the programs assigned to them | Answered |
| Music source | Each program plays its own playlist from the library; the external Shoutcast relay stays available as a program/default music source (`music_source = feed`) | Answered |
| Human voice | RJ page captures the browser microphone and streams it to Liquidsoap's live input (harbor); music pauses while the RJ talks | Answered; needs HTTPS or localhost for mic access |
| Songs table | The existing `tracks` table is the spec's `songs` table (adds a `folder` = mood folder column) | Avoids two song catalogues; selector, embeddings and play log already use `tracks` |
| Source of truth | After the migration the DB holds programs; `content/programs.yaml` is read-only legacy (the content editor refuses to save it) | Spec |

## 2. Architecture

```mermaid
flowchart LR
  subgraph Clients
    L[Listener web/PWA]
    A[Admin console]
    R[RJ console + mic]
  end
  subgraph API["FastAPI (api/)"]
    REST[REST /api/...]
    WS[WebSocket /ws/state, /ws/mic]
    SSE[SSE /api/now-playing/stream]
  end
  DB[(PostgreSQL)]
  ORCH[Orchestrator\nplayback controller\nscripts + TTS]
  LS[Liquidsoap\nqueue / live input / feed relay]
  IC[Icecast + HLS]
  FS[(Song storage\nlocal or S3)]
  FEED[(External Shoutcast feed)]

  L --> REST & SSE
  A --> REST
  R --> REST & WS
  REST <--> DB
  ORCH <--> DB
  API -- commands --> ORCH
  ORCH -- telnet push/skip --> LS
  WS -- mic audio --> LS
  LS -- now-playing hook --> API
  FS --> LS
  FEED --> LS
  LS --> IC --> L
```

- **API** owns all writes (programs, songs, playlists, scripts, settings) and broadcasts state over
  WebSocket/SSE. It sends commands to the orchestrator (existing `commands/` mechanism) and talks to
  Liquidsoap only for live-input control.
- **Orchestrator** is the playback controller: it decides, per program mode, whether the next item is a
  song or an RJ segment, renders AI segments (script -> TTS -> QA), and pushes items to Liquidsoap. It
  reads programs from the DB (hot reload on a revision counter).
- **Liquidsoap** plays one source at a time: live input (human RJ) > queue (songs + AI segments) >
  feed relay > safe playlist. A source that is not on air is not consumed, so a queued song "pauses"
  while the RJ is live and resumes after.

## 3. Data model

```mermaid
erDiagram
  admin_users ||--o{ programs : "rj_user_id (RJ)"
  programs ||--o{ program_slots : schedule
  programs ||--o{ program_scripts : templates
  playlists ||--o{ programs : "playlist_id"
  playlists ||--o{ playlist_songs : contains
  tracks ||--o{ playlist_songs : "track_id"
  settings }o--|| programs : "default_program (key)"

  programs {
    int id PK
    string slug UK "legacy YAML id"
    string name
    text description
    string host_name "display RJ name"
    int rj_user_id FK "nullable"
    string mode "ai_rj|manual|default"
    string music_source "library|feed"
    int playlist_id FK "nullable"
    bool enabled
    int priority "overlaps: lower airs"
    string persona
    string voice
    string language
    string script_tone
    string script_language "tamil|english|tanglish"
    int talk_every_n_songs
    json show_json
    json persona_ab_json
    json extra_json
  }
  program_slots {
    int id PK
    int program_id FK
    string days "mon,tue,..."
    string start_time "HH:MM"
    string end_time "HH:MM (overnight ok)"
  }
  program_scripts {
    int id PK
    int program_id FK "NULL = default mode"
    string kind "intro|outro|link|break|..."
    text template "{song_title} {artist} {program_name} {time} {mood}"
    bool enabled
  }
  tracks {
    int id PK
    string path UK
    string title
    string artist
    string folder "mood folder"
    string mood
    int duration_ms
    bool active
  }
  playlists {
    int id PK
    string name UK
    string mood_folder "nullable: smart playlist"
  }
  playlist_songs {
    int playlist_id PK
    int track_id PK
    int position
  }
  settings {
    string key PK
    json value_json
  }
```

`settings` keys: `programs_source` (migration marker: `{"source": "db", "migrated_at", "yaml_sha256"}`),
`programs_rev` (bumped on every program write; readers reload on change), `default_program` (slug of the
fallback program), `default_mode` (phase 3/4: default templates, song pool, talk frequency).

## 4. API endpoints

Existing endpoints stay. New or changed (phase in brackets):

| Method | Path | Role | Purpose |
|---|---|---|---|
| GET | `/api/programs?status=live\|upcoming` | public | Program list with schedule, RJ/AI badge, live status [6] |
| GET | `/api/schedule` | public | Week schedule + program on air (now from DB) [1] |
| GET/POST | `/api/admin/programs` | content.view / content.edit | List / create programs [1] |
| GET/PUT/DELETE | `/api/admin/programs/{id}` | content.view / content.edit | Read / update / delete (fallback program protected) [1] |
| GET | `/api/admin/programs/migration` | content.view | Migration status: source, marker, YAML vs DB diff [1] |
| POST | `/api/admin/programs/migration?dry_run=true` | super admin | Run the YAML -> DB migration (dry run by default) [1] |
| GET/POST | `/api/admin/songs`, `/api/admin/songs/scan` | library.* | List, upload, rescan folders [2] |
| PATCH | `/api/admin/songs/{id}` | library.manage | Edit metadata, move mood folder [2] |
| GET/POST/PUT/DELETE | `/api/admin/playlists[/{id}]` | library.manage | Playlists and their songs [2] |
| GET/PUT | `/api/admin/programs/{id}/scripts` | content.edit | Templates, tone, language, talk frequency [3] |
| POST | `/api/admin/scripts/preview` | content.edit | Render a template (text) and optionally TTS audio [3] |
| GET/PUT | `/api/admin/default-mode` | content.edit | Default AI config + song pool [3] |
| GET | `/api/rj/state` | rj | Mode, rj_talking, now playing, queue [5] |
| POST | `/api/rj/mode` | rj | Switch MANUAL / AI_RJ for the RJ's program [5] |
| POST | `/api/rj/queue`, `/api/rj/skip`, `/api/rj/talk` | rj | Queue songs, skip, start/stop talk-over [5] |
| WS | `/ws/state` | public (read) | now playing + `rj_talking` + mode [4] |
| WS | `/ws/mic` | rj | Browser mic audio -> Liquidsoap live input [5] |

## 5. Playback state machine (`rj_talking`)

One controller (orchestrator) owns the state; the API mirrors it for clients. `rj_talking` is true only
in `RJ_TALKING` (not while a segment is still being prepared in `RJ_PENDING`).

```mermaid
stateDiagram-v2
  [*] --> SONG
  SONG --> RJ_PENDING: talk due (every N songs / script slot)\nor RJ presses Talk
  RJ_PENDING --> RJ_TALKING: AI: segment starts on air\nhuman: mic connected (lock acquired)
  RJ_PENDING --> SONG: TTS/render failed -> play next song
  RJ_TALKING --> SONG: AI: segment ended (Liquidsoap end callback)\nhuman: Talk off / mic closed / timeout
  RJ_TALKING --> RJ_TALKING: second talk request -> rejected (409, lock held)
```

- **Lock**: a single talk lock with an owner (`ai:<segment id>` or `human:<user id>`). AI segments go
  through the one Liquidsoap queue, so two AI segments never overlap; a human talk request while an AI
  segment is on air waits for it to end (or the RJ can skip it); AI segments are not generated while a
  human holds the lock or the program is in MANUAL mode.
- **Automatic reset**: AI `RJ_TALKING -> SONG` comes from Liquidsoap's end-of-item callback (already
  wired in `playout/`); human talk has a server-side timeout (default 10 min) and drops the lock when the
  mic WebSocket closes.
- **Fallback**: a failed script/TTS/QA render never blocks music: the slot airs the next song
  (existing behaviour), and the failure is logged and counted.
- **Modes**: `AI_RJ` = orchestrator schedules songs + segments; `MANUAL` = the RJ queues songs, AI
  segments only on request; `DEFAULT` = used when no program is scheduled or a program's RJ is absent:
  the default AI config and song pool (or the feed, if configured).

## 6. Migration (phase 1)

`python orchestrator/migrate_programs.py [--apply] [--content DIR] [--db URL]` (dry run unless
`--apply`), also run by the API on start when the DB has no programs yet (`PROGRAMS_AUTO_MIGRATE=1`).

- Validates every program first (ids, days, HH:MM times, start != end, known persona and voice); any
  error aborts before writing.
- Idempotent: programs are upserted by slug; a second run reports `unchanged`. Programs that exist only
  in the DB are left alone and reported.
- One transaction; dry run rolls back and prints the plan (created / updated / unchanged / db-only).
- Writes the `programs_source` marker; from then on the registry, the schedule and the admin API read
  the DB, and saving `programs.yaml` in the content editor is refused.

## 7. Running phase 1

- Database: `DATABASE_URL` in `.env` (local setup: PostgreSQL 16 on the host,
  `postgresql+psycopg://postgres:postgres@host.docker.internal:5432/airj`; from DBeaver: `localhost:5432`,
  database `airj`). Schema migrations run on start (`DB_AUTO_MIGRATE=1`).
- Programs: the API migrates `content/programs.yaml` into an empty DB on start and on first use of the
  programs API (`PROGRAMS_AUTO_MIGRATE=1`; set `0` to require the explicit command). Explicit:
  `docker compose exec orchestrator python migrate_programs.py` (dry run) and `... --apply`, or
  `POST /api/admin/programs/migration?apply=true` (Super Admin, `programs.migrate`).
- Status: `GET /api/admin/programs/migration` (source, marker, revision, whether programs.yaml changed
  since it was migrated).
- After the migration, edit programs in the admin console's Programs tab; the content editor refuses to
  save `programs.yaml`. Persona version / A/B selection per program is stored in the DB as well.
- Tests: `python -m pytest -q tests/test_programs.py` (migration: validation, dry run, idempotency,
  round trip against the YAML schedule for every hour of a week; API: CRUD, read-only YAML, schedule).
