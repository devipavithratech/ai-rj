#!/bin/sh
# Render the Alertmanager config template (ENG-064) from the environment, then start Alertmanager.
# Each ALERT_X is read from $ALERT_X_FILE (a mounted secret) when that file exists, else from $ALERT_X,
# else a harmless placeholder. Runs on the busybox shell of the prom/alertmanager image.
#   ALERTMANAGER_TEMPLATE      template path (default /etc/alertmanager/alertmanager.yml)
#   ALERTMANAGER_RENDER_ONLY=1 print the rendered config to stdout and exit (ops/check_configs.sh)
set -eu

val() {   # val NAME DEFAULT
  f="$(eval "printf '%s' \"\${$1_FILE:-}\"")"
  if [ -n "$f" ] && [ -r "$f" ]; then
    tr -d '\r\n' < "$f"
  else
    v="$(eval "printf '%s' \"\${$1:-}\"")"
    printf '%s' "${v:-$2}"
  fi
}

ALERT_PAGERDUTY_ROUTING_KEY="$(val ALERT_PAGERDUTY_ROUTING_KEY unset-pagerduty-routing-key)"
# Without a routing key nothing is sent to PagerDuty itself (alert text must not leave with a bogus key).
pd_default=https://events.pagerduty.com/v2/enqueue
[ "$ALERT_PAGERDUTY_ROUTING_KEY" = unset-pagerduty-routing-key ] && pd_default=https://example.invalid/ai-rj/pagerduty
ALERT_PAGERDUTY_URL="$(val ALERT_PAGERDUTY_URL "$pd_default")"
ALERT_ONCALL_WEBHOOK_URL="$(val ALERT_ONCALL_WEBHOOK_URL https://example.invalid/ai-rj/oncall-webhook)"
ALERT_TEAM_WEBHOOK_URL="$(val ALERT_TEAM_WEBHOOK_URL https://example.invalid/ai-rj/team-webhook)"
export ALERT_PAGERDUTY_ROUTING_KEY ALERT_PAGERDUTY_URL ALERT_ONCALL_WEBHOOK_URL ALERT_TEAM_WEBHOOK_URL

tmpl="${ALERTMANAGER_TEMPLATE:-/etc/alertmanager/alertmanager.yml}"
render() {
  # Replace ${ALERT_*} only; Go template braces ({{ ... }}) are left alone.
  awk '{
    out = ""
    while (match($0, /\$\{ALERT_[A-Z_]+\}/)) {
      name = substr($0, RSTART + 2, RLENGTH - 3)
      out = out substr($0, 1, RSTART - 1) ENVIRON[name]
      $0 = substr($0, RSTART + RLENGTH)
    }
    print out $0
  }' "$tmpl"
}

if [ "${ALERTMANAGER_RENDER_ONLY:-0}" = 1 ]; then
  render
  exit 0
fi
if [ "$ALERT_PAGERDUTY_ROUTING_KEY" = unset-pagerduty-routing-key ]; then
  echo "entrypoint: ALERT_PAGERDUTY_ROUTING_KEY not set: critical alerts will NOT reach PagerDuty" >&2
fi
render > /tmp/alertmanager.yml
exec /bin/alertmanager --config.file=/tmp/alertmanager.yml --storage.path=/alertmanager "$@"
