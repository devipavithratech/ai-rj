# AI-RJ on Kubernetes — manifest reference

Companion to `DEPLOYMENT.md` (the full walkthrough). This file is the quick reference for what
each manifest does and the order to apply them in.

## Files, in apply order

| File | Kind(s) | Purpose |
|---|---|---|
| `00-namespace.yaml` | Namespace | Everything lives in `ai-rj` |
| `01-configmap.yaml` | ConfigMap ×2 | Non-secret env vars; the Liquidsoap script (generated, byte-identical to `liquidsoap/station.liq`) |
| `02-secret.example.yaml` | Secret | **Template only** — copy, fill in real values (or generate via your secret manager), rename, then apply |
| `03-pvc.yaml` | PersistentVolumeClaim | **Must be ReadWriteMany** — see the comment in the file before you apply it |
| `04-icecast.yaml` | Deployment, Service | Public-facing stream server |
| `05-liquidsoap.yaml` | Deployment, Service | Playout engine: telnet 1234 (internal only), harbor 8005 (live / client feed), writes HLS to the PVC `hls/` subdir |
| `06-orchestrator.yaml` | Deployment | The brain — includes an idempotent seed initContainer and exec-based health probes |
| `07-networkpolicy.yaml` | NetworkPolicy ×7 | Default-deny + explicit allows: telnet only from the orchestrator; Postgres/Redis only from API/orchestrator/backup; API from web, Liquidsoap, orchestrator and the `monitoring` namespace |
| `08-ingress.yaml` | Ingress | `/live.mp3`, `/live.aac` → Icecast; everything else → web (player, `/api/`, `/ws/`, `/hls/`). CDN notes inside |
| `09-probe-cronjob.yaml` | CronJob | Runs `probe.py` every 5 minutes via `probe_push.py`, pushing `probe_success` etc. to a Pushgateway |
| `10-postgres.yaml` | StatefulSet, Service | Postgres 16 on its own RWO volume (managed DB recommended for production) |
| `11-redis.yaml` | Deployment, Service | Redis 7, disposable cache / pub-sub |
| `12-api.yaml` | Deployment, Service | FastAPI backend (`api/Dockerfile`), seeds `CONTENT_DIR=/data/content` from its image |
| `13-web.yaml` | Deployment, Service | nginx edge serving the React build (multi-stage `ops/web/Dockerfile` + `web/nginx.conf`): rate limits, security headers, HLS |
| `14-backup-cronjob.yaml` | PVC, CronJob | Nightly `scripts/backup.sh` (pg_dump + content + media) into `ai-rj-backups`, 14-day retention |
| `15-liquidsoap-standby.yaml` | Deployment | Optional hot-standby playout; Icecast fails listeners over to `/standby.*` |
| `16-scripts-configmap.yaml` | ConfigMap | **Generated**: backup.sh, restore.sh, probe_push.py |

Apply everything at once with `kubectl apply -k k8s/` (uses `kustomization.yaml`), or one file
at a time in the order above if you'd rather watch each step.

## Before you apply anything

1. Build and push the four custom images to a registry your cluster can pull from, and replace
   every `REPLACE_WITH_YOUR_REGISTRY/...` (`grep -l REPLACE_WITH_YOUR_REGISTRY k8s/*.yaml`):
   ```bash
   docker build -t $REG/ai-rj-icecast:$TAG ./icecast
   docker build -t $REG/ai-rj-orchestrator:$TAG ./orchestrator
   docker build -f api/Dockerfile -t $REG/ai-rj-api:$TAG .
   docker build -f ops/web/Dockerfile -t $REG/ai-rj-web:$TAG .
   ```
2. Confirm your cluster has an **RWX-capable StorageClass** (AWS EFS, GCP Filestore, Azure Files,
   or in-cluster NFS) and set it in `03-pvc.yaml`. A default RWO class (EBS/GCE PD/Azure Disk)
   will not work — the orchestrator and Liquidsoap pods read/write the same volume at once.
3. Copy `02-secret.example.yaml` to `02-secret.yaml` (gitignored), fill in real passwords/API
   keys, and either apply it directly or run it through your cluster's secret manager instead.
4. Set the real hostname in `08-ingress.yaml` and confirm an Ingress controller is installed.
5. Observability is not part of this kustomization: install kube-prometheus-stack (namespace
   `monitoring`), load `ops/prometheus/alerts.yml` as a `PrometheusRule`, add a Pushgateway, a
   ServiceMonitor or scrape annotation for `api:8080/metrics`, and import
   `ops/grafana/dashboards/station.json`.

## Generated files: never hand-edit

`01-configmap.yaml` embeds `liquidsoap/station.liq`, and `16-scripts-configmap.yaml` embeds
`scripts/backup.sh`, `scripts/restore.sh` and `ops/probe/probe_push.py`. kustomize cannot load
files outside `k8s/`. After changing any of those sources, run:

```bash
python ops/sync_k8s_configmaps.py          # regenerate + verify byte-for-byte
python ops/sync_k8s_configmaps.py --check  # CI: fails if a copy is stale
```

## What's validated vs. not

All manifests, including files 10–16 and the October 2026 edits to 01/02/05/06/07/08/09, pass
`kubernetes-validate --strict` against the Kubernetes 1.31 OpenAPI schema, and the generated
ConfigMaps are verified byte-identical to their sources.

That is genuine structural validation (required fields, types, allowed enum values), not just
YAML syntax. None of this has been applied to a **live cluster**, because this development
environment has no cluster to apply it to. Treat this as carefully authored and schema-checked,
not as "deployed and confirmed working" — do a first apply into a staging namespace/cluster
before pointing real traffic at it. `DEPLOYMENT.md` has the full verification checklist.
