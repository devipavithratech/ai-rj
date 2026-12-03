# On-call checklist

## Start of shift
- [ ] Listen to the stream for 30 s: `http://<host>/live.mp3`. Also try the AAC and HLS URLs.
- [ ] Grafana dashboard **AI-RJ Station**: probe OK, buffer above 180 s, status age below 60 s,
      Liquidsoap up, no open escalations.
- [ ] Alertmanager (`127.0.0.1:9093`, via an SSH tunnel) shows no silenced or firing criticals you
      don't know about.
- [ ] Last nightly backup exists and is not empty: `ls -lt backups | head`.
- [ ] Admin console: the review queue (pending segments) and listener requests are not piling up.

## When paged
1. **Acknowledge**, then listen to the stream yourself. Listener experience comes first.
2. Match the alert to a runbook:

| Alert | First move | Runbook |
|---|---|---|
| ListenerProbeFailed, SilenceOnStream, EmergencyJingleOnAir, IcecastDown | Listen; `docker compose ps`; Liquidsoap logs | [dead-air.md](dead-air.md) |
| LiquidsoapUnreachable | `docker compose ps liquidsoap`; restart it; standby takes listeners meanwhile | [failover.md](failover.md) |
| LowBufferCritical, OrchestratorStale | Orchestrator logs; safe mode if the pipeline is broken | [dead-air.md](dead-air.md), [safe-mode.md](safe-mode.md) |
| EscalationOpen (critical) | A listener sent a sensitive message (self-harm, threat, emergency). Open Admin, then Escalations, and follow the station's duty-of-care policy. Contact emergency services if life is at risk. Never put it on air. | — |
| RenderErrorRate, TemplateFallbackRate, TTS/LLM alerts | Provider outage or bad key? Audio continues on template, fallback clips or the safe playlist | below |
| DatabaseUnavailable | `docker compose ps postgres`; disk full? | [restore.md](restore.md) |
| ListenerProbeStale | The probe itself died; `docker compose --profile ops ps probe` | — |

3. **Communicate**: post in the station channel what is wrong, what listeners hear, and the next
   update time.
4. **Resolve, then write it up**: timeline, root cause, and the follow-up ticket.

## Provider outages (LLM / TTS)
The orchestrator degrades by itself: the LLM falls back to the template writer, and TTS goes down
its fallback chain to pre-recorded generic clips. Check the keys in `.env` and the provider status
pages. If the voice quality is unacceptable, use [safe-mode.md](safe-mode.md) (music only) until
the provider recovers.

## Outside-in probe
The compose `probe` service runs on the station host, so it cannot see a host or network outage.
Run the same wrapper from a different machine, region or provider, against the **public** URL:

```bash
pip install --no-deps . 2>/dev/null || true   # just needs python3 + ffmpeg
python3 ops/probe/probe_push.py https://radio.example.com/live.mp3 30 --every 300 \
  --script orchestrator/probe.py --pushgateway https://pushgateway.example.com
```

Alternatively, use a hosted uptime monitor on `/live.mp3` with a keyword or size check.

## Useful commands
```bash
docker compose ps
docker compose logs --since 15m liquidsoap orchestrator api
cat data/status.json | python3 -m json.tool
docker compose exec orchestrator python3 healthcheck.py --require-liquidsoap
docker compose exec orchestrator python3 probe.py http://icecast:8000/live.mp3 20
```
