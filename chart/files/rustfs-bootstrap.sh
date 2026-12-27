# Invoked with sh -ec. The Job retries startup failures with backoff.
set -u
umask 077
[ -n "$RUSTFS_ACCESS_KEY" ] && [ -n "$RUSTFS_SECRET_KEY" ] &&
  [ -n "$JARVIS_S3_ACCESS_KEY" ] && [ -n "$JARVIS_S3_SECRET_KEY" ] &&
  [ "$RUSTFS_ACCESS_KEY" != "$JARVIS_S3_ACCESS_KEY" ] &&
  [ "$RUSTFS_SECRET_KEY" != "$JARVIS_S3_SECRET_KEY" ] || {
    echo "RustFS requires separate nonempty administrator and API credentials" >&2
    exit 1
  }

# Avoid logging client output containing account details.
configure() {
  rc "$@" >/dev/null 2>&1 || {
    echo "RustFS bootstrap failed at $1 $2" >&2
    exit 1
  }
}
configure alias set store "$JARVIS_S3_ENDPOINT" "$RUSTFS_ACCESS_KEY" "$RUSTFS_SECRET_KEY"
configure mb --ignore-existing store/jarvis-private
configure anonymous set private store/jarvis-private
cat >/tmp/policy.json <<'POLICY'
{
  "Version": "2012-10-17",
  "Statement": [
    {"Effect":"Allow","Action":["s3:ListBucket"],"Resource":["arn:aws:s3:::jarvis-private"]},
    {"Effect":"Allow","Action":["s3:GetObject","s3:PutObject","s3:DeleteObject"],"Resource":["arn:aws:s3:::jarvis-private/*"]}
  ]
}
POLICY
configure admin policy create store/ jarvis-storage /tmp/policy.json
configure admin user add store/ "$JARVIS_S3_ACCESS_KEY" "$JARVIS_S3_SECRET_KEY"
configure admin policy attach store/ jarvis-storage --user "$JARVIS_S3_ACCESS_KEY"
configure alias set api "$JARVIS_S3_ENDPOINT" "$JARVIS_S3_ACCESS_KEY" "$JARVIS_S3_SECRET_KEY"
configure ls api/jarvis-private/
