#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
export PATH="$PATH:/usr/local/bin:/opt/homebrew/bin"
umask 077
if [[ -n "${OIDC_ISSUER:-}${OIDC_CLIENT_ID:-}${OIDC_CLIENT_SECRET:-}" ]]; then
  : "${OIDC_ISSUER:?Set OIDC_ISSUER for the provider}"
  : "${OIDC_CLIENT_ID:?Set OIDC_CLIENT_ID for the provider}"
  : "${OIDC_CLIENT_SECRET:?Set OIDC_CLIENT_SECRET for the provider}"
fi
if [[ "${OIDC_ISSUER:-https://oidcmock.dev}" == https://oidcmock.dev ]]; then
  export OIDC_ADMIN_GROUP="${OIDC_ADMIN_GROUP-/jarvis/admins}"
fi
: "${OIDC_ADMIN_GROUP:?Set the exact OIDC administrator group}"
if [[ "$OIDC_ADMIN_GROUP" =~ ^[[:space:]]|[[:space:]]$ || "$OIDC_ADMIN_GROUP" == *$'\n'* || "$OIDC_ADMIN_GROUP" == *$'\r'* ]]; then
  echo "OIDC_ADMIN_GROUP must be a single group without surrounding whitespace" >&2
  exit 1
fi
# Older local key files contain OIDC_CLIENT_SECRET for the retired provider.
export JARVIS_ISSUER="${OIDC_ISSUER:-https://oidcmock.dev}"
export JARVIS_CLIENT="${OIDC_CLIENT_ID:-jarvis-local}"
export JARVIS_SECRET="${OIDC_CLIENT_SECRET:-test-client-secret}"
CHAT_DB=$(python3 local/oidc.py)
export CHAT_DB
mkdir -p local/.state
# One browser hostname for all public URLs and the nginx server name.
export JARVIS_BROWSER_HOST="${JARVIS_BROWSER_HOST:-localhost}"
label='[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?'
if [[ ${#JARVIS_BROWSER_HOST} -gt 253 ]] || ! [[ "$JARVIS_BROWSER_HOST" =~ ^$label(\.$label)*$ ]]; then
  echo "Set JARVIS_BROWSER_HOST to a lowercase hostname without a scheme, port or path" >&2
  exit 1
fi
printf 'JARVIS_BROWSER_HOST=%s\n' "$JARVIS_BROWSER_HOST" > local/.state/browser.env
# Recreate nginx when its startup template changes.
export JARVIS_GATEWAY_REVISION="$(shasum -a 256 local/default.conf | cut -d ' ' -f 1)"
if [ ! -f local/.state/keys ]; then
  {
    echo "ENCRYPTION_KEY=$(openssl rand -base64 32 | tr '/+' '_-')"
    for k in JWT_SECRET JWT_REFRESH_SECRET CREDS_KEY SESSION_SECRET; do
      echo "$k=$(openssl rand -hex 32)"
    done
    echo "CREDS_IV=$(openssl rand -hex 16)"
  } > local/.state/keys
fi
for k in JIBRE_TOKEN JARVIS_MCP_TOKEN SLACK_WORKER_TOKEN JABBER_MCP_TOKEN JABBER_CONFIG_TOKEN MATTERMOST_WORKER_TOKEN; do
  if ! grep -q "^$k=" local/.state/keys; then
    echo "$k=$(openssl rand -hex 32)" >> local/.state/keys
  fi
done
source local/.state/keys
export LIBRECHAT_MODEL="${LIBRECHAT_MODEL:-gpt-4o-mini}"
if ! [[ "$LIBRECHAT_MODEL" =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.:/@-]{0,255}$ ]] ||
   [[ "$LIBRECHAT_MODEL" == *://* || "$LIBRECHAT_MODEL" == *..* ]]; then
  echo "Invalid LibreChat model alias" >&2
  exit 1
fi
# Keep credentials out of the rendered, container-readable YAML.
export LITELLM_BASE_URL="${LITELLM_BASE_URL:-${LITELLM_URL:-https://litellm.invalid/v1}}"
export LITELLM_BASE_URL="${LITELLM_BASE_URL%/}"
if ! [[ "$LITELLM_BASE_URL" =~ ^https?://[A-Za-z0-9.-]+(:[0-9]+)?(/[A-Za-z0-9._~/-]*)?$ ]]; then
  echo "Expected a trusted HTTP or HTTPS LiteLLM base without credentials, query or fragment" >&2
  exit 1
fi
sed -e "s|__JARVIS_MODEL__|$LIBRECHAT_MODEL|g" -e "s|__JARVIS_LITELLM_BASE__|$LITELLM_BASE_URL|g" local/librechat.yaml > local/.state/librechat.yaml
chmod 644 local/.state/librechat.yaml
compose_local() {
  docker compose --env-file local/.state/browser.env --env-file local/.state/keys "$@"
}
compose_local build be fe jibre slack jabber mattermost
compose_local up -d mongo
compose_local run --rm --no-deps -T mongo-init
if [ -n "${DIRECTORY_URL:-}" ]; then export SCIM_MANAGED=true; fi
compose_local up -d "$@"
printf 'Jarvis     http://%s:8080/\nLibreChat  http://%s:8080/chat/\n' "$JARVIS_BROWSER_HOST" "$JARVIS_BROWSER_HOST"
