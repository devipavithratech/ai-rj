# Music licensing checklist — India (ENG-110)

**Status:** DRAFT – requires sign-off by qualified media/IP counsel. **This is not legal advice.**
It is a list of items to verify with counsel and the rights organisations before any public launch.
Organisation names, scopes and rules below are as engineering understands them and may be out of
date or incomplete; counsel must confirm each one.

## A. Which use are we making? (answer first — the licences differ)

- [ ] **Terrestrial FM broadcast** through the client's transmitter (client deployment, Mode A/B/C).
- [ ] **Internet simulcast** of the FM program (client's stream or ours).
- [ ] **Internet-only station** operated by us (webcast).
- [ ] **On-demand** clips / podcasts / catch-up (usually a different, stricter right — avoid unless licensed).
- [ ] **Synchronisation / derivative use**: talking over song intros, ducking, edits for timing. Confirm
      this is covered by the broadcast/streaming licence and the client's agreements.

## B. Rights to verify (per use above)

- [ ] **Sound recordings** (labels' rights in the recording) — in India commonly administered via
      **PPL (Phonographic Performance Ltd)** and/or **Novex Communications** for many labels, or by
      direct label agreements. Verify which labels in the catalogue each covers, for broadcast vs internet.
- [ ] **Musical and literary works** (composers / lyricists / publishers) — in India **IPRS (Indian
      Performing Right Society)**. Verify coverage for broadcast and for internet streaming.
- [ ] **Statutory licensing for broadcasting** (Copyright Act, s. 31D) — ask counsel whether and how it
      applies to the client's FM broadcast and whether it extends to internet streaming (this has been
      disputed; do not assume).
- [ ] **Labels/catalogues not covered** by any society — need direct agreements or must be excluded.
- [ ] **Foreign repertoire** played on internet streams reachable abroad — geo-restriction or foreign
      society licences (e.g. SoundExchange / PRS / ASCAP / BMI) may be needed; ask counsel.

## C. Client deployment specifics

- [ ] Copies of the client's current licences/agreements reviewed by counsel.
- [ ] Written confirmation that AI-RJ-assembled programs fall under them (a third-party system selecting
      and sequencing tracks, adding AI voice-overs).
- [ ] Who files usage reports to the societies, in which format and frequency. AI-RJ can export the play
      log (`play_log` / `schedule` tables) — agree a CSV format.
- [ ] Our contract with the client allocates licensing responsibility and indemnities.

## D. Technical controls (engineering — already supported)

- [ ] Every active track has `licence` (reference to the agreement/society) in its sidecar/DB row.
- [ ] Tracks with an end date have `licence_expires`; the selector skips expired tracks.
- [ ] Production config sets `require_licence: true` (selector refuses tracks without a licence ref).
- [ ] Beds, jingles, stingers and the safe playlist are either our original synthetic assets
      (`audio/jingles.py`) or a royalty-free library whose licence explicitly includes broadcast + streaming.
- [ ] Play logs retained for the period the societies/contract require (see `privacy-data-retention.md`).
- [ ] No on-demand archive of programs containing commercial music unless separately licensed.

## E. Before public launch

- [ ] Counsel's written opinion on A–C.
- [ ] Licences / confirmations on file (link them here).
- [ ] `tools/` report: 100 % of tracks scheduled in the last 7 days had a valid licence reference.

## Sign-off

| Role | Name | Date |
|---|---|---|
| Media/IP counsel | | |
| Product owner | | |
| Client | | |
