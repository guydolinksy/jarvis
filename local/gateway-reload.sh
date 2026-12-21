#!/bin/sh
# Run after nginx's standard template renderer.
(
  template=/etc/nginx/templates/default.conf.template
  previous=$(sha256sum "$template")
  while sleep 1; do
    current=$(sha256sum "$template") || continue
    [ "$current" != "$previous" ] || continue
    previous=$current
    /docker-entrypoint.d/20-envsubst-on-templates.sh && nginx -s reload
  done
) &
