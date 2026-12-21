# Sourced by the local launcher. Keep the proxy admin secret out of BE and Chat.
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
