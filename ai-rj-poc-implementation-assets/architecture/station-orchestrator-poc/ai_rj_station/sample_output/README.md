# Sample outputs

| File | What it is |
|---|---|
| `live_capture_170s.mp3` | A real 170-second capture of the running station's Icecast stream (Liquidsoap + Icecast + orchestrator, template script writer, offline espeak voice). Contains song intros with the voice over the music, voice breaks, and plain songs. The probe found 0 silences. |
| `poc_neon_monsoon_with_rj.mp3` | One air-ready item from the standalone proof of concept: a synthetic song with the RJ voice over its intro and the music ducked underneath. |
| `poc_ducking.png` | Chart of that item: the original song level, the level after ducking (about 10 dB under the voice), and the final mix. |
| `poc_report.json`, `poc_demo_track.json` | The measurements and track metadata for that item. |

All of these use the **offline espeak voice and a synthetic song**, so they sound robotic by design.
They prove the pipeline, not the final voice quality. For a natural voice, set `TTS=edge` (or a paid
TTS engine) and add real music. See `../START_HERE.md`.
