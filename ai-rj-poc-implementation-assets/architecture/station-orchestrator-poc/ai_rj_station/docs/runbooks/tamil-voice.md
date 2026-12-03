# Tamil script writing and voice (AIRJ-132)

**Goal: Tamil programs sound like a Chennai FM host: spoken Tamil, in Tamil script, with names, numbers and
times said correctly.**

## 1. How a Tamil talk is made

```
script prompt (+ Tamil style guide, examples, length in seconds)  ->  writer (AI or template)
  -> guardrails + Tamil QA  --fail-->  one rewrite with the reason  --fail-->  Tamil template line
  -> voice: pronunciation lexicon -> Tamil normaliser (numbers, times, dates, RJ/FM) -> TTS (Sarvam | Edge | eSpeak)
```

| Part | Where |
|---|---|
| Style guide, few-shot examples, length budget, Tamil QA | `orchestrator/programs/tamil_style.py` |
| Prompt hook | `rj_poc.build_user_prompt` (only for `language_style` tamil / tanglish, program talk kinds) |
| QA in the guardrails | `guardrails/checker._tamil_problems` (problems start with `tamil:`) |
| One rewrite, then template | `rj_poc.generate_script` |
| Tamil template lines | `llm/template.py` (`_tamil`) |
| Normaliser | `orchestrator/tts/normalize_ta.py` |
| Lexicon | `content/lexicon/ta.yaml`, edited in **Content → Pronunciation** |
| Lexicon + normaliser before TTS | `tts/router.prepare_tamil` (voices whose `language` starts with `ta`) |
| Premium voice | `orchestrator/tts/sarvam.py`, voices `nila_ta_sarvam`, `arjun_ta_sarvam` |

The language style comes from each program's script (**Programs → Scripts**: tamil / english / tanglish).

## 2. Tamil QA (a failure means one rewrite, then the template)

| Check | Rule |
|---|---|
| Tamil letters | `tamil` ≥ 70 %, `tanglish` ≥ 40 % of letters (song, artist, program and station names don't count) |
| Romanised Tamil | No Tamil written in English letters ("vanakkam", "romba", "-unga" endings) |
| Digits | None left after the normaliser (e.g. "5G" is left as is and fails) |
| Length | At most 1.3 × the Tamil-character budget for the slot |
| Duration | The existing audio QA (`_qa`) checks the rendered length |

## 3. Length budget

Tamil words are long, so the budget is in seconds and Tamil characters: `seconds = max_words / 2.6`,
`characters = seconds × TA_CHARS_PER_SEC`.

`TA_CHARS_PER_SEC` defaults to **10.0**. Measured 2026-12-03 in the orchestrator container with edge-tts, 5
radio-style sentences per voice at rate 1.0 (Tamil letters and vowel signs, no spaces, per second of audio):

| Voice | Mean | Range |
|---|---|---|
| ta-IN-PallaviNeural | 10.09 | 9.40–11.15 |
| ta-IN-ValluvarNeural | 9.99 | 9.24–11.01 |

Sarvam has not been measured (no key available). If its pace differs, set `TA_CHARS_PER_SEC` in the
orchestrator's environment.

## 4. Premium voice (Sarvam)

1. Put the key in `.env`: `SARVAM_API_KEY=` (or mount a file and set `SARVAM_API_KEY_FILE`). Never commit it.
2. `docker compose up -d orchestrator api`
3. **AI RJs** tab → the program → choose `nila_ta_sarvam` (or `arjun_ta_sarvam`) → **Preview in this voice**.
   The preview shows which engine spoke. Without a key the option is marked "needs SARVAM_API_KEY" and the
   preview falls back to Edge.
4. **Save voice** when it sounds right.

If Sarvam fails at air time, the voice falls back to Edge, then eSpeak (`fallback: [edge, espeak]` in
`content/voices.yaml`). Other settings: `SARVAM_MODEL` (default `bulbul:v3`), `SARVAM_VOICE` (default speaker).
See `.env.example`.

## 5. Fixing a mispronounced name

**Content → Pronunciation** → **Add** → written form exactly as in scripts or song tags (e.g. `Harris Jayaraj`)
→ spoken form in Tamil script (`ஹாரிஸ் ஜெயராஜ்`) → **Save**. The save is backed up (`content_history`),
audited (`lexicon.save`), and the station uses it from the next talk. API: `GET/PUT /api/admin/lexicon?name=ta`
(view: `content.view`; save: `content.edit`).

## 6. Evaluation sheet (golden set)

20 contexts in `tests/data/tamil_golden.yaml`. Run:

```bash
# the orchestrator image holds only orchestrator/: copy the script and the golden set in first
docker compose cp ops/tamil_eval.py orchestrator:/tmp/tamil_eval.py
docker compose cp tests/data/tamil_golden.yaml orchestrator:/tmp/tamil_golden.yaml
docker compose exec orchestrator python /tmp/tamil_eval.py --out /data/tamil_eval.html
docker compose exec orchestrator python /tmp/tamil_eval.py --voice nila_ta_sarvam --out /data/tamil_eval_sarvam.html
python ops/tamil_eval.py --llm template --no-audio          # on a checkout: offline, no API calls
```
The sheet and its `tamil_eval_audio/` folder land in the data volume (`./data` on the host by default).

It calls the configured writer and voice once per case (paid APIs if configured). The HTML sheet shows each
script, the text sent to the voice, the QA result, the audio with its duration and engine, and what to listen
for, with a 1–5 score column for a native-speaker reviewer. Exit code 1 when any case fails the QA.

## 7. Troubleshooting

| Symptom | Check | Fix |
|---|---|---|
| Tamil program speaks English | The program script's language style | Set it to tamil / tanglish in Programs → Scripts |
| Always the template line | `docker compose logs orchestrator \| grep "tamil:"` | Look at the reason. No AI writer configured (`LLM`, `ANTHROPIC_API_KEY`) also means template |
| A number is read in English | The normaliser output (`ops/tamil_eval.py` "Sent to the voice") | Mixed tokens like "5G" stay as written; rephrase the guidance |
| A name is said wrong | Content → Pronunciation | Add the name |
| Sarvam never used | The preview's "voice engine"; key set for **both** api and orchestrator | Set the key, then `docker compose up -d orchestrator api` |

Not verified: Sarvam audio, its pitch/loudness mapping, and its speaking rate (no key in this environment);
the old `target_language_code` request field (the adapter sends `language_code`; set `SARVAM_LANGUAGE_FIELD`
if the API asks for the other name).
