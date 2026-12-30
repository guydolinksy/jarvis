# Continue in the existing RustFS bootstrap Job with a separate IAM user.
[ -n "$MINIO_ACCESS_KEY" ] && [ -n "$MINIO_SECRET_KEY" ] &&
  [ "$MINIO_ACCESS_KEY" != "$RUSTFS_ACCESS_KEY" ] &&
  [ "$MINIO_ACCESS_KEY" != "$JARVIS_S3_ACCESS_KEY" ] &&
  [ "$MINIO_SECRET_KEY" != "$RUSTFS_SECRET_KEY" ] &&
  [ "$MINIO_SECRET_KEY" != "$JARVIS_S3_SECRET_KEY" ] || {
    echo "Use independent interpreter storage credentials" >&2
    exit 1
  }
configure mb --ignore-existing store/jarvis-code
configure anonymous set private store/jarvis-code
cat >/tmp/code-policy.json <<'POLICY'
{
  "Version": "2012-10-17",
  "Statement": [
    {"Effect":"Allow","Action":["s3:ListBucket","s3:GetBucketLocation","s3:ListBucketMultipartUploads"],"Resource":["arn:aws:s3:::jarvis-code"]},
    {"Effect":"Allow","Action":["s3:GetObject","s3:PutObject","s3:DeleteObject","s3:AbortMultipartUpload","s3:ListMultipartUploadParts"],"Resource":["arn:aws:s3:::jarvis-code/*"]}
  ]
}
POLICY
configure admin policy create store/ jarvis-code /tmp/code-policy.json
configure admin user add store/ "$MINIO_ACCESS_KEY" "$MINIO_SECRET_KEY"
configure admin policy attach store/ jarvis-code --user "$MINIO_ACCESS_KEY"
configure alias set code "$JARVIS_S3_ENDPOINT" "$MINIO_ACCESS_KEY" "$MINIO_SECRET_KEY"
configure ls code/jarvis-code/
