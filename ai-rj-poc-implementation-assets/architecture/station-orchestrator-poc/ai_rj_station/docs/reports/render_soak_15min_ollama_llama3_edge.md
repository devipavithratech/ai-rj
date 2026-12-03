# Render soak (ENG-133): 0.25 h of air time

- writer `ollama`, TTS `edge`, clock scale 1, target buffer 300s, min 60s
- real time 1329s (prefill 413.2s), ticks 35
- items pushed 39, aired 39, air time 973s
- underruns 188.102s, min buffer 0.0s (at 628.2s), low-buffer events 9
- render ticks: {'n': 32, 'p50': 36.9, 'p95': 113.74, 'max': 119.41}
- station errors 0, template fallbacks 10, station QA-gate failures 0, QA checked 30, QA failures 0

| kind | items | seconds |
|---|---:|---:|
| back_announce | 2 | 15.9 |
| jingle | 2 | 7.5 |
| link | 8 | 180.9 |
| plain | 15 | 366.2 |
| promo | 4 | 62.7 |
| station_id | 3 | 26.8 |
| trivia | 2 | 42.0 |
| weather_time | 3 | 83.5 |

| check | result |
|---|---|
| air_time_reached | PASS |
| zero_underruns | FAIL |
| buffer_never_below_min | FAIL |
| no_tick_errors | PASS |
| no_unknown_pushes | PASS |
| no_vanished_items | FAIL |
| spoken_items_rendered | PASS |
| qa_all_pass | PASS |

Overall: **FAIL**
