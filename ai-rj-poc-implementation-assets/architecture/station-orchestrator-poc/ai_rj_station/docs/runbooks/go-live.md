# Go-live (cutover to the client's air chain)

Use this for the first time the AI-RJ station carries a client's programme, and for any later
change of integration mode. The mode and the client's set-up come from
[../INTEGRATION.md](../INTEGRATION.md) and [../INTEGRATION_QUESTIONNAIRE.md](../INTEGRATION_QUESTIONNAIRE.md).
Installation steps are in `DEPLOYMENT.md` §13.

## T-7 days: readiness
- [ ] Questionnaire answered and the mode agreed (A, B or C). Client sign-off people named.
- [ ] Station server installed (`DEPLOYMENT.md` §13.1) with `--profile ops` running, so paging,
      the listener probe and backups are live.
- [ ] Secrets changed from the development placeholders and kept in files or Vault, not chat
      (`DEPLOYMENT.md` §13.3, [secret-rotation.md](secret-rotation.md)).
- [ ] Named admin accounts exist for every operator; `ADMIN_TOKEN_ENABLED=0`
      (`DEPLOYMENT.md` §13.5).
- [ ] Schedule loaded (Programs tab, or `migrate_programs.py --apply`) and checked against the
      client's grid. Music library scanned (**Scan folder**), song count as expected.
- [ ] Configs validated: `bash ops/check_configs.sh` passes (needs Docker). Tests pass
      (see [release-rollback.md](release-rollback.md), "Before releasing").
- [ ] Alert routing tested: Alertmanager has `ALERT_PAGERDUTY_ROUTING_KEY` and/or
      `ALERT_ONCALL_WEBHOOK_URL` / `ALERT_TEAM_WEBHOOK_URL` set, and a test page reached on-call.
- [ ] A restore drill was done on this server ([restore.md](restore.md), "Drill").
- [ ] Outside-in probe running from another machine against the public URL ([on-call.md](on-call.md)).

## T-3 days: shadow test
- [ ] **Mode B**: harbor open to the studio IP only (`HARBOR_BIND=0.0.0.0` plus firewall on 8005).
      The studio encoder sends a copy of its feed to mount `/live`. Our output (`/live.mp3`) is
      heard only by engineers: not yet fed to the transmitter or published. A separate test mount
      on our Icecast is not supported yet; use one on the client's server if they have one.
- [ ] **Mode C**: `MUSIC_SOURCE=mirror`, `CLIENT_FEED_URL` set, `RELAY_DEFAULT=true`. Flip the
      On air tab switch between **Live stream** and **On air** and hear both.
- [ ] **Mode A**: the client's playout pulls `/live.mp3` or `/live.aac` into a non-air channel.
- [ ] Live input drill (Mode B): connect -> `ON AIR: live` after `BROADCAST_DELAY_S`; disconnect ->
      programming returns; 10 s of silence -> programming returns; `airj.dump` then `airj.rearm`
      (or `POST /api/admin/dump`, `/api/admin/rearm`).
- [ ] Automatic takeover drill: see [takeover.md](takeover.md).
- [ ] Dropped feed drill (Mode C): block or stop the client stream; our station plays on.
- [ ] Failover drill if `--profile ha` is used ([failover.md](failover.md)).
- [ ] Safe mode drill ([safe-mode.md](safe-mode.md)).
- [ ] Loudness: Grafana / probe within -20..-12 LUFS (alert `LoudnessDrift` quiet).
- [ ] Client engineers sign off the shadow test.

## Cutover day
1. **Freeze.** No releases or content changes from 24 h before. Fresh backup:
   ```bash
   docker compose --profile ops run --rm backup sh /scripts/backup.sh
   ```
2. **Pre-flight (30 min before).**
   ```bash
   docker compose ps                                                  # all Up / healthy
   docker compose exec orchestrator python3 healthcheck.py --require-liquidsoap
   docker compose exec orchestrator python3 probe.py http://icecast:8000/live.mp3 20
   ```
   Grafana dashboard **AI-RJ Station**: probe OK, buffer above 180 s, status age below 60 s. No
   firing alerts. Liquidsoap `airj.status` shows the expected `harbor` / `relay` / `relay_on`
   values (telnet reference in [README.md](README.md)).
3. **Switch** at the agreed time, with a client engineer on the line:
   - Mode A: the client schedules our stream in their playout for the AI-RJ hours.
   - Mode B: the client points the transmitter feed (STL or stream decoder) at our output, and the
     studio encoder at our harbor `/live` (no longer a copy).
   - Mode C: set the On air tab switch as agreed (**Live stream** or **On air**).
4. **Listen** on air (FM receiver and the public stream) through the first RJ link, the first
   break and, for Mode B, the first live hand-over in each direction.
5. **Hold** for 2 hours with an engineer listening. Then announce "live" in the station channel.

## Rollback
Decide within the first 2 hours. Roll back if the audio is wrong and safe mode does not fix it, or
on the client's request.

1. **Immediately safe on air**: turn on safe mode ([safe-mode.md](safe-mode.md)), or for something
   offensive `airj.emergency on`; cut a live source with `airj.dump` and `live.stop`.
2. **Back to the old chain** (the switch-back agreed in questionnaire section 11):
   - Mode A: the client removes our stream from their playout schedule.
   - Mode B: the client points the transmitter feed and the studio encoder back to their old
     chain. Close the harbor port again if it will stay unused.
   - Mode C: set the switch to **Live stream** (listeners hear the client's own stream).
3. **Software rollback** if a release caused it: [release-rollback.md](release-rollback.md).
   Database problems: [restore.md](restore.md).
4. Write up the timeline and the reason before the next attempt.

## Monitoring and alerts
Prometheus loads `ops/prometheus/alerts.yml`; Alertmanager (`--profile ops`) pages `critical`
alerts (PagerDuty and/or the on-call webhook) and sends `warning` alerts to the team webhook
(`ops/alertmanager/alertmanager.yml`). Dashboard: Grafana **AI-RJ Station**
(`ops/grafana/dashboards/station.json`). What to do for each alert: [on-call.md](on-call.md).

| Alert | Severity | Fires when |
|---|---|---|
| `ListenerProbeFailed` | critical | Public stream unreachable or silent (listener probe) |
| `ListenerProbeStale` | warning | Probe has not reported for 15 min |
| `SilenceOnStream` | critical | More than 5 s of silence on air |
| `EmergencyJingleOnAir` | critical | Blank detector switched to the emergency rotation |
| `IcecastDown` | critical | Icecast status page not answering |
| `LiquidsoapUnreachable` | critical | Liquidsoap control port unreachable |
| `LowBufferWarning` | warning | Look-ahead buffer below 3 min |
| `LowBufferCritical` | critical | Look-ahead buffer below 60 s |
| `OrchestratorStale` | critical | `status.json` older than 120 s |
| `ApiDown` | warning | API not scrapeable (audio unaffected) |
| `RenderErrorRate` | warning | More than 5% of renders failing |
| `TemplateFallbackRate` | warning | More than 20% of scripts fell back to the offline template |
| `TTSErrorRate` / `LLMErrorRate` | warning | Error rate above 5% |
| `TTSLatencyHigh` / `LLMLatencyHigh` | warning | p95 latency above 10 s |
| `ModerationRejectSpike` | warning | Moderation rejects doubled vs. the daily average |
| `LoudnessDrift` | warning | On-air loudness outside -20..-12 LUFS |
| `EscalationOpen` | critical | Sensitive listener escalation waiting for a human |
| `DatabaseUnavailable` | warning | API cannot read the database (audio unaffected) |
| `AIRJTakeoverActive` | warning | Automatic takeover is active — see [takeover.md](takeover.md) (being added with AIRJ-127) |

Gaps for go-live: no alert specifically for the harbor live input disconnecting or the client
feed (`CLIENT_FEED_URL`) being unreachable was found in `alerts.yml`, apart from the takeover alert
above. Watch `airj.status` and the On air tab during the hold.

## Backup and restore
- Nightly backup at about 02:00 UTC with `--profile ops` (k8s CronJob `ai-rj-backup`): database
  dump, `content/`, media, checksums; retention `BACKUP_RETENTION_DAYS`; off-site with
  `BACKUP_S3_URI`. Manual run: `docker compose --profile ops run --rm backup sh /scripts/backup.sh`.
- Point-in-time recovery (compose): `docker compose --profile restore run --rm pitr-restore /backups/<ts> --db --target-time '<time>' --yes`
  (comments above `pitr-restore` in `docker-compose.yml`).
- Restore steps and the post-restore checks: [restore.md](restore.md).
- Before go-live: confirm the first nightly backup exists (`ls -lt backups | head`) and an
  off-site copy is configured.
