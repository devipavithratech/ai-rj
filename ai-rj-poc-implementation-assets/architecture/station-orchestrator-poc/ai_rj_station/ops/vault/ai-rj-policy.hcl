# Read-only access to the station's secrets (ENG-099). Attached to the `ai-rj` AppRole (compose)
# or the `ai-rj` Kubernetes auth role. Rotation is done by an operator token, not by the station.
path "secret/data/ai-rj" {
  capabilities = ["read"]
}
path "secret/metadata/ai-rj" {
  capabilities = ["read"]
}
