# AI-RJ Station — Deployment Guide (Local & Production/Kubernetes)

**Audience:** a developer setting this up for the first time, on their laptop and then on a
production Kubernetes cluster. **Companion documents:** `README.md` (architecture and what's
been tested), `orchestrator/adk/README.md` (the ADK/MCP/RAG agent path), `k8s/README.md`
(manifest-by-manifest reference).

---

## 1. Architecture recap (read this before deploying)

Three long-running processes, plus one thing that isn't a process at all:

| Component | What it is | Scaling |
|---|---|---|
| **Icecast** | Public stream server (`live.mp3`) | Singleton in this project (see §7) |
| **Liquidsoap** | Playout engine — plays the queue, falls back to a safe playlist, pushes to Icecast | **Must be a singleton** — see §7 |
| **Orchestrator** | Python process: scheduling, rendering (LLM/agents → TTS → mix), pushes finished files to Liquidsoap over telnet | **Must be a singleton** — see §7 |
| **API** (`api/`) | FastAPI: now-playing (SSE/WebSocket), listener requests, admin console backend, `/metrics` | Stateless; 1 replica until now-playing fan-out uses Redis |
| **Web** (`web/`, React build served by nginx) | Player/admin pages (React + Vite, built in `ops/web/Dockerfile`); proxies `/api/`, `/ws/`, streams; serves HLS; rate limits + security headers (`web/nginx.conf`) | Stateless, scale freely |
| **Postgres 16 / Redis 7** | Station database / cache + pub-sub | Single instance (managed DB recommended in production) |
| **MCP servers** (`orchestrator/adk/mcp_servers/`) | *Not separate processes to deploy* — spawned as subprocesses **by the orchestrator itself** over stdio, only when `LLM=adk`. Nothing extra to run or expose. | N/A |

All three long-running components share one directory (`/data` — the music library, rendered
audio, `station.db`, `status.json`, the safe-playlist fallback). Locally that's a bind mount;
in Kubernetes it's a **ReadWriteMany PersistentVolumeClaim** — this single requirement is the
one production detail most likely to trip up a first attempt, so it gets its own callout in §6.1.

---

## 2. Prerequisites

| | Local | Production (Kubernetes) |
|---|---|---|
| OS | Linux (or WSL2) | Any conformant cluster, 1.28+ |
| Container tooling | Docker + Docker Compose, **or** none (native script) | A container registry you can push to |
| Storage | Local disk | **RWX-capable StorageClass** (AWS EFS / GCP Filestore / Azure Files / in-cluster NFS) |
| Networking | `localhost` | An Ingress controller (nginx, etc.), a DNS name you control |
| Secrets | `.env` file | A real secret store (native `Secret`, Sealed Secrets, External Secrets Operator, Vault, ...) |
| API keys (optional) | `ANTHROPIC_API_KEY` and/or `GOOGLE_API_KEY`, only if not using the offline template writer | Same, via your secret store |

---

## 3. Local setup — Option A: Docker Compose (recommended first run)

```bash
git clone <your-repo>          # or unzip the package
cd ai_rj_station
cp .env.example .env
```

Edit `.env`:
- Set `ICECAST_SOURCE_PASSWORD` / `ICECAST_ADMIN_PASSWORD` / `ICECAST_RELAY_PASSWORD` to your own
  values. If you leave them blank the stack still starts, but with the insecure built-in
  placeholders (`hackme`, `hackme-admin`, `hackme-relay`) — fine on your laptop, never in production.
- Leave `LLM=auto` and both API keys blank for a fully offline first run (template script
  writer + `espeak-ng` TTS). This is deliberately the zero-setup path — confirm the whole
  pipeline works before adding any external API dependency.
- Leave everything else at its default.

```bash
docker compose up --build
```

**Optional profiles** (combine freely, e.g. `docker compose --profile ops --profile logs up -d`):

| Profile | Adds | URLs (loopback only) |
|---|---|---|
| `ops` | Prometheus + alert rules, Alertmanager, Grafana (dashboard "AI-RJ Station"), Pushgateway, blackbox exporter, listener probe every 5 min, nightly backup | Grafana `localhost:3000` (run `./airj web` with `AIRJ_WEB_PORT=3001` alongside it), Prometheus `:9090`, Alertmanager `:9093` |
| `logs` | Loki + promtail (all container logs in Grafana → Explore) | via Grafana |
| `storage` | MinIO object store + buckets | `localhost:9001` |
| `ha` | Standby Liquidsoap; Icecast fails listeners over to `/standby.*` | — |
| `cdn` | nginx cache in front of the web edge (HLS) | `localhost:8088` (`CDN_PORT`) |
| `worker` | Arq render worker (set `RENDER_MODE=queue` on the orchestrator) | — |
| `restore` | `pitr-restore` one-shot (point-in-time recovery, see `docs/runbooks/restore.md`) | — |

> **Refresh (current `docker-compose.yml`):** Prometheus (`:9090`) and Grafana (`:3000`) are now
> part of the default `docker compose up -d --build`; `--profile ops` adds Alertmanager,
> Pushgateway, blackbox, the listener probe (records 55 s every 60 s: `PROBE_SECONDS`,
> `PROBE_EVERY_S`) and the daily backup. The `./airj` helper mentioned in this guide is **not
> found** in this repository; use the `docker compose` commands shown instead.

Secrets from files instead of `.env`: `docker compose -f docker-compose.yml -f
ops/compose/docker-compose.secrets.yml up -d` (instructions at the top of that file).
Operations: `docs/runbooks/` (dead air, safe mode, failover, restore, secret rotation, release).

**Verify it's working**, in order:
1. `docker compose ps` — core services (`icecast`, `liquidsoap`, `orchestrator`, `postgres`,
   `redis`, `api`, `web`) all `Up` (`volume-init` exits 0 by design). Player:
   `http://localhost/`, API docs: `http://localhost:8080/docs`, streams:
   `http://localhost:8000/live.mp3`, `/live.aac`, HLS: `http://localhost/hls/live.m3u8`.
2. `docker compose logs -f orchestrator` — look for lines like `queued rid=... plain ...` and
   `queued rid=... link ...` within the first minute or two.
3. Open `http://localhost:8000/live.mp3` in a browser or media player, or:
   ```bash
   docker compose exec orchestrator python3 probe.py http://icecast:8000/live.mp3 30
   ```
   `PROBE OK` with zero silences confirms real audio is flowing end to end.
4. Open `http://localhost/` (served by the `web` container) for the player and now-playing.

**Bring your own music**: drop `song.flac` + `song.json` pairs into `data/music/` (format in
the main README); the orchestrator rescans every 5 minutes. The bundled 6-track synthetic
library is there purely so the station has something to play immediately.

**Switch to a real LLM** (optional): set `ANTHROPIC_API_KEY` in `.env`, restart
(`docker compose up -d --force-recreate orchestrator`). **Switch to the ADK/multi-agent path**:
set `LLM=adk` and `GOOGLE_API_KEY` — see `orchestrator/adk/README.md` for what that unlocks.

---

## 4. Local setup — Option B: no Docker

For a machine where you can't or don't want to run Docker:

```bash
sudo apt install ffmpeg espeak-ng icecast2 liquidsoap gettext-base   # Debian/Ubuntu
pip install -r orchestrator/requirements.txt
./scripts/run_local.sh
```

This starts all three processes in one terminal (Ctrl-C stops all of them) and prints the
stream URL and log file locations. Same verification steps as above apply. See the top of
`scripts/run_local.sh` for the environment variables it respects (`LLM`, `TTS`,
`TARGET_BUFFER_S`, etc. — same names as `.env.example`).

---

## 5. Running the test suite locally

Do this before trusting any change, local or heading to production:

```bash
python3 orchestrator/rj_poc.py selftest                          # 20 tests, no network needed
python3 -m unittest discover -s tests -p "test_station.py"       # 19 tests, no network needed
python3 -m unittest tests.test_adk_integration                   # 15 tests, spawns real subprocesses, no API key needed
python3 -m unittest tests.test_healthcheck                       # 8 tests: k8s probe logic + heartbeat behaviour
```

All 62 should pass with nothing configured. See each README's "What was actually tested" table
for exactly what these do and don't cover (notably: none of them make a real LLM API call).

---

## 6. Production — Kubernetes

Manifests are in `k8s/`; `k8s/README.md` is the file-by-file reference. This section is the
narrative walkthrough.

### 6.1 The one non-negotiable: shared storage must be ReadWriteMany

The orchestrator pod **writes** to `/data` (rendered audio, `station.db`, `status.json`); the
Liquidsoap pod **reads** the same `/data` at the same time, potentially scheduled on a different
node. A default cloud block-storage class (EBS, GCE Persistent Disk, Azure Disk) is
**ReadWriteOnce** and will not satisfy both pods simultaneously — the second pod to try mounting
it will fail to schedule. You need one of:

- **AWS**: EFS via the `efs-csi-driver`
- **GCP**: Filestore via the `filestore-csi-driver`
- **Azure**: Azure Files
- **Self-managed**: an in-cluster NFS server + `nfs-subdir-external-provisioner` (or similar)

Set the resulting StorageClass name in `k8s/03-pvc.yaml` before applying anything.

### 6.2 Why the orchestrator and Liquidsoap are singletons (`replicas: 1`, `strategy: Recreate`)

Both Deployments use `strategy: Recreate` deliberately, not `RollingUpdate`:

- **Liquidsoap** holds the one live source connection to Icecast's `live.mp3` mount. Two
  instances would both try to push audio to the same mount — Icecast would reject the second,
  or worse, they'd fight for it during a rolling update's overlap window.
- **The orchestrator** writes to a **SQLite** database (`station.db`) and is the only client
  allowed to talk to Liquidsoap's unauthenticated telnet port. SQLite is not built for
  concurrent writers, and two orchestrators pushing to the same queue would double-schedule
  every segment. `Recreate` guarantees the old pod is fully terminated before the new one
  starts — a few seconds of the safe-playlist fallback during a deploy, never two brains at once.

**Icecast** could in principle run more than one replica behind a load balancer for read
traffic, but this project's manifests keep it single-replica too for simplicity — see §7 for
what real horizontal scaling of the *listener-facing* side would actually require (it's a
bigger change than just bumping `replicas:`).

### 6.3 Step-by-step

```bash
# 1. Build and push your four custom images (api and web use the project root as context)
docker build -t YOUR_REGISTRY/ai-rj-icecast:latest ./icecast
docker build -t YOUR_REGISTRY/ai-rj-orchestrator:latest ./orchestrator
docker build -f api/Dockerfile -t YOUR_REGISTRY/ai-rj-api:latest .
docker build -f ops/web/Dockerfile -t YOUR_REGISTRY/ai-rj-web:latest .
for i in icecast orchestrator api web; do docker push YOUR_REGISTRY/ai-rj-$i:latest; done
# Liquidsoap uses the public savonet/liquidsoap:v2.2.4 image directly — no build needed,
# and v2.2.4 specifically is the version this project's script was tested against.

# 2. Point every REPLACE_WITH_YOUR_REGISTRY placeholder at what you just pushed
grep -l REPLACE_WITH_YOUR_REGISTRY k8s/*.yaml | xargs sed -i 's#REPLACE_WITH_YOUR_REGISTRY#YOUR_REGISTRY#g'

# 3. Set the RWX StorageClass (see 6.1) in k8s/03-pvc.yaml

# 4. Prepare real secrets — do NOT apply 02-secret.example.yaml as-is
cp k8s/02-secret.example.yaml k8s/02-secret.yaml     # gitignore this file
# edit k8s/02-secret.yaml with real values, or generate it via your secret manager instead

# 5. Set your real hostname in k8s/08-ingress.yaml (and uncomment the TLS block once
#    cert-manager, or your provider's equivalent, is configured)

# 6. Apply everything
kubectl apply -k k8s/

# 7. Watch it come up
kubectl -n ai-rj get pods -w
kubectl -n ai-rj logs -f deploy/orchestrator
```

### 6.4 Verifying a fresh deployment

1. `kubectl -n ai-rj get pods` — all `Running`, orchestrator's `initContainer` (seed-demo-library)
   shows `Completed`.
2. `kubectl -n ai-rj exec deploy/orchestrator -- python3 healthcheck.py` — should print
   `status.json updated Ns ago` and exit 0. Add `--require-liquidsoap` to run the stricter
   readiness variant.
3. From inside the cluster (or via the Ingress once DNS is pointed): fetch
   `http://<your-hostname>/live.mp3` and confirm real audio — or run the same `probe.py`
   command from §3, targeting the public URL.
4. Check `kubectl -n ai-rj get cronjob ai-rj-stream-probe` and, after 5 minutes,
   `kubectl -n ai-rj get jobs` — confirm the scheduled probe is running and succeeding.

### 6.5 Config and secret changes after initial deploy

- **Non-secret config** (`CLOCK_PATTERN`, `TARGET_BUFFER_S`, `TTS_VOICE`, ...): edit
  `k8s/01-configmap.yaml`, `kubectl apply -k k8s/`, then
  `kubectl -n ai-rj rollout restart deploy/orchestrator` (ConfigMap changes don't
  auto-propagate into already-running pods).
- **Liquidsoap script changes**: edit `liquidsoap/station.liq` only, then run
  `python ops/sync_k8s_configmaps.py` (regenerates and byte-verifies the copy in
  `k8s/01-configmap.yaml`; `--check` for CI). Apply, then
  `kubectl -n ai-rj rollout restart deploy/liquidsoap deploy/liquidsoap-standby`. The same script
  handles `scripts/backup.sh`, `scripts/restore.sh` and `ops/probe/probe_push.py`
  (`k8s/16-scripts-configmap.yaml`).
- **Secrets** (new API key, rotated Icecast password): update `k8s/02-secret.yaml` (or your
  secret manager), apply, then restart the affected deployment(s).

---

## 7. Scaling & HA limitations — read this before promising an SLA

This is a **single-station broadcast pipeline**, not a horizontally scalable web service, and
the manifests are deliberately built around that fact rather than hiding it:

| What you might want | Why it doesn't just work here | What it would actually take |
|---|---|---|
| Multiple orchestrator replicas for HA | Double-scheduling into one Liquidsoap queue; two writers to one SQLite file | Move scheduling state to a real multi-writer database (Postgres) and add distributed locking/leader election so only one instance renders at a time |
| Multiple Liquidsoap replicas | Two sources fighting for one Icecast mount | Not generally meaningful for a single live station — this is inherently a singleton per station |
| Scaling Icecast for many listeners | Works for a while vertically, but one Icecast process has a real connection ceiling | Put a CDN or relay layer (Icecast relay mode, or HLS via a packager) in front, as described in the original implementation plan's §7.3 |
| Multiple independent stations | Not supported by this codebase's data model (one `DATA_DIR`, one Liquidsoap queue) | Each station needs its own Deployment set + PVC + `DATA_DIR` — i.e., repeat this whole manifest set per station (a Helm chart or Kustomize overlay per station is the natural next step, not built here) |

**Playout standby (ENG-097)**: `k8s/15-liquidsoap-standby.yaml` / compose profile `ha` runs a second
Liquidsoap (same script, `PLAYOUT_ROLE=standby`) on its own safe playlist; Icecast's
`fallback-mount` moves listeners to it within seconds when the primary drops. It does not mirror
the AI queue and Icecast stays a single point of failure — see `docs/runbooks/failover.md`.

What gets you resilience today, for **one station** (not elastic scale): Liquidsoap's safe
playlist covers any orchestrator downtime — that part **was verified live** (orchestrator killed
mid-broadcast, zero silence; see the main README). The `Recreate` rollouts and the probe CronJob
are schema-validated but have not yet been exercised on a real cluster (see §12).

---

## 8. Backup & disaster recovery

Everything that matters persists in the RWX PVC:

| Path | What it is | Backup priority |
|---|---|---|
| `/data/music/*.flac` + `*.json` | Your music library and its facts | High — likely irreplaceable/expensive to rebuild |
| `/data/station.db` | Play history, schedule log (SQLite) | Medium — loses history/rotation-fairness on loss, not catastrophic |
| `/data/safe/` | Fallback playlist | Low — easy to regenerate or re-upload |
| `/data/rendered`, `/data/cache`, `/data/tmp` | Derived, regenerable audio | None — safe to exclude from backups entirely |

Snapshot the PVC on whatever cadence your storage backend supports (EFS/Filestore/Azure Files
all have native snapshot mechanisms), excluding `rendered/cache/tmp/hls` if your backup tool
supports path exclusion, to keep backups small.

In addition, `scripts/backup.sh` (k8s CronJob `ai-rj-backup` in `14-backup-cronjob.yaml`, compose
`backup` service in the `ops` profile) takes a nightly `pg_dump` of Postgres plus `content/` and
the media folders, keeps 14 days, optionally copies off-site (`BACKUP_S3_URI`), and
`scripts/restore.sh` restores it after verifying checksums. Point-in-time recovery (WAL
archiving) is not implemented — see `docs/runbooks/restore.md`.

> **Refresh (compose):** `docker-compose.yml` now archives WAL into the `walarchive` volume
> (`WAL_ARCHIVE_TIMEOUT_S`), the backup service adds a `pg_basebackup` (`PG_BASEBACKUP=auto`), and
> the `restore` profile runs point-in-time recovery:
> `docker compose --profile restore run --rm pitr-restore /backups/<ts> --db --target-time '<time>' --yes`
> (stop `orchestrator api postgres` first; see the comments above `pitr-restore` in
> `docker-compose.yml`). Kubernetes: WAL archiving and the base backup are in
> `k8s/10-postgres.yaml` and `k8s/14-backup-cronjob.yaml` (see the comments at the top of
> `10-postgres.yaml` for the recovery steps).

---

## 9. Security checklist

- [ ] `k8s/02-secret.yaml` (or equivalent) is **not** committed to git.
- [ ] `NetworkPolicy` applied — confirm with `kubectl -n ai-rj get networkpolicy` — so
      Liquidsoap's telnet port (1234, no authentication) is unreachable from outside the
      orchestrator pod.
- [ ] Ingress has TLS configured before any real public traffic (uncomment and complete the
      `cert-manager` annotation / `tls:` block in `k8s/08-ingress.yaml`).
- [ ] Icecast source/admin/relay passwords are real, unique, and rotated periodically (rotate =
      update secret, restart `liquidsoap` and `icecast` deployments).
- [ ] If `LLM=adk`, `GOOGLE_API_KEY` is scoped/restricted per your provider's key-scoping
      options, same as you would for any other server-side API key.
- [ ] Secrets come from files/vault, not `.env` (`ops/compose/docker-compose.secrets.yml`, or a
      Secret synced from your vault) and the rotation runbook (`docs/runbooks/secret-rotation.md`)
      has been rehearsed.
- [ ] `INTERNAL_TOKEN` and `ADMIN_TOKEN` are long random values; `/internal/` and `/metrics` are not
      reachable from the internet (nginx returns 404 for them).
- [ ] Admin accounts: at least two named Super Admins exist (`./airj admin create`), every operator
      has their own account with the least role they need, `ADMIN_TOKEN_ENABLED=0` (break-glass token
      off), `ADMIN_BOOTSTRAP_PASSWORD` removed from the environment, and `AUTH_COOKIE_SECURE=1`
      behind https.
- [ ] Listener endpoints go through the web nginx (per-IP rate limits on `/api/requests`, connection
      caps on streams, security headers); put a real WAF/CDN (Cloudflare, AWS WAF, ModSecurity CRS)
      in front before a public launch, and enable CAPTCHA (Turnstile) on the request form.
- [ ] The harbor port 8005 is reachable only from the studio's IP (firewall /
      `loadBalancerSourceRanges`), never 1234.
- [ ] Resource `limits` are set (they are, in the manifests) so a runaway process can't starve
      the node — revisit the numbers once you have real usage data (see §10).

---

## 10. Resource sizing — starting points, not measurements

The `requests`/`limits` in the manifests are reasonable starting points based on what each
process does, **not** numbers measured under real production load (this project's testing was
done in a sandbox without a live model API key — see each README's testing table). Treat them
as a starting point and tune from your own metrics:

- **Orchestrator**: the baseline (`LLM=auto`/`template`) is light — mostly waiting on
  network/subprocess calls. `LLM=adk` adds several MCP subprocess spawns per agent turn; if you
  use that path, watch memory under real load and adjust `limits.memory` accordingly.
- **Liquidsoap**: fairly constant regardless of load — it's playing one stream.
- **Icecast**: scales with **listener count**, not station complexity — the `50m`/`64Mi`
  request in the manifest assumes a small number of concurrent listeners; increase well before
  you approach real audience numbers, and see §7 for the point at which you need a CDN/relay
  layer instead of just bigger limits.

---

## 11. Troubleshooting

| Symptom | Likely cause | Check |
|---|---|---|
| Liquidsoap pod stuck `Pending` | PVC isn't RWX, or two pods can't both mount it | `kubectl -n ai-rj describe pod <liquidsoap-pod>` for a mount/scheduling error; confirm the StorageClass |
| Orchestrator `CrashLoopBackOff` immediately | Missing/invalid `GOOGLE_API_KEY` with `LLM=adk`, or a bad `CLOCK_PATTERN` value | `kubectl -n ai-rj logs deploy/orchestrator --previous` |
| Stream reachable but silent | Check the fallback is actually playing — likely the queue never fills | `kubectl -n ai-rj logs deploy/orchestrator` for repeated render failures; `python3 healthcheck.py` inside the pod |
| Orchestrator pod `Running` but `0/1 Ready` | Working as designed while it cannot reach Liquidsoap: readiness requires it, liveness deliberately does not, so the pod is *not restarted* (a restart couldn't fix it). Check the Liquidsoap pod. | `kubectl -n ai-rj get pods`; `cat /data/status.json` shows `"liquidsoap_reachable": false` |
| `startupProbe`/`livenessProbe` failing and the pod keeps restarting | `status.json` genuinely stale — the orchestrator loop is stuck, or `DATA_DIR` differs between the ConfigMap and the actual mount path | `kubectl -n ai-rj exec deploy/orchestrator -- cat /data/status.json` |
| Listeners can reach the stream from inside the cluster but not externally | Ingress/DNS/TLS misconfigured | `kubectl -n ai-rj describe ingress ai-rj-stream`; confirm DNS points at the Ingress controller's external IP |
| Local Docker Compose: `icecast` unhealthy | Password mismatch between `.env` and what Liquidsoap is configured with | Confirm `ICECAST_SOURCE_PASSWORD` matches in both places (docker-compose.yml wires the same variable to both) |

---

## 12. What was and wasn't verified for this guide specifically

Consistent with the rest of this project, here's the honest boundary:

| Claim | Verified how |
|---|---|
| Every `k8s/*.yaml` manifest is structurally valid Kubernetes 1.31 | **Yes** — checked with the `kubernetes-validate` tool against the real K8s OpenAPI schema (not just YAML syntax) |
| The embedded Liquidsoap script in `k8s/01-configmap.yaml` exactly matches the tested `liquidsoap/station.liq` | **Yes** — verified byte-for-byte via a script-generated diff, after an earlier hand-typed attempt was caught introducing a bug (missing telnet-enable lines) — worth knowing if you edit it by hand in future |
| `healthcheck.py`'s staleness logic | **Yes** — 5 unit-test cases (missing file, fresh, stale, malformed, missing field) |
| Liveness must not fail (and restart the pod) merely because Liquidsoap is down | **Yes** — found while writing the probes: the loop originally stopped refreshing `status.json` whenever Liquidsoap was unreachable. Fixed with a heartbeat, covered by `tests/test_healthcheck.py`, mutation-checked (the test fails with the fix removed), and confirmed with real processes: with a real Liquidsoap killed, `status.json` kept refreshing, liveness stayed healthy and readiness failed |
| The idempotent seed initContainer (`seed_demo_library.py`'s skip-if-populated logic) | **Yes** — tested both branches directly |
| The manifests actually deploying and running on a **live cluster** | **No** — this development environment has no Kubernetes cluster available. Apply to a staging namespace/cluster first, work through §6.4's verification steps, before production traffic |
| `docker-compose.yml`, `ops/**/*.yml`, all `k8s/*.yaml` parse; k8s manifests pass `kubernetes-validate --strict` (1.31); Grafana dashboard is valid JSON | **Yes** |
| Generated ConfigMaps (`station.liq`, backup/restore/probe scripts) byte-identical to sources | **Yes** — `ops/sync_k8s_configmaps.py --check` |
| `scripts/backup.sh` → `scripts/restore.sh` round trip (SQLite mode, content, media, checksums) | **Yes**, locally; the Postgres path (`pg_dump`/`pg_restore`) is not exercised |
| `ops/probe/probe_push.py` pass/fail exit codes and Pushgateway payload | **Yes**, against a local HTTP stream and a fake Pushgateway |
| The extended `station.liq` (blank guard, emergency rotation, harbor + delay/dump, AAC, HLS, now-playing POST, standby role) type-checks and behaves on Liquidsoap 2.2.4 | **No** — no Docker here. Run `ops/check_configs.sh` (`liquidsoap --check`) and the drills in `docs/runbooks/` before production |
| nginx config, Prometheus rules, Alertmanager config load in the real binaries | **No** — `ops/check_configs.sh` does it where Docker exists |
| `docker compose up --build` end to end | **No** — no Docker available in this environment (the underlying station itself, run without Docker via `scripts/run_local.sh`, **was** verified live — see the main README) |
| A real LLM/agent call in production (Anthropic or Gemini) | **No** — no API key available in this environment; the fallback behavior when a call fails *was* verified (see `orchestrator/adk/README.md`) |

---

## 13. On-prem station server and broadcast integration (AIRJ-129)

This section covers installing the station at a broadcaster (on their premises or in their
cloud) and connecting it to their studio. Which integration mode applies (A, B or C) is in
`docs/INTEGRATION.md`; the client's answers come from `docs/INTEGRATION_QUESTIONNAIRE.md`; the
cutover is `docs/runbooks/go-live.md`.

### 13.1 Station server: Docker Compose (default)

One Ubuntu 22.04/24.04 machine, 4 vCPU / 8 GB RAM / 100+ GB SSD, no GPU (sizing from
`scripts/provision_vm.sh`).

```bash
# Option 1: provisioning script (Docker, ufw firewall, swap, systemd unit ai-rj.service, nightly backups)
sudo REPO_URL=<your-repo-url> LIVE_SOURCE_CIDR=<studio-ip>/32 ./scripts/provision_vm.sh
sudo APP_DIR=/opt/ai-rj LIVE_SOURCE_CIDR=<studio-ip>/32 ./scripts/provision_vm.sh   # code already copied
# Option 2: cloud VM user data: ops/cloud-init.yaml (edit the values in write_files first)

# Option 3: by hand, from ai_rj_station/
cp .env.example .env            # then fill in the secrets (13.3)
docker compose up -d --build
docker compose --profile ops up -d      # paging, probe, backups (recommended for production)
docker compose ps
```

`provision_vm.sh` opens SSH, HTTP(S) and Icecast 8000, and the harbor port 8005 **only** from
`LIVE_SOURCE_CIDR`. `ai-rj.service` runs `docker compose up -d --build --remove-orphans`, so the
station comes back after a reboot.

### 13.2 Kubernetes option

`k8s/` holds the same stack (`kubectl apply -k k8s/`); the walkthrough is §6 and `k8s/README.md`.
Broadcast-specific notes:

- Harbor: Service port 8005 (`k8s/05-liquidsoap.yaml`). To accept the studio encoder from outside
  the cluster, expose **only** 8005 through a separate `LoadBalancer` Service restricted with
  `loadBalancerSourceRanges` to the studio IP (never 1234). `k8s/07-networkpolicy.yaml` allows 8005.
- Mirror relay on Kubernetes is **not supported yet**: the Liquidsoap script embedded in
  `k8s/01-configmap.yaml` is out of date (`python ops/sync_k8s_configmaps.py --check` reports
  "out of date"; it has no `airj.relay`), and the ConfigMap sets neither `MUSIC_SOURCE` nor
  `RELAY_DEFAULT`. Running `python ops/sync_k8s_configmaps.py` and adding those keys is required
  before using Mode C on k8s.

### 13.3 Environment and secrets

- Every setting is listed, with a comment, in `.env.example`. Copy it to `.env` and fill it in.
  Never commit `.env` (it is in `.gitignore`), and never paste values into tickets or docs.
- Secrets that must be changed from the built-in development placeholders before go-live:
  `ICECAST_SOURCE_PASSWORD`, `ICECAST_ADMIN_PASSWORD`, `ICECAST_RELAY_PASSWORD`, `HARBOR_PASSWORD`,
  `CLIENT_HARBOR_PASSWORD` (if the `/client` mount is used), `INTERNAL_TOKEN`, `ADMIN_TOKEN`,
  `POSTGRES_PASSWORD` (and the matching `DATABASE_URL`), `GRAFANA_ADMIN_PASSWORD`, plus any API keys
  you use (`ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`, `AZURE_SPEECH_KEY`, `ELEVENLABS_API_KEY`).
- Better than `.env`: one file per secret with `ops/compose/docker-compose.secrets.yml` (every
  component reads `NAME_FILE` before `NAME`), or Vault with `ops/compose/docker-compose.vault.yml`.
  Kubernetes: `k8s/02-secret.example.yaml` -> your own `k8s/02-secret.yaml` (gitignored) or a
  secret manager. Rotation: `docs/runbooks/secret-rotation.md`.
- Compose passes settings to the containers explicitly (there is no `env_file`). A variable that
  is in `.env.example` but not in the service's `environment:` block in `docker-compose.yml` has no
  effect under compose. Examples found while writing this: `HARBOR_PORT` (compose maps 8005
  directly), `CLIENT_HARBOR_PASSWORD` (the `/client` mount then uses `HARBOR_PASSWORD`),
  `DB_AUTO_MIGRATE` and `PROGRAMS_AUTO_MIGRATE` (the containers use their default, `1`).

### 13.4 Database migrations

- **Automatic.** With PostgreSQL, the orchestrator and the API run `alembic upgrade head` when they
  start (`orchestrator/models/store.py`, guarded by a Postgres advisory lock so both can start
  together). Migrations live in `orchestrator/models/migrations/versions/` (0001 to 0007). With
  SQLite (empty `DATABASE_URL`) the tables are created directly without Alembic.
- **By hand** (`DB_AUTO_MIGRATE=0`, see the compose caveat in 13.3):
  ```bash
  docker compose exec orchestrator alembic upgrade head        # alembic.ini is in /app
  kubectl -n ai-rj exec deploy/orchestrator -- alembic upgrade head
  ```
- Migrations are forward only. Take a backup first (`docs/runbooks/release-rollback.md`).

### 13.5 Creating the first admin

Two real mechanisms (`api/manage_users.py`, `api/auth.py`):

1. **CLI (preferred).** The password is prompted twice, so it never lands in shell history:
   ```bash
   docker compose exec api python manage_users.py create --email <you@example.com> --name "<Your Name>" --role super_admin
   docker compose exec api python manage_users.py list
   # k8s
   kubectl -n ai-rj exec -it deploy/api -- python manage_users.py create --email <you@example.com> --name "<Your Name>"
   ```
   Other subcommands: `set-password`, `set-role`, `deactivate`, `activate`, `unlock`,
   `revoke-sessions`, `roles`. Non-interactive: `--password-stdin`.
2. **Bootstrap on first start.** Set `ADMIN_BOOTSTRAP_EMAIL` and `ADMIN_BOOTSTRAP_PASSWORD` (and
   optionally `ADMIN_BOOTSTRAP_NAME`) before the API's first start with no accounts. The API creates
   that Super Admin and forces a password change at first sign-in. Remove
   `ADMIN_BOOTSTRAP_PASSWORD` afterwards.

Then create named accounts for every operator and set `ADMIN_TOKEN_ENABLED=0` (break-glass token
off) — see the §9 checklist.

### 13.6 Schedule and music library import

**Programme schedule (grid).**
- Source of truth is the database; edit it in the admin console Programs tab
  (`/api/admin/programs`).
- Initial load from `content/programs.yaml`: the API migrates it into an empty database on start
  (`PROGRAMS_AUTO_MIGRATE`, default on). To run it yourself (dry run first, then apply):
  ```bash
  docker compose exec orchestrator python migrate_programs.py              # validate + plan, writes nothing
  docker compose exec orchestrator python migrate_programs.py --apply      # idempotent upsert by program id
  ```
  Or over the API (Super Admin): `GET /api/admin/programs/migration` (status) and
  `POST /api/admin/programs/migration?apply=true`.
- Importing a broadcaster's grid export (CSV / Excel / XML from their scheduler): **not supported
  yet**. Convert it into `content/programs.yaml` format (or enter it in the Programs tab).

**Music library.**
- Set `MUSIC_HOST_DIR` in `.env` to the songs folder on the host (sub-folders = mood folders). It is
  mounted read-only at `/data/music` in Liquidsoap, the orchestrator and the API. After changing it,
  recreate the containers (`docker compose up -d`).
- Import: admin console **Scan folder** (On air or Songs tab) = `POST /api/admin/onair/scan`, which
  runs `orchestrator/library_scan.py` (MP3, M4A, AAC, FLAC, WAV, OGG, Opus; title/artist from tags or
  `Artist - Title` file names; re-scans are idempotent). From a shell:
  `docker compose exec api python /app/orchestrator/library_scan.py /data/music`.
- Single uploads: admin Library upload (`POST /api/admin/library/upload`, limit
  `LIBRARY_UPLOAD_MAX_MB`).
- Full analysis with sidecar JSON and licence checks for the automatic `library` flow:
  `python ingest.py <music_dir> [--write] [--db <url>] [--musicbrainz]` (from `orchestrator/`; see
  its docstring). Tracks without a licence reference are stored inactive unless `--allow-unlicensed`.

### 13.7 Icecast and harbor

| What | Where | Notes |
|---|---|---|
| Icecast listener port | `8000` (compose publishes `8000:8000`) | Mounts `/live.mp3` (MP3 128k), `/live.aac` (AAC-LC 64k, `AAC_ENABLED`); `/standby.*` with `--profile ha` |
| Icecast config | `icecast/icecast.xml.tmpl`, rendered by `icecast/entrypoint.sh` | `ICECAST_SOURCE_PASSWORD`, `ICECAST_ADMIN_PASSWORD`, `ICECAST_RELAY_PASSWORD`, `PUBLIC_HOSTNAME` (-> `ICECAST_HOSTNAME`), `ICECAST_MAX_CLIENTS`, `ICECAST_YP*`, `ICECAST_STREAM_*` |
| Web edge | `WEB_PORT` (default 80) | Player, admin, `/api/`, `/hls/live.m3u8`, and `/live.mp3` / `/live.aac` proxied to Icecast. TLS: not in compose; terminate HTTPS in front (or k8s Ingress) |
| Harbor (live input) | `${HARBOR_BIND:-127.0.0.1}:8005` | `HARBOR_ENABLED` (default true), `HARBOR_PASSWORD`, `BROADCAST_DELAY_S` (default 7 s). Highest priority on air; falls back to programming after the source disconnects or 10 s of silence |
| Client harbor mount | same port, mount `/client` | `CLIENT_HARBOR_ENABLED=true`. Airs only when the orchestrator queue is empty (before the safe playlist) |
| Liquidsoap control | telnet 1234 | Internal only, no auth, never published. `airj.dump` / `airj.rearm` / `live.stop` for the live input (see `docs/runbooks/README.md`) |

Admin API equivalents for the live input: `POST /api/admin/dump`, `POST /api/admin/rearm`.

### 13.8 Connecting the client's studio encoder (Mode B)

1. Open the port: set `HARBOR_BIND=0.0.0.0` in `.env` **and** firewall 8005 to the studio IP only
   (`LIVE_SOURCE_CIDR` with `provision_vm.sh`, or your own firewall). Recreate Liquidsoap:
   `docker compose up -d liquidsoap`.
2. Give the studio engineer, over the agreed secure channel:
   - server: the station's address, port `8005`
   - type: Icecast (Icecast 2 source), user `source`
   - mount: `/live` (presenter / live programme) or `/client` (backup programme feed)
   - password: the value of `HARBOR_PASSWORD` (the env name is all that goes in tickets)
   - format: MP3 or AAC, 128 kbps or better
3. Test: when the encoder connects, `docker compose logs -f liquidsoap` shows the switch to the
   live source and an `ON AIR: live` line after the broadcast delay; `airj.status` shows
   `harbor=true`. Disconnect and confirm programming returns.
4. Automatic AI-RJ takeover when the studio goes quiet: see `docs/runbooks/takeover.md`.

### 13.9 MUSIC_SOURCE=mirror with the Live stream / On air switch (Mode C)

`MUSIC_SOURCE` is read by both the orchestrator and Liquidsoap. Values: `library` (automatic music
library, default), `feed` (relay `CLIENT_FEED_URL` as the music, AI RJ breaks every
`FEED_BREAK_EVERY_S`), `select` (AI RJ talks, then songs picked in the On air console; bed from
`WAIT_BED_DIR`), `mirror` (below).

```bash
# .env
MUSIC_SOURCE=mirror
CLIENT_FEED_URL=<client's Shoutcast/Icecast stream URL>
RELAY_DEFAULT=true          # listeners hear the live stream at start-up
MUSIC_HOST_DIR=<our songs folder>
docker compose up -d liquidsoap orchestrator
```

- The orchestrator reads the stream's titles (`orchestrator/feed.py`, `LiveSignal`): RJ title or
  empty title for `FEED_RJ_MIN_S` = live RJ talking -> our AI RJ talks; `Artist - Title` = a song ->
  one of our local songs. Tuning: `FEED_DEBOUNCE_S`, `MIRROR_SYNC` (`boundary` | `immediate`),
  `MIRROR_MATCH_TITLES`, `MIRROR_SONGS_ONLY_MAX_S`, `LINK_SECONDS`.
- Admin console, On air tab: **"Listeners & RJ see: Live stream | On air"**. *Live stream*
  relays the client's stream to our listeners; *On air* puts our own station on air (AI RJ + local
  songs). The switch is stored as setting `listener_source` (`live` | `onair`) via
  `POST /api/admin/onair/source` (body `{"source": "live"}` or `{"source": "onair"}`), and applied
  to Liquidsoap as telnet `airj.relay on|off`. The orchestrator re-applies the setting on change
  and every 60 s, so after a Liquidsoap restart `RELAY_DEFAULT` only plays for a few seconds.
- A dropped live stream falls back to our station. The harbor live input (13.8) still has priority
  over both.
- Without `CLIENT_FEED_URL` the orchestrator logs `MUSIC_SOURCE=mirror needs CLIENT_FEED_URL` and
  runs the schedule only.
- `FEED_BLANK_GUARD` (default false) puts the silence detector over a relayed feed; leave it off
  unless tested (see the comments in `liquidsoap/station.liq` section 4).
- Note: the `.env.example` comment block for mirror mode still says the live audio is "never
  relayed"; the relay described here is the current behaviour (`liquidsoap/station.liq` 5b).
