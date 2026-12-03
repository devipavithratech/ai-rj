#!/usr/bin/env bash
# Validate every infra config with the real tools, in containers (ENG-038). Run before each release / in CI:
#   bash ops/check_configs.sh            # from <POC>; needs Docker (and Python for two host-side checks)
#   CHECKS="liquidsoap icecast" bash ops/check_configs.sh    # run a subset
# Every check runs even if an earlier one fails; prints PASS / FAIL / SKIP per check and a summary,
# exits 1 if anything FAILed. Works from Linux/macOS shells and Git Bash on Windows.
#
# Checks: liquidsoap (station.liq on the pinned 2.2.4 image) | icecast (template renders, YP off and
# on, XML well-formed, icecast2 accepts it) | prometheus (promtool rules + config) | alertmanager (amtool)
# | nginx (nginx -t on the rendered template) | compose (base, all profiles, overlays) | k8s (ConfigMaps
# in sync, kustomize build, kubeconform schema validation) | waf (opt-in: CRS smoke with probes)
set -uo pipefail
cd "$(dirname "$0")/.."
export MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL="*"     # Git Bash: don't mangle /container/paths
HERE="$(pwd -W 2>/dev/null || pwd)"                   # C:/... on Git Bash, /... elsewhere
PY="$(command -v python3 || command -v python || true)"
LIQ_IMAGE="${LIQ_IMAGE:-savonet/liquidsoap:v2.2.4}"
PROM_IMAGE="${PROM_IMAGE:-prom/prometheus:v2.54.1}"
AM_IMAGE="${AM_IMAGE:-prom/alertmanager:v0.27.0}"
NGINX_IMAGE="${NGINX_IMAGE:-nginx:1.27-alpine}"
KUSTOMIZE_IMAGE="${KUSTOMIZE_IMAGE:-registry.k8s.io/kustomize/kustomize:v5.4.3}"
KUBECONFORM_IMAGE="${KUBECONFORM_IMAGE:-ghcr.io/yannh/kubeconform:v0.6.7}"
CHECKS="${CHECKS:-liquidsoap icecast prometheus alertmanager nginx compose k8s}"
WAF_IMAGE="${WAF_IMAGE:-owasp/modsecurity-crs:4.25.2-nginx-alpine-202610051210-lts}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"; docker rm -f airj-waf-check airj-waf-backend >/dev/null 2>&1; docker network rm airj-waf-check >/dev/null 2>&1' EXIT
hostpath() { cygpath -m "$1" 2>/dev/null || echo "$1"; }   # a path native tools (Windows python, docker -v) accept
PASS=0; FAIL=0; SKIP=0; FAILED=()

pass() { echo "PASS  $*"; PASS=$((PASS + 1)); }
fail() { echo "FAIL  $*"; FAIL=$((FAIL + 1)); FAILED+=("$*"); }
skip() { echo "SKIP  $*"; SKIP=$((SKIP + 1)); }
# run NAME CMD...: PASS/FAIL on exit code, show the tail of the output on failure
run() {
  local name="$1"; shift
  if "$@" >"$TMP/out" 2>&1; then pass "$name"; else fail "$name"; tail -n 25 "$TMP/out" | sed 's/^/      /'; fi
}
want() { case " $CHECKS " in *" $1 "*) return 0 ;; *) return 1 ;; esac; }

if ! docker info >/dev/null 2>&1; then
  echo "Docker is not available (docker info failed): container checks cannot run."
  DOCKER=0
else
  DOCKER=1
fi
need_docker() { [ "$DOCKER" = 1 ] || { skip "$1 (no Docker)"; return 1; }; }

# --- Liquidsoap ------------------------------------------------------------------------------- #
if want liquidsoap && need_docker "liquidsoap"; then
  # --check parses + type-checks the whole script without starting outputs.
  run "station.liq type-checks on $LIQ_IMAGE" \
    docker run --rm -e ICECAST_HOST=icecast -e SAFE_DIR=/tmp -v "$HERE/liquidsoap:/liq:ro" \
      "$LIQ_IMAGE" --check /liq/station.liq
fi

# --- Icecast ---------------------------------------------------------------------------------- #
if want icecast && need_docker "icecast"; then
  if docker build -q -t airj-icecast-check ./icecast >"$TMP/build" 2>&1; then
    for yp in 0 1; do
      if docker run --rm -e ICECAST_RENDER_ONLY=1 -e ICECAST_CONF_OUT=- -e ICECAST_YP="$yp" \
           -e "ICECAST_STREAM_NAME=AI-RJ Radio & Friends <test>" airj-icecast-check >"$TMP/icecast_$yp.xml" 2>&1; then
        if [ -n "$PY" ] && "$PY" - "$(hostpath "$TMP/icecast_$yp.xml")" "$yp" >"$TMP/out" 2>&1 <<'PYEOF'
import sys, xml.etree.ElementTree as ET
root = ET.parse(sys.argv[1]).getroot()
yp = sys.argv[2] == "1"
dirs = root.findall("directory")
mounts = {m.findtext("mount-name"): m for m in root.findall("mount")}
assert root.tag == "icecast", root.tag
assert (len(dirs) > 0) == yp, f"directory blocks: {len(dirs)} with YP={yp}"
for name in ("/live.mp3", "/live.aac"):
    m = mounts[name]
    assert m.findtext("public") == ("1" if yp else "0"), (name, m.findtext("public"))
    assert m.findtext("stream-name") == "AI-RJ Radio & Friends <test>", m.findtext("stream-name")
assert "$" not in open(sys.argv[1], encoding="utf-8").read(), "unrendered ${VAR} left in config"
PYEOF
        then pass "icecast.xml renders + well-formed (ICECAST_YP=$yp)"
        else fail "icecast.xml renders + well-formed (ICECAST_YP=$yp)"; sed 's/^/      /' "$TMP/out" | tail -n 15; fi
      else
        fail "icecast.xml render (ICECAST_YP=$yp)"; tail -n 15 "$TMP/icecast_$yp.xml" | sed 's/^/      /'
      fi
    done
    # icecast2 must accept the rendered config: start it, it must still be up after 3 s.
    run "icecast2 starts with the rendered config" \
      docker run --rm --entrypoint sh airj-icecast-check -c \
        'ICECAST_RENDER_ONLY=1 /entrypoint.sh && (icecast2 -c /etc/icecast/icecast.xml & pid=$!; sleep 3; kill -0 $pid)'
  else
    fail "icecast image builds"; tail -n 15 "$TMP/build" | sed 's/^/      /'
  fi
fi

# --- Prometheus / Alertmanager ---------------------------------------------------------------- #
if want prometheus && need_docker "prometheus"; then
  run "promtool check rules alerts.yml" \
    docker run --rm -v "$HERE/ops/prometheus:/p:ro" --entrypoint promtool "$PROM_IMAGE" check rules /p/alerts.yml
  run "promtool check config prometheus.yml" \
    docker run --rm -v "$HERE/ops/prometheus:/etc/prometheus:ro" --entrypoint promtool "$PROM_IMAGE" \
      check config /etc/prometheus/prometheus.yml
fi
if want alertmanager && need_docker "alertmanager"; then
  # alertmanager.yml is a template rendered by entrypoint.sh: check what Alertmanager really loads, with
  # the placeholders (nothing set) and with every paging setting supplied, and check that critical
  # alerts route to the pager and warnings to the team chat.
  AM_SH='ALERTMANAGER_RENDER_ONLY=1 ALERTMANAGER_TEMPLATE=/a/alertmanager.yml sh /a/entrypoint.sh > /tmp/am.yml && amtool check-config /tmp/am.yml'
  run "amtool check-config alertmanager.yml (rendered, defaults)" \
    docker run --rm -v "$HERE/ops/alertmanager:/a:ro" --entrypoint sh "$AM_IMAGE" -c "$AM_SH"
  run "amtool check-config alertmanager.yml (rendered, PagerDuty + webhooks set)" \
    docker run --rm -v "$HERE/ops/alertmanager:/a:ro" -e ALERT_PAGERDUTY_ROUTING_KEY=0123456789abcdef0123456789abcdef \
      -e ALERT_ONCALL_WEBHOOK_URL=http://sink:9095/oncall -e ALERT_TEAM_WEBHOOK_URL=http://sink:9095/team \
      --entrypoint sh "$AM_IMAGE" -c "$AM_SH"
  run "alertmanager routes: critical -> oncall-pager, warning -> team-chat" \
    docker run --rm -v "$HERE/ops/alertmanager:/a:ro" --entrypoint sh "$AM_IMAGE" -c \
      "$AM_SH >/dev/null && amtool config routes test --config.file=/tmp/am.yml --verify.receivers=oncall-pager severity=critical alertname=SilenceOnStream && amtool config routes test --config.file=/tmp/am.yml --verify.receivers=team-chat severity=warning alertname=LowBufferWarning"
fi

# --- nginx ------------------------------------------------------------------------------------ #
if want nginx && need_docker "nginx"; then
  run "nginx -t (web/nginx.conf template)" \
    docker run --rm -e NGINX_RESOLVER=127.0.0.11 -e API_UPSTREAM=127.0.0.1:8080 -e ICECAST_UPSTREAM=127.0.0.1:8000 \
      -e NGINX_TRUSTED_PROXY=127.0.0.1/32 -v "$HERE/web/nginx.conf:/etc/nginx/templates/default.conf.template:ro" \
      "$NGINX_IMAGE" sh -c '/docker-entrypoint.d/20-envsubst-on-templates.sh >/dev/null && nginx -t'
  run "nginx -t (ops/cdn/nginx.conf CDN stand-in template)" \
    docker run --rm -e NGINX_RESOLVER=127.0.0.11 -e CDN_ORIGIN=127.0.0.1:80 \
      -v "$HERE/ops/cdn/nginx.conf:/etc/nginx/templates/default.conf.template:ro" \
      "$NGINX_IMAGE" sh -c '/docker-entrypoint.d/20-envsubst-on-templates.sh >/dev/null && mkdir -p /var/cache/nginx-cdn && nginx -t'
fi

# --- docker compose --------------------------------------------------------------------------- #
if want compose && need_docker "compose"; then
  run "compose config (base)" docker compose config -q
  run "compose config (all profiles)" docker compose --profile ops --profile logs --profile storage --profile ha --profile cdn --profile worker --profile restore config -q
  if [ -d secrets ]; then
    run "compose config (+ secrets overlay)" docker compose -f docker-compose.yml -f ops/compose/docker-compose.secrets.yml config -q
  else
    skip "compose secrets overlay (create ./secrets/* first, see the overlay header)"
  fi
  for overlay in ops/compose/docker-compose.vault.yml ops/compose/docker-compose.waf.yml; do
    [ -f "$overlay" ] && run "compose config (+ $(basename "$overlay"))" \
      docker compose -f docker-compose.yml -f "$overlay" config -q
  done
fi

# --- Kubernetes ------------------------------------------------------------------------------- #
if want k8s; then
  if [ -n "$PY" ]; then
    run "k8s ConfigMaps byte-identical to sources" "$PY" ops/sync_k8s_configmaps.py --check
  else
    skip "k8s ConfigMaps sync (no python)"
  fi
  if need_docker "k8s kustomize/kubeconform"; then
    if docker run --rm -v "$HERE/k8s:/k8s:ro" "$KUSTOMIZE_IMAGE" build /k8s >"$TMP/k8s.yaml" 2>"$TMP/err"; then
      pass "kustomize build k8s/ ($(grep -c '^kind:' "$TMP/k8s.yaml") objects)"
      run "kubeconform (strict, k8s 1.30 schemas)" \
        docker run --rm -v "$(hostpath "$TMP"):/m:ro" "$KUBECONFORM_IMAGE" \
          -strict -summary -kubernetes-version 1.30.0 -ignore-missing-schemas /m/k8s.yaml
    else
      fail "kustomize build k8s/"; tail -n 15 "$TMP/err" | sed 's/^/      /'
    fi
  fi
fi

# --- WAF smoke (opt-in: CHECKS=waf) ------------------------------------------------------------ #
# Runs the CRS image with our exclusions in front of a stock nginx and probes it: normal requests
# pass, SQLi / XSS probes get 403, the health path is exempt.
if want waf && need_docker "waf"; then
  docker network create airj-waf-check >/dev/null 2>&1
  docker run -d --rm --name airj-waf-backend --network airj-waf-check "$NGINX_IMAGE" >/dev/null
  docker run -d --rm --name airj-waf-check --network airj-waf-check -p 127.0.0.1::8080 \
    -e BACKEND=http://airj-waf-backend:80 -e PORT=8080 -e MODSEC_RULE_ENGINE=On -e PARANOIA=1 \
    -v "$HERE/ops/waf/REQUEST-900-EXCLUSION-RULES-BEFORE-CRS.conf:/etc/modsecurity.d/owasp-crs/rules/REQUEST-900-EXCLUSION-RULES-BEFORE-CRS.conf:ro" \
    "$WAF_IMAGE" >/dev/null
  WAF_URL="http://$(docker port airj-waf-check 8080/tcp | head -n1 | sed 's/0.0.0.0/127.0.0.1/')"
  for _ in $(seq 1 60); do curl -fs -o /dev/null "$WAF_URL/" && break; sleep 1; done
  code() { curl -s -o /dev/null -w '%{http_code}' "$WAF_URL$1"; }
  c=$(code "/"); [ "$c" = 200 ] && pass "waf: normal GET / -> 200" || fail "waf: normal GET / -> $c (want 200)"
  c=$(code "/api/station?id=1%27%20OR%20%271%27%3D%271"); [ "$c" = 403 ] && pass "waf: SQLi probe -> 403" || fail "waf: SQLi probe -> $c (want 403)"
  c=$(code "/?q=%3Cscript%3Ealert(1)%3C%2Fscript%3E"); [ "$c" = 403 ] && pass "waf: XSS probe -> 403" || fail "waf: XSS probe -> $c (want 403)"
  c=$(code "/healthz?q=%3Cscript%3Ealert(1)%3C%2Fscript%3E"); [ "$c" != 403 ] && [ "$c" != 000 ] && pass "waf: /healthz exempt -> $c" || fail "waf: /healthz exempt -> $c"
  c=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Content-Type: application/json' \
      --data '{"name":"Priya","message":"Happy birthday Amma! Please play Neon Monsoon"}' "$WAF_URL/api/requests")
  [ "$c" != 403 ] && [ "$c" != 000 ] && pass "waf: normal dedication POST not blocked ($c)" || fail "waf: normal dedication POST -> $c"
fi

echo
echo "Summary: $PASS passed, $FAIL failed, $SKIP skipped"
for f in "${FAILED[@]+"${FAILED[@]}"}"; do echo "  failed: $f"; done
[ "$FAIL" = 0 ]
