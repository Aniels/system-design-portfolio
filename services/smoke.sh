#!/bin/sh
set -eu
for port in 8311 8312; do
  curl --fail --silent --show-error --max-time 5 "http://127.0.0.1:$port/ready"
  code=$(curl --silent --show-error --max-time 5 -o /dev/null -w '%{http_code}' "http://127.0.0.1:$port/v1/links")
  test "$code" = 401
done
if [ -n "${LINK_DOMAIN:-}" ]; then
  for path in / /ready /console.js /v1/links /v1/members; do
    code=$(curl --silent --show-error --max-time 5 -o /dev/null -w '%{http_code}' "https://$LINK_DOMAIN$path")
    test "$code" = 404
  done
fi
echo ' checks passed'
