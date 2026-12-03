#!/bin/sh
# Seed a DEV Vault (ops/compose/docker-compose.vault.yml) for the station (ENG-099):
#   * KV v2 secret secret/ai-rj with every station secret (random values unless given in the env)
#   * read-only policy ai-rj (ops/vault/ai-rj-policy.hcl) and AppRole ai-rj bound to it
#   * role_id / secret_id written to $AUTH_OUT (shared volume) for the orchestrator / API / renderer
# Needs VAULT_ADDR and an operator VAULT_TOKEN. Idempotent: existing keys are kept (rotate with
# `vault kv patch secret/ai-rj icecast_source_password=...`, see docs/runbooks/secret-rotation.md).
set -eu
: "${AUTH_OUT:=/vault-auth}"
POLICY="${POLICY_FILE:-/ops/vault/ai-rj-policy.hcl}"
KEYS="icecast_source_password icecast_admin_password icecast_relay_password harbor_password internal_token admin_token"

until vault status >/dev/null 2>&1; do echo "waiting for vault at $VAULT_ADDR"; sleep 1; done

rand() { head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n'; }

existing="$(vault kv get -format=json secret/ai-rj 2>/dev/null || true)"
args=""
for k in $KEYS; do
  if printf '%s' "$existing" | grep -q "\"$k\""; then continue; fi
  upper=$(printf '%s' "$k" | tr 'a-z' 'A-Z')
  eval "v=\${SEED_$upper:-}"
  [ -n "$v" ] || v=$(rand)
  args="$args $k=$v"
done
if [ -n "$args" ]; then
  if [ -n "$existing" ]; then vault kv patch secret/ai-rj $args >/dev/null; else vault kv put secret/ai-rj $args >/dev/null; fi
  echo "seeded:$(for a in $args; do printf ' %s' "${a%%=*}"; done)"
fi
# Optional: put the Anthropic key in Vault too (only if given; never generated).
if [ -n "${SEED_ANTHROPIC_API_KEY:-}" ]; then vault kv patch secret/ai-rj ANTHROPIC_API_KEY=your_anthropic_api_key_here"$SEED_ANTHROPIC_API_KEY" >/dev/null; fi

vault policy write ai-rj "$POLICY" >/dev/null
vault auth list -format=json | grep -q '"approle/"' || vault auth enable approle >/dev/null
vault write auth/approle/role/ai-rj token_policies=ai-rj token_ttl=1h token_max_ttl=24h secret_id_ttl=0 >/dev/null
mkdir -p "$AUTH_OUT"
vault read -field=role_id auth/approle/role/ai-rj/role-id > "$AUTH_OUT/role_id"
vault write -f -field=secret_id auth/approle/role/ai-rj/secret-id > "$AUTH_OUT/secret_id"
chmod 0644 "$AUTH_OUT/role_id" "$AUTH_OUT/secret_id"   # dev only: containers run as different users
echo "approle ai-rj ready; credentials in $AUTH_OUT"
