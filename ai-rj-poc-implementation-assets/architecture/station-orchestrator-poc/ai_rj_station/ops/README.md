# ops/ — operations: monitoring, logging, config checks, deployment helpers

| Path | What |
|---|---|
| `prometheus/` | `prometheus.yml` scrape config + `alerts.yml` (dead air, low buffer, stream down, error rates) |
| `alertmanager/` | Alert routing (`alertmanager.yml`) |
| `blackbox/` | Blackbox exporter modules for probing the public stream / API |
| `grafana/` | Provisioned datasources and dashboards |
| `loki/` | Loki + promtail config for container logs |
| `probe/` | `probe_push.py`: external stream probe pushing results to Prometheus |
| `web/` | Dockerfile for the nginx `web` service (serves `web/`, proxies the API, rate limits) |
| `compose/` | Optional docker compose overlays: `docker-compose.secrets.yml` (Docker secrets), `docker-compose.vault.yml` (dev HashiCorp Vault, ENG-099), `docker-compose.waf.yml` (ModSecurity + OWASP CRS front, ENG-100) |
| `waf/` | ModSecurity / OWASP CRS overrides for the optional WAF front (ENG-100) |
| `vault/` | Seed script + policy for the optional Vault secret source (ENG-099) |
| `check_configs.sh` | Validates every config with the real tools in containers (Liquidsoap 2.2.4, Icecast render, promtool, amtool, compose, k8s manifests) — ENG-038 |
| `sync_k8s_configmaps.py` | Regenerates the k8s ConfigMaps from the files in this repo |
| `cloud-init.yaml` | Single-VM bootstrap (Docker, firewall, compose up) |

Run the config check from `<POC>`:

```bash
bash ops/check_configs.sh            # needs Docker; prints PASS/FAIL/SKIP per check, exit 1 on any FAIL
```
