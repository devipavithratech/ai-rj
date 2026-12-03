# api/ — station HTTP API (FastAPI)

Public station info and now-playing, listener request intake, the Liquidsoap now-playing hook,
Prometheus metrics and the admin API used by `web/admin.html`. The orchestrator stays the only process
that talks to Liquidsoap; the API steers it through files in `DATA_DIR` (`SAFE_MODE`, `commands/*.json`)
and rows in the shared database (segments, requests).

| File | What |
|---|---|
| `app.py` | App factory and public routes: `/api/health`, `/api/station`, `/api/now-playing` (+ `/stream` SSE/WebSocket), `/api/requests` (text / voice / Telegram), `/internal/now-playing`, `/metrics` |
| `auth.py` | Admin accounts and role-based access: `/api/auth/login|logout|me|change-password` (httpOnly session cookie), `/api/admin/users*`, roles → permissions, and `ROUTE_PERMISSIONS` (one permission per admin route; unmapped = Super Admin only). Break-glass: Bearer `ADMIN_TOKEN` while `ADMIN_TOKEN_ENABLED=1` |
| `manage_users.py` | Account CLI (`./airj admin ...`): create, list, roles, set-password, set-role, deactivate/activate, unlock, revoke-sessions |
| `admin_routes.py` | `/api/admin/*` (signed-in admin with the route's permission): live controls, script review, request moderation, escalations, content editor, library/clocks, analytics, audit, privacy purge |
| `api_intake.py` | Listener request pipeline: sanitize → escalation check → moderation → `pending` (never auto-approved) |
| `api_metrics.py` | Hand-written Prometheus exposition (station loop numbers from `status.json`, DB counts) |
| `api_state.py` | Settings, lazily-opened store, station files, now-playing hub (memory / Redis), per-IP rate limiter |
| `Dockerfile`, `requirements.txt` | Container image for the `api` service in `docker-compose.yml` / `k8s/12-api.yaml` |

Run locally:

```bash
cd api && PYTHONPATH=../orchestrator uvicorn app:app --port 8080
```

Tests: `python -m pytest -q tests/test_api.py` from `<POC>`.
