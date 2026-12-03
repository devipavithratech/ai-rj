# content/ — station content edited by producers

Everything the station *says* and *schedules*, as YAML. No code here. The orchestrator hot-reloads
these files when they change, and the admin console (`/api/admin/content`) can validate and edit them
with history.

| Path | What |
|---|---|
| `station.yaml` | Station identity: name, frequency, timezone, default program/voice, AI disclosure line/page, speaking pace |
| `programs.yaml` | Programs / shows: time slots, persona, voice, language, approval requirement, music bed |
| `personas/*.yaml` | Persona Bible in machine-readable form (tone, energy by daypart, catchphrases, banned phrases, do/don't). Human version: `docs/persona_bible.md` |
| `voices.yaml` | TTS voice profiles (vendor, voice, prosody, lexicon, fallback chain, consent id for custom voices) |
| `clocks/*.yaml` | Format clocks (slot order per hour) and `schedule.yaml` mapping dayparts/days to clocks |
| `guardrails/` | Blocklists (en/hi/ta), allowlist, politicians list, station catchphrases with cooldown |
| `lexicon/` | Pronunciation lexicon merged into voice profiles |
| `topics/`, `trivia/` | Talk-topic packs and trivia facts the writer may use |
| `news_sources.yaml` | News feeds (disabled by default; licence rules in the file header) |
| `sponsors.yaml` | Sponsor reads and scheduling rules |
| `consent.yaml` | Consent records referenced by custom voices and aired callers |

Changing a file here changes what goes to air: review it like code. `python -m pytest -q tests/test_station_programs.py`
validates programs/clocks/personas; the prompt regression suite (`tests/test_prompt_regression.py`) scores
scripts against the persona files.
