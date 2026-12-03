# Render soak (ENG-133): 1 h of air time

- writer `template`, TTS `edge`, clock scale 1, target buffer 600s, min 60s
- real time 520s (prefill 99.0s), ticks 354
- items pushed 213, aired 182, air time 3600s
- underruns 0.0s, min buffer 573.7s (at 107.5s), low-buffer events 0
- render ticks: {'n': 178, 'p50': 0.95, 'p95': 16.73, 'max': 20.16}
- station errors 2, template fallbacks 52, station QA-gate failures 0, QA checked 135, QA failures 0

| kind | items | seconds |
|---|---:|---:|
| back_announce | 10 | 90.0 |
| jingle | 12 | 56.7 |
| link | 47 | 1119.8 |
| plain | 84 | 1982.9 |
| promo | 23 | 358.6 |
| station_id | 12 | 90.2 |
| trivia | 11 | 146.9 |
| weather_time | 14 | 343.0 |

| check | result |
|---|---|
| air_time_reached | PASS |
| zero_underruns | PASS |
| buffer_never_below_min | PASS |
| no_tick_errors | PASS |
| no_unknown_pushes | PASS |
| no_vanished_items | PASS |
| spoken_items_rendered | PASS |
| qa_all_pass | PASS |

Overall: **PASS**
