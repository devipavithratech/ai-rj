#!/usr/bin/env bash
# Provision a single Ubuntu 22.04/24.04 VM for the Docker Compose station (ENG-141).
# Sizing (cloud TTS design): 4 vCPU / 8 GB RAM / 100+ GB SSD, no GPU. Self-hosted TTS/ASR
# (Piper/Whisper, ENG-104) wants an extra 24 GB-class GPU node instead of more CPU here.
#
#   sudo REPO_URL=https://github.com/you/ai-rj.git ./provision_vm.sh
#   sudo APP_DIR=/opt/ai-rj ./provision_vm.sh            # code already copied to APP_DIR
#
# Env: REPO_URL (optional git clone), REPO_REF (default main), APP_DIR (default /opt/ai-rj),
#      STATION_SUBDIR (path of the compose project inside the repo; auto-detected),
#      COMPOSE_PROFILES (default "ops"), LIVE_SOURCE_CIDR (allow harbor 8005 from this CIDR),
#      SWAP_GB (default 4), ADMIN_SSH_CIDR (default any; restrict SSH if you can).
# Idempotent: safe to re-run after changing any of the above.
set -euo pipefail

[ "$(id -u)" = 0 ] || { echo "run as root (sudo)"; exit 1; }
. /etc/os-release
[ "${ID:-}" = ubuntu ] || echo "WARNING: tested for Ubuntu only (found ${ID:-unknown})"

APP_DIR="${APP_DIR:-/opt/ai-rj}"
REPO_URL="${REPO_URL:-}"
REPO_REF="${REPO_REF:-main}"
COMPOSE_PROFILES="${COMPOSE_PROFILES:-ops}"
SWAP_GB="${SWAP_GB:-4}"
ADMIN_SSH_CIDR="${ADMIN_SSH_CIDR:-any}"
LIVE_SOURCE_CIDR="${LIVE_SOURCE_CIDR:-}"
log() { echo "[provision] $*"; }

log "base packages + unattended security upgrades"
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y ca-certificates curl gnupg git ufw unattended-upgrades fail2ban chrony jq
dpkg-reconfigure -f noninteractive unattended-upgrades || true
timedatectl set-ntp true || true

if ! command -v docker >/dev/null 2>&1; then
  log "Docker Engine + compose plugin (official apt repo)"
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -y
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
fi
# Bounded container logs (promtail/Loki optional on top).
mkdir -p /etc/docker
if [ ! -f /etc/docker/daemon.json ]; then
  cat > /etc/docker/daemon.json <<'JSON'
{ "log-driver": "json-file", "log-opts": { "max-size": "20m", "max-file": "5" }, "live-restore": true }
JSON
  systemctl restart docker
fi
systemctl enable --now docker

if [ "$SWAP_GB" -gt 0 ] && ! swapon --show | grep -q /swapfile; then
  log "swap ${SWAP_GB} GB (ffmpeg/TTS spikes must not OOM-kill playout)"
  fallocate -l "${SWAP_GB}G" /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  sysctl -w vm.swappiness=10 >/dev/null && echo 'vm.swappiness=10' > /etc/sysctl.d/90-airj.conf
fi

log "firewall: ssh, http(s), icecast 8000; harbor 8005 only from LIVE_SOURCE_CIDR"
ufw default deny incoming
ufw default allow outgoing
if [ "$ADMIN_SSH_CIDR" = any ]; then ufw allow 22/tcp; else ufw allow from "$ADMIN_SSH_CIDR" to any port 22 proto tcp; fi
ufw allow 80/tcp
ufw allow 443/tcp
ufw allow 8000/tcp
[ -n "$LIVE_SOURCE_CIDR" ] && ufw allow from "$LIVE_SOURCE_CIDR" to any port 8005 proto tcp
ufw --force enable
# NOTE: Docker-published ports bypass ufw's INPUT chain. Compose therefore binds the API,
# Grafana, Prometheus, MinIO and harbor to 127.0.0.1 by default; keep it that way.

log "service user + code in $APP_DIR"
id airj >/dev/null 2>&1 || useradd --system --create-home --home-dir /home/airj --shell /usr/sbin/nologin airj
usermod -aG docker airj
if [ -n "$REPO_URL" ]; then
  if [ -d "$APP_DIR/.git" ]; then
    git -C "$APP_DIR" fetch --all --tags && git -C "$APP_DIR" checkout "$REPO_REF" && git -C "$APP_DIR" pull --ff-only || true
  else
    git clone --branch "$REPO_REF" "$REPO_URL" "$APP_DIR"
  fi
fi
[ -d "$APP_DIR" ] || { echo "APP_DIR $APP_DIR missing: set REPO_URL or copy the code first"; exit 1; }
if [ -n "${STATION_SUBDIR:-}" ]; then
  STATION_DIR="$APP_DIR/$STATION_SUBDIR"
else
  STATION_DIR="$(dirname "$(find "$APP_DIR" -name docker-compose.yml -path '*ai_rj_station*' | head -1)")"
  [ -f "$STATION_DIR/docker-compose.yml" ] || STATION_DIR="$APP_DIR"
fi
log "compose project: $STATION_DIR"
mkdir -p "$STATION_DIR/backups" "$STATION_DIR/secrets"
chmod 700 "$STATION_DIR/secrets"
if [ ! -f "$STATION_DIR/.env" ]; then
  cp "$STATION_DIR/.env.example" "$STATION_DIR/.env"
  # Real random passwords instead of the example placeholders.
  for k in ICECAST_SOURCE_PASSWORD ICECAST_ADMIN_PASSWORD ICECAST_RELAY_PASSWORD HARBOR_PASSWORD \
           INTERNAL_TOKEN ADMIN_TOKEN POSTGRES_PASSWORD GRAFANA_ADMIN_PASSWORD; do
    v="$(openssl rand -hex 20)"
    if grep -q "^$k=" "$STATION_DIR/.env"; then sed -i "s|^$k=.*|$k=$v|" "$STATION_DIR/.env"; else echo "$k=$v" >> "$STATION_DIR/.env"; fi
  done
  chmod 600 "$STATION_DIR/.env"
  log "generated $STATION_DIR/.env with random secrets (edit API keys / TZ there)"
fi
chown -R airj:airj "$APP_DIR"

log "systemd unit ai-rj.service"
cat > /etc/systemd/system/ai-rj.service <<UNIT
[Unit]
Description=AI-RJ station (docker compose)
Requires=docker.service
After=docker.service network-online.target
Wants=network-online.target

[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory=$STATION_DIR
Environment=COMPOSE_PROFILES=$COMPOSE_PROFILES
ExecStart=/usr/bin/docker compose up -d --build --remove-orphans
ExecStop=/usr/bin/docker compose down
ExecReload=/usr/bin/docker compose up -d --build --remove-orphans
TimeoutStartSec=900

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable ai-rj.service
systemctl restart ai-rj.service

# With the ops profile the compose `backup` service runs nightly; without it, use cron.
if ! echo ",$COMPOSE_PROFILES," | grep -q ",ops,"; then
  log "nightly backup via cron (ops profile not enabled)"
  cat > /etc/cron.d/ai-rj-backup <<CRON
15 2 * * * root cd $STATION_DIR && /usr/bin/docker compose run --rm --no-deps -e BACKUP_DIR=/backups --entrypoint sh backup /scripts/backup.sh >> /var/log/ai-rj-backup.log 2>&1
CRON
fi

log "done. Stream: http://<vm-ip>:8000/live.mp3  Player: http://<vm-ip>/  Grafana (ssh tunnel): localhost:3000"
log "Next: TLS in front of port 80 (Caddy/nginx+certbot or a cloud LB), and run the probe from ANOTHER host (docs/runbooks/on-call.md)."
