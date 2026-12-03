# ADR-0002 — Music source and licensing route (ENG-012)

**Status:** DRAFT – requires sign-off by the product owner, the client and media-law counsel.
This document lists options and questions. It is **not legal advice**; every licensing statement
below must be confirmed by a qualified media/IP lawyer in India.

## Context

- The PoC library is synthetic, copyright-free demo audio (`scripts/make_demo_library.py`, `data/music/`).
  Nothing in the repository is licensed commercial music.
- For the client deployment (Mode A "full program source", see `client_fm_integration_task.md`) songs
  come from **the client's own catalogue** and go out over **the client's FM transmitter** under the
  client's broadcast licence. Internet simulcast (Icecast/HLS) is a separate use that may need separate rights.
- The code already tracks rights per track: `rj_poc.Track.licence` and `licence_expires` (sidecar JSON),
  and the selector can refuse unlicensed or expired tracks (`SelectorConfig.require_licence`, ENG-061).

## Options

| Option | What it means | Pros | Cons / to verify |
|---|---|---|---|
| A. Client catalogue under the client's existing licences | AI-RJ plays the client's files into the client's FM chain | No new music deals; same rights as today's human-RJ programs | Confirm the client's licences cover programs assembled by a third-party system and any internet simulcast we operate |
| B. Direct licences for our own platform | We obtain licences (societies + labels) for our streams | Needed if we run our own internet station | Cost, time, minimum guarantees; separate for broadcast vs webcast |
| C. Royalty-free / production-music catalogue | Commercially licensed library (per-seat or per-channel) | Fast, predictable cost, fine for beds/jingles | Not the hit songs listeners expect; check that "broadcast + streaming" is in the licence |
| D. Synthetic / original music only | What the PoC uses | No rights issues | Not a real station |

## Recommendation (engineering view)

- **Client deployment:** Option **A** for songs, with Option **C/D** for beds, stingers and fallback
  playlists (our synthetic assets from `audio/jingles.py` are original works).
- **Any internet stream we operate ourselves:** do not launch with commercial music until Option B
  (or written confirmation that the client's licences cover it) is in place.
- Every active track must carry a `licence` reference and, where applicable, `licence_expires`;
  set `require_licence: true` in the selector config for production.

## Consequences

- Catalogue ingest (ENG-221 / `ingest.py`) must import licence references from the client.
- `music-licensing-checklist.md` (ENG-110) is the gate before public launch.

## Open questions (for the client and counsel)

1. Which licences does Mukil Mathi FM hold today (society licences, label agreements, any webcast rights)?
2. Do they cover programs produced/assembled by AI-RJ, played from our playout into their chain?
3. Who reports usage (cue sheets / play logs) to the societies, in which format? (`play_log` can export it.)
4. Is internet simulcast by AI-RJ in scope, and under whose licence?

## Sign-off

| Role | Name | Decision | Date |
|---|---|---|---|
| Product owner | | | |
| Client (Mukil Mathi FM) | | | |
| Media-law counsel | | | |
