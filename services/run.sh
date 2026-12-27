#!/bin/sh
set -eu
umask 077
cd "$(dirname "$0")"
case "$1" in
  links) PORT=8311 ;;
  stock) PORT=8312 ;;
  *) exit 2 ;;
esac
export PORT SERVICE="$1" BIND=127.0.0.1
export DB_FILE="${STATE_DIRECTORY:?}/app.db" TOKEN_FILE="${CREDENTIALS_DIRECTORY:?}/token"
exec node server.mjs
