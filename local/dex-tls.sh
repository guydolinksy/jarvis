# Sourced only for local LibreChat. Reuse the LDAP configuration, with a
# separate client and issuer so HTTP clients never receive HTTPS redirects.
tls=local/.state/dex
mkdir -p "$tls"
if [[ ! -s "$tls/tls.key" ]] || ! openssl x509 -in "$tls/tls.crt" -noout -checkend 86400 >/dev/null 2>&1; then
  openssl req -new -x509 -newkey rsa:2048 -nodes -sha256 -days 365 \
    -keyout "$tls/tls.key" -out "$tls/tls.crt" -config /dev/stdin <<'CERT'
[req]
prompt = no
distinguished_name = dn
x509_extensions = server
[dn]
CN = localhost
[server]
subjectAltName = DNS:localhost,IP:127.0.0.1,IP:::1
basicConstraints = critical,CA:FALSE
keyUsage = critical,digitalSignature,keyEncipherment
extendedKeyUsage = serverAuth
CERT
  chmod 600 "$tls/tls.key"
  chmod 644 "$tls/tls.crt"
fi
{
  printf 'issuer: %s\n' "$CHAT_ISSUER"
  sed -n '/^storage:/,/^staticClients:/p' mock/dex.yaml
  cat <<'CLIENT'
  - id: jarvis-local
    name: LibreChat
    secretEnv: DEX_CLIENT_SECRET
    redirectURIs:
      - http://localhost:8080/chat/oauth/openid/callback
CLIENT
  sed -n '/^connectors:/,$p' mock/dex.yaml
} > local/.state/chat-dex.yaml
chmod 644 local/.state/chat-dex.yaml
export CHAT_DEX_REVISION="$(shasum -a 256 local/.state/chat-dex.yaml | cut -d ' ' -f 1)"
export CHAT_TLS_REVISION="$(cat "$tls/tls.crt" mock/chat-issuer.conf | shasum -a 256 | cut -d ' ' -f 1)"
