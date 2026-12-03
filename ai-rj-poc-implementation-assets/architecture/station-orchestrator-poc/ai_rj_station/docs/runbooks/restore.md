# Backup and restore (ENG-101)

## What is backed up
`scripts/backup.sh` runs nightly. The compose `backup` service (`--profile ops`) runs at about
02:00 UTC, and the k8s CronJob `ai-rj-backup` runs at 02:00. Each run writes `<BACKUP_DIR>/<UTC timestamp>/`:

| File | Content |
|---|---|
| `postgres.dump` | `pg_dump -Fc` of the station database (or `station.db` when SQLite is used) |
| `content.tar.gz` | `CONTENT_DIR`: programs, personas, clocks, guardrails, voices, consent records |
| `media.tar.gz` | `data/{music,safe,jingles,beds,fallback}`. Rendered, cache, tmp and hls are derived and skipped |
| `SHA256SUMS` | checksums, verified by `restore.sh` before it touches anything |

Retention is `RETENTION_DAYS` (14). Off-site copy: `BACKUP_S3_URI` (MinIO or S3), or snapshot
the backups volume. **A backup only on the same disk as the station is not a backup.**

Manual run: `docker compose --profile ops run --rm backup sh /scripts/backup.sh`.
k8s: `kubectl -n ai-rj create job --from=cronjob/ai-rj-backup backup-manual-$(date +%s)`.

## Point-in-time recovery (honest status)
The nightly dump gives an RPO of up to 24 h. The plan asks for WAL archiving and PITR. That is not
implemented in this repo. Use a managed Postgres with PITR (RDS, Cloud SQL, Azure), CloudNativePG
with a barman object store on k8s, or `wal-g` in the postgres container pushing to MinIO/S3. Until
then, losing up to one day of play log, requests and segment history is the accepted risk. Audio
and content are rebuilt from the backup and the repo.

## Restore (compose)
```bash
docker compose stop orchestrator api          # Liquidsoap keeps playing the safe playlist
ls backups/                                    # pick a timestamp
# database + content + media (verifies checksums, asks for confirmation):
docker compose --profile ops run --rm \
  -e DATA_DIR=/restore-data -e CONTENT_DIR=/restore-content \
  -v "$PWD/data:/restore-data" -v "$PWD/content:/restore-content" \
  --entrypoint sh backup /scripts/restore.sh /backups/20261007T020000Z
docker compose start orchestrator api
```
Partial restore: add `--db`, `--content` or `--media`, and `--yes` to skip the prompt.

## Restore (k8s)
Scale down the writers, then run a one-off pod with the backup and data volumes mounted:
```bash
kubectl -n ai-rj scale deploy/orchestrator deploy/api --replicas=0
kubectl -n ai-rj run restore --rm -it --restart=Never --image=postgres:16 \
  --overrides='{"spec":{"containers":[{"name":"restore","image":"postgres:16","stdin":true,"tty":true,
   "command":["sh","/scripts/restore.sh","/backups/20261007T020000Z"],
   "env":[{"name":"DATABASE_URL","valueFrom":{"secretKeyRef":{"name":"ai-rj-secrets","key":"DATABASE_URL"}}},
          {"name":"DATA_DIR","value":"/data"},{"name":"CONTENT_DIR","value":"/data/content"}],
   "volumeMounts":[{"name":"s","mountPath":"/scripts"},{"name":"d","mountPath":"/data"},{"name":"b","mountPath":"/backups"}]}],
   "volumes":[{"name":"s","configMap":{"name":"ai-rj-scripts"}},{"name":"d","persistentVolumeClaim":{"claimName":"ai-rj-data"}},
              {"name":"b","persistentVolumeClaim":{"claimName":"ai-rj-backups"}}]}}'
kubectl -n ai-rj scale deploy/orchestrator deploy/api --replicas=1
```

## Verify after a restore
- [ ] `docker compose exec api python -c "import urllib.request;print(urllib.request.urlopen('http://localhost:8080/api/health').read())"`
- [ ] Admin: the library shows the expected track count, recent plays and requests are present.
- [ ] `data/music` has the expected number of `.flac` + `.json` pairs.
- [ ] Within 2 minutes the orchestrator logs `queued rid=...` and an RJ break airs.
- [ ] Record the drill date and the measured RTO here.

## Drill (quarterly)
Restore the latest backup into a scratch stack (copy the repo to a temp dir, use a different
compose project name with `-p airj-drill` and other host ports). Check the list above, then
`docker compose -p airj-drill down -v`.
