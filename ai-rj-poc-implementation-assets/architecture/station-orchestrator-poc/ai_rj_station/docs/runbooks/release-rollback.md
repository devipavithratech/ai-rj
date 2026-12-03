# Release and rollback

## Before releasing
- [ ] Tests pass: `cd tests && python -m unittest discover -p "test_*.py"`.
- [ ] `./ops/check_configs.sh` passes (needs Docker). It type-checks `station.liq` on Liquidsoap
      2.2.4, checks the compose and k8s configs, Prometheus rules and nginx.
- [ ] `python ops/sync_k8s_configmaps.py --check`: the k8s copies of station.liq and the scripts
      match their sources.
- [ ] Database migrations reviewed (`alembic upgrade head` is forward only). Take a backup first.
- [ ] Release tag created: `git tag -a vX.Y.Z -m "..." && git push --tags`.

## Release (compose / single VM)
```bash
docker compose --profile ops run --rm backup sh /scripts/backup.sh     # fresh backup
git fetch --tags && git checkout vX.Y.Z
docker compose build
docker compose up -d api web orchestrator      # no audio impact: the safe playlist covers orchestrator restarts
# Only if station.liq or icecast changed (2–5 s gap; with --profile ha the standby covers it):
docker compose up -d liquidsoap
docker compose up -d icecast
```
Release a playout change in a quiet hour, and listen through the first RJ break.

## Release (k8s)
Build and push images tagged `vX.Y.Z` (not `latest`) for orchestrator, api, web and icecast. Set
the tags (`kustomize edit set image ...` or edit the manifests), run
`python ops/sync_k8s_configmaps.py`, then `kubectl apply -k k8s/`. ConfigMap changes need
`kubectl -n ai-rj rollout restart deploy/<name>`.

## Verify (10 minutes)
- [ ] `docker compose ps`: everything is Up or healthy.
- [ ] Probe OK, Grafana buffer climbing toward the target, no new alerts.
- [ ] One link and one break heard on air. The admin console loads. The player shows now-playing.

## Rollback
```bash
git checkout v<previous>
docker compose build && docker compose up -d api web orchestrator
docker compose up -d liquidsoap                # if playout changed
```
- k8s: `kubectl -n ai-rj rollout undo deploy/<name>`. For the script ConfigMap, re-apply the
  previous tag's `k8s/01-configmap.yaml`, then restart Liquidsoap.
- Database: if a migration must be undone and has no downgrade, restore the pre-release backup
  ([restore.md](restore.md)). This loses the data written since.
- Content (YAML in `CONTENT_DIR`): the admin content history (`/api/admin/content/history`), or
  restore `content.tar.gz`. On k8s the content seed is no-clobber. To force the release's content,
  run `kubectl -n ai-rj exec deploy/api -- sh -c 'cp -r /content/. /data/content/'`.

If the audio is wrong at any point during a release, turn on safe mode first
([safe-mode.md](safe-mode.md)), then investigate.
