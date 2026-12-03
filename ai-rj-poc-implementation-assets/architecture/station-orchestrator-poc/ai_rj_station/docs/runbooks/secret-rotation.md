# Secret rotation (ENG-099)

Every component reads `NAME_FILE` before `NAME`: the orchestrator and API through
`paths.secret()`, Liquidsoap through `secret()` in station.liq, Icecast through `entrypoint.sh`,
Postgres and Grafana natively. In production, keep secrets in files (Docker secrets overlay
`ops/compose/docker-compose.secrets.yml`) or in a k8s Secret fed by your vault (External Secrets
Operator, Sealed Secrets, Vault Agent). Never use `.env` in production.

Rotate on a schedule (90 days), whenever someone with access leaves, and immediately after any
suspected leak.

| Secret | Used by | Restart after change | Listener impact |
|---|---|---|---|
| `ICECAST_SOURCE_PASSWORD` | Icecast, Liquidsoap (+ standby) | icecast, then liquidsoap | ~2–5 s gap (do it in a quiet hour) |
| `ICECAST_ADMIN_PASSWORD`, `ICECAST_RELAY_PASSWORD` | Icecast (relays) | icecast | listeners reconnect (players retry) |
| `HARBOR_PASSWORD` / `CLIENT_HARBOR_PASSWORD` | Liquidsoap, studio encoders | liquidsoap | gap as above; update the encoders too |
| `INTERNAL_TOKEN` | Liquidsoap → API | api and liquidsoap together | now-playing pushes fail until both have it (audio unaffected) |
| `ADMIN_TOKEN` | API, admin users | api | admins log in again |
| `POSTGRES_PASSWORD` + `DATABASE_URL` | Postgres, orchestrator, API, backup | see below | none |
| `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`, `AZURE_SPEECH_KEY`, `ELEVENLABS_API_KEY`, `RJ_ESCALATION_WEBHOOK` | orchestrator, API | orchestrator, api | none (the buffer covers the restart) |
| `GRAFANA_ADMIN_PASSWORD` | Grafana | grafana | none |

## Procedure: Icecast source password (compose, secrets overlay)
```bash
F="-f docker-compose.yml -f ops/compose/docker-compose.secrets.yml"
openssl rand -hex 24 > secrets/icecast_source.new && mv secrets/icecast_source.new secrets/icecast_source
docker compose $F up -d --force-recreate icecast
docker compose $F up -d --force-recreate liquidsoap liquidsoap-standby
docker compose exec orchestrator python3 probe.py http://icecast:8000/live.mp3 15   # PROBE OK
```
With plain `.env`: edit the value in `.env`, then run the same two `up -d --force-recreate` commands.

## Procedure: Postgres password
The `POSTGRES_PASSWORD` env var only takes effect when the data volume is first created. For an
existing database, change it in SQL first:
```bash
NEW=$(openssl rand -hex 24)
docker compose exec postgres psql -U airj -d airj -c "ALTER USER airj WITH PASSWORD '$NEW';"
# update POSTGRES_PASSWORD (or secrets/postgres_password) AND both DATABASE_URL forms, then:
docker compose up -d --force-recreate orchestrator api
```

## Procedure: Vault (ENG-099, `ops/compose/docker-compose.vault.yml`)
With `VAULT_ADDR` set, `paths.secret(NAME)` asks Vault first (KV v2 `secret/ai-rj`, key `NAME` or
`name`), so the orchestrator and API read secrets straight from Vault and re-read them every
`VAULT_CACHE_TTL_S` (default 300 s). A key missing from Vault falls through to `NAME_FILE` / `NAME`;
with `VAULT_REQUIRED=1` (the overlay's default) an unreachable Vault is an error instead of a silent
fallback. Icecast and Liquidsoap cannot talk to Vault: the one-shot `vault-render` service writes their
secrets into files (`/run/vault-secrets/<name>`) that they read through `*_FILE`.
```bash
F="-f docker-compose.yml -f ops/compose/docker-compose.vault.yml"
NEW=$(openssl rand -hex 24)
# 1. write the new value (patch keeps the other keys); dev Vault: VAULT_TOKEN=dev-root-token
docker compose $F exec vault vault kv patch secret/ai-rj icecast_source_password="$NEW"
docker compose $F exec vault vault kv get -field=icecast_source_password secret/ai-rj   # check
# 2. secrets consumed as files (Icecast / Liquidsoap): re-render, then restart in this order
docker compose $F run --rm vault-render
docker compose $F up -d --force-recreate icecast
docker compose $F up -d --force-recreate liquidsoap liquidsoap-standby
docker compose exec orchestrator python3 probe.py http://icecast:8000/live.mp3 15   # PROBE OK
```
Which steps each key needs:

| Vault key | After `kv patch` |
|---|---|
| `icecast_source_password` | `vault-render`, then recreate icecast, then liquidsoap (+ standby) |
| `icecast_admin_password`, `icecast_relay_password` | `vault-render`, recreate icecast |
| `harbor_password` | `vault-render`, recreate liquidsoap; update the studio encoders |
| `internal_token` | `vault-render`, recreate liquidsoap; the API picks it up within `VAULT_CACHE_TTL_S` (now-playing pushes may 401 in between; audio unaffected) |
| `admin_token`, `anthropic_api_key` and other keys read by orchestrator/API only | nothing: picked up within `VAULT_CACHE_TTL_S`; `docker compose $F restart api orchestrator` to apply at once |

Rotating the AppRole credentials themselves: `vault write -f auth/approle/role/ai-rj/secret-id` (new
secret_id into the `vault_auth` volume, as `ops/vault/seed.sh` does), then
`vault write auth/approle/role/ai-rj/secret-id-accessor/destroy secret_id_accessor=<old>` and restart
api, orchestrator. A Vault outage with `VAULT_REQUIRED=1` stops new secret reads but cached values keep
the running processes going until the cache TTL; Icecast/Liquidsoap are unaffected (they read files).

The dev overlay runs Vault in `-dev` mode (in-memory, known root token): every `down` loses the KV
data and `vault-seed` generates new random values. Production: a real Vault/HCP cluster with
Kubernetes auth (`VAULT_K8S_ROLE`) or AppRole with response-wrapped secret_ids, or Vault Agent /
External Secrets rendering into the k8s Secret (then follow the Kubernetes procedure below).

## Kubernetes
```bash
kubectl -n ai-rj create secret generic ai-rj-secrets --from-env-file=secrets.env \
  --dry-run=client -o yaml | kubectl apply -f -          # or update in your vault and let ESO sync
kubectl -n ai-rj rollout restart deploy/icecast
kubectl -n ai-rj rollout restart deploy/liquidsoap deploy/liquidsoap-standby
kubectl -n ai-rj rollout restart deploy/api deploy/orchestrator
```
Env vars from a Secret are read at pod start, so the restart is required.

## Test the procedure
Rotate the Icecast source password on staging once per quarter and record the result here
(date, gap observed, probe result). The ENG-099 acceptance requires a tested procedure.
