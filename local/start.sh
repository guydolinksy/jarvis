#!/bin/bash
set -eu
cd "$(dirname "$0")/.."
export PATH="$PATH:/usr/local/bin:/opt/homebrew/bin"
umask 077
if ! [[ "${JARVIS_RECORD_RETENTION_DAYS:-90}" =~ ^0*[1-9][0-9]*$ ]]; then
  echo "Set JARVIS_RECORD_RETENTION_DAYS to a positive integer" >&2
  exit 1
fi
MOCK_LDAP="${LOCAL_LDAP:-${MOCK_LDAP:-}}"
if [[ -z "${MOCK_LDAP:-}" && -z "${OIDC_ISSUER:-}" && "${JARVIS_BROWSER_HOST:-localhost}" == localhost ]]; then
  MOCK_LDAP=true
fi
if [[ -n "${OIDC_ISSUER:-}${OIDC_CLIENT_ID:-}${OIDC_CLIENT_SECRET:-}" ]]; then
  : "${OIDC_ISSUER:?Set OIDC_ISSUER for the provider}"
  : "${OIDC_CLIENT_ID:?Set OIDC_CLIENT_ID for the provider}"
  : "${OIDC_CLIENT_SECRET:?Set OIDC_CLIENT_SECRET for the provider}"
  bundled_oidc=false
else
  if [[ "${MOCK_LDAP:-false}" != true ]]; then
    echo "Set OIDC_ISSUER, OIDC_CLIENT_ID and OIDC_CLIENT_SECRET when local LDAP is disabled" >&2
    exit 1
  fi
  bundled_oidc=true
  export OIDC_ADMIN_GROUP="${OIDC_ADMIN_GROUP-/jarvis/admins}"
fi
: "${OIDC_ADMIN_GROUP:?Set the exact OIDC administrator group}"
if [[ "$OIDC_ADMIN_GROUP" =~ ^[[:space:]]|[[:space:]]$ || "$OIDC_ADMIN_GROUP" == *$'\n'* || "$OIDC_ADMIN_GROUP" == *$'\r'* ]]; then
  echo "OIDC_ADMIN_GROUP must be a single group without surrounding whitespace" >&2
  exit 1
fi
# Older local key files contain OIDC_CLIENT_SECRET for the retired provider.
export JARVIS_ISSUER="${OIDC_ISSUER:-http://localhost:8080/mock/dex}"
export JARVIS_CLIENT="${OIDC_CLIENT_ID:-jarvis-local}"
export JARVIS_SECRET="${OIDC_CLIENT_SECRET:-}"
export CHAT_ISSUER="${OIDC_ISSUER:-https://localhost:8443/mock/dex}"
CHAT_DB=$(python3 local/oidc.py)
export CHAT_DB
mkdir -p local/.state
(umask 022; mkdir -p dist)
# One browser hostname for all public URLs and the nginx server name.
export JARVIS_BROWSER_HOST="${JARVIS_BROWSER_HOST:-localhost}"
label='[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?'
if [[ ${#JARVIS_BROWSER_HOST} -gt 253 ]] || ! [[ "$JARVIS_BROWSER_HOST" =~ ^$label(\.$label)*$ ]]; then
  echo "Set JARVIS_BROWSER_HOST to a lowercase hostname without a scheme, port or path" >&2
  exit 1
fi
printf 'JARVIS_BROWSER_HOST=%s\n' "$JARVIS_BROWSER_HOST" > local/.state/browser.env
# Recreate nginx when its startup template changes.
CHAT_SITE_TITLE=$(python3 - "${SITE_BRANDING_DIR:-fe/public/branding}" <<'PYTHON'
import json, sys
from pathlib import Path
site = json.loads((Path(sys.argv[1]) / 'site.json').read_text())
for key in ('name', 'title'):
    value = site.get(key)
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise SystemExit(f'Expected a nonblank single-line branding {key}')
manifest = dict(name=site['name'], short_name=site['name'], start_url='/chat/',
                scope='/chat/', display='standalone',
                icons=[dict(src='/branding/favicon.svg', sizes='any', type='image/svg+xml')])
Path('local/.state/chat.webmanifest').write_text(json.dumps(manifest))
print('Chat | ' + site['title'].strip())
PYTHON
)
export CHAT_SITE_TITLE
chmod 644 local/.state/chat.webmanifest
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
for k in LOCAL_RUSTFS_ROOT_SECRET LOCAL_RUSTFS_BE_SECRET MM_DEX_SECRET LOCAL_OIDC_SECRET CHAT_DEX_SECRET MOCK_READER_PASSWORD MOCK_USER_PASSWORD MOCK_DB_PASSWORD MOCK_LDAP_PASSWORD; do
  if ! grep -q "^$k=" local/.state/keys; then
    echo "$k=$(openssl rand -hex 32)" >> local/.state/keys
  fi
done
source local/.state/keys
if [[ "$bundled_oidc" == true ]]; then
  export JARVIS_SECRET="$LOCAL_OIDC_SECRET"
elif [[ -n "$(docker ps -q --filter label=com.docker.compose.project=jarvis --filter label=com.docker.compose.service=dex)" ]]; then
  MOCK_PROXY_SECRET=unused MOCK_PROXY_SALT=unused MOCK_PROXY_DB_PASSWORD=unused \
    docker compose --env-file local/.state/browser.env --env-file local/.state/keys \
      -f compose.yaml -f mock/gs.compose.yaml -f mock/oidc.compose.yaml stop chat-oidc-loopback mm-profile chat-dex dex
fi
export LIBRECHAT_MODEL="${LIBRECHAT_MODEL:-gpt-4o-mini}"
if ! [[ "$LIBRECHAT_MODEL" =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.:/@-]{0,255}$ ]] ||
   [[ "$LIBRECHAT_MODEL" == *://* || "$LIBRECHAT_MODEL" == *..* ]]; then
  echo "Invalid Chat model alias" >&2
  exit 1
fi
if [[ "${MOCK_LDAP:-false}" == true ]]; then
  source mock/litellm-env.sh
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
files=(-f compose.yaml)
builds=(be fe jibre mcp)
# One selection drives both Compose profiles and the API catalog.
if [[ -z "${CONNECTORS_ENABLED:-}" ]]; then
  CONNECTORS_ENABLED='["slack","jabber","mattermost","teams","telegram"]'
fi
export CONNECTORS_ENABLED
COMPOSE_PROFILES=$(python3 - <<'PYTHON'
import json, os
try:
    names = json.loads(os.environ['CONNECTORS_ENABLED'])
except ValueError:
    names = None
if (not isinstance(names, list) or
        any(name not in ('slack', 'jabber', 'mattermost', 'teams', 'telegram', 'email') for name in names) or
        len(set(names)) != len(names)):
    raise SystemExit('CONNECTORS_ENABLED must be a JSON array of unique slack, jabber, mattermost, teams, telegram or email IDs')
print(','.join(names))
PYTHON
)
export COMPOSE_PROFILES
disabled=()
for platform in slack jabber mattermost teams telegram email; do
  if [[ ",$COMPOSE_PROFILES," == *",$platform,"* ]]; then
    builds+=("$platform")
    prefix=$(printf '%s' "$platform" | tr '[:lower:]' '[:upper:]')
    key_name="${prefix}_CREDENTIAL_KEY"
    if ! grep -q "^$key_name=" local/.state/keys; then
      secret=$(openssl rand -hex 32)
      printf '%s=%s\n' "$key_name" "$secret" >> local/.state/keys
      printf -v "$key_name" '%s' "$secret"
      unset secret
    fi
    export "$key_name"
    if [[ "$platform" == email ]]; then
      files+=(-f compose.email.yaml)
    elif [[ "$platform" == teams || "$platform" == telegram ]]; then
      files+=(-f "compose.$platform.yaml")
      ca_var="${prefix}_CA_FILE"
      ca_file="${!ca_var:-}"
      if [[ -n "$ca_file" ]]; then
        if [[ "$ca_file" != /* || ! -f "$ca_file" || ! -r "$ca_file" ]]; then
          echo "$ca_var must be an absolute path to a readable PEM file" >&2
          exit 1
        fi
        export "$ca_var"
        files+=(-f "compose.$platform-ca.yaml")
      fi
    fi
  else
    disabled+=("$platform")
    if [[ "$platform" == mattermost && "${MOCK_LDAP:-false}" == true ]]; then
      disabled+=(mattermost-loopback)
    fi
    for target in "$@"; do
      if [[ "$target" == "$platform" || "$target" == "$platform-loopback" ]]; then
        echo "Enable $platform in CONNECTORS_ENABLED before targeting $target" >&2
        exit 1
      fi
    done
  fi
done
CONNECTOR_CREDENTIAL_KEYS=$(python3 - <<'PYTHON'
import json, os
names = json.loads(os.environ['CONNECTORS_ENABLED'])
print(json.dumps({name: os.environ[name.upper() + '_CREDENTIAL_KEY'] for name in names}))
PYTHON
)
export CONNECTOR_CREDENTIAL_KEYS
if [[ "${MOCK_LDAP:-false}" == true ]]; then
  if [[ "$JARVIS_BROWSER_HOST" != localhost ]]; then
    echo "Local LDAP requires localhost" >&2
    exit 1
  fi
  export JARVIS_GATEWAY_REVISION="$JARVIS_GATEWAY_REVISION-$(shasum -a 256 mock/routes.conf | cut -d ' ' -f 1)"
  mkdir -p local/data
  (umask 022; mkdir -p local/data/{mongo,mongo-config,ldap,trust,redis,elastic,postgres,librechat/{uploads,images},mattermost/{config,data,logs,plugins,client-plugins}})
  files+=(-f mock/gs.compose.yaml)
  builds+=(mock-ldap ldap-ui gs)
  if [[ "$bundled_oidc" == true ]]; then
    source local/dex-tls.sh
    files+=(-f mock/oidc.compose.yaml)
    export JARVIS_GATEWAY_REVISION="$JARVIS_GATEWAY_REVISION-$(cat mock/issuer.conf mock/mattermost-auth.conf | shasum -a 256 | cut -d ' ' -f 1)"
  fi
elif [[ -n "$(docker ps -aq --filter label=com.docker.compose.project=jarvis --filter label=com.docker.compose.service=gs)" ]]; then
  # An older installation may predate the proxy secrets. Stop never creates services.
  MOCK_PROXY_SECRET=unused MOCK_PROXY_SALT=unused MOCK_PROXY_DB_PASSWORD=unused \
    docker compose --env-file local/.state/browser.env --env-file local/.state/keys -f compose.yaml -f mock/gs.compose.yaml --profile mattermost stop be-mattermost-loopback mattermost-loopback mock-litellm mock-litellm-db gs mock-ldap ldap-ui mock-mattermost mock-postgres
fi
if [[ -n "${SITE_BRANDING_DIR:-}" ]]; then
  export SITE_BRANDING_DIR
  files+=(-f compose.branding.yaml)
fi
compose_local() {
  docker compose --env-file local/.state/browser.env --env-file local/.state/keys "${files[@]}" "$@"
}
compose_local build "${builds[@]}"
compose_local up -d mongo
compose_local run --rm --no-deps -T mongo-init
# Compose leaves previously enabled profile containers running on a normal up.
if [[ "$#" == 0 && "${#disabled[@]}" -gt 0 ]]; then
  compose_local --profile '*' stop "${disabled[@]}"
fi
compose_local up -d "$@"
if [[ "${MOCK_LDAP:-false}" == true && "$#" == 0 ]]; then
  if [[ "$bundled_oidc" == true ]]; then
    compose_local exec -T mock-ldap sh -eu < mock/ensure-service-user.sh
    python3 mock/setup-mattermost.py "$(compose_local ps -q mock-mattermost)" \
      "$(compose_local ps -q mock-postgres)"
    printf 'Sign in    http://localhost:8080/local/mattermost/oauth/gitlab/login (Dex)\n'
  fi
  printf 'LiteLLM    http://localhost:8080/mock/litellm/ui/\n'
  printf 'LDAP       http://localhost:8080/local/ldap/\nMattermost http://localhost:8080/local/mattermost/\n'
fi
printf 'Workspace  http://%s:8080/\nChat       http://%s:8080/chat/\n' "$JARVIS_BROWSER_HOST" "$JARVIS_BROWSER_HOST"
