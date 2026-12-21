# Sourced by the local launcher. Only BE gets the provisioning credential alongside the proxy.
for setting in MOCK_PROXY_SECRET MOCK_PROXY_DB_PASSWORD MOCK_PROXY_SALT; do
  if ! grep -q "^${setting}=" local/.state/keys; then
    printf '%s=%s\n' "$setting" "$(openssl rand -hex 32)" >> local/.state/keys
  fi
done
mkdir -p local/data/litellm
if [[ -s local/.state/openai-api-key ]]; then
  chmod 600 local/.state/openai-api-key
  export OPENAI_API_KEY="$(cat local/.state/openai-api-key)"
fi
if [[ -z "${OPENAI_API_KEY:-}" ]]; then
  echo "LiteLLM upstream disabled. Supply OPENAI_API_KEY or local/.state/openai-api-key." >&2
fi
export LITELLM_BASE_URL="${LITELLM_BASE_URL:-${LITELLM_URL:-http://mock-litellm:4000/v1}}"

# Only pair the bundled secret with the bundled endpoint. On a first launch
# the proxy secrets were generated after start.sh read the key file.
if [[ "${LITELLM_BASE_URL%/}" == http://mock-litellm:4000/v1 &&
      -z "${LITELLM_URL:-}" && -z "${LITELLM_MASTER_KEY:-}" ]]; then
  export LITELLM_URL=http://mock-litellm:4000
  LITELLM_MASTER_KEY="sk-$(sed -n 's/^MOCK_PROXY_SECRET=//p' local/.state/keys)"
  export LITELLM_MASTER_KEY
fi
