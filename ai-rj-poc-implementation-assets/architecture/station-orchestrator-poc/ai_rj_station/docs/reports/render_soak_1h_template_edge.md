# Render soak (ENG-133): 1 h of air time

- writer `template`, TTS `edge`, clock scale 1, target buffer 600s, min 60s
- real time 864s (prefill 112.1s), ticks 375
- items pushed 218, aired 185, air time 3604s
- underruns 0.0s, min buffer 569.6s (at 184.2s), low-buffer events 0
- render ticks: {'n': 200, 'p50': 2.44, 'p95': 10.19, 'max': 30.73}
- station errors 2, template fallbacks 70, QA checked 126, QA failures 4

| kind | items | seconds |
|---|---:|---:|
| back_announce | 13 | 167.6 |
| jingle | 13 | 56.3 |
| link | 51 | 1189.5 |
| plain | 98 | 2329.1 |
| promo | 4 | 43.1 |
| station_id | 13 | 113.5 |
| trivia | 11 | 149.1 |
| weather_time | 15 | 183.9 |

| check | result |
|---|---|
| air_time_reached | PASS |
| zero_underruns | PASS |
| buffer_never_below_min | PASS |
| no_tick_errors | PASS |
| no_unknown_pushes | PASS |
| no_vanished_items | PASS |
| spoken_items_rendered | PASS |
| qa_all_pass | FAIL |

QA failures:

- `1791435269785_station_id_station_id.flac` (station_id): duration 11.6s outside 2-10s for station_id
- `1791435511645_station_id_station_id.flac` (station_id): duration 11.5s outside 2-10s for station_id
- `1791435730521_station_id_station_id.flac` (station_id): duration 11.6s outside 2-10s for station_id
- `1791435849878_station_id_station_id.flac` (station_id): duration 11.5s outside 2-10s for station_id

Overall: **FAIL**
