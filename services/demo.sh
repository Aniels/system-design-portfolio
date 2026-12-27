#!/bin/sh
set -eu
umask 077
cd "$(dirname "$0")"
root="$(mktemp -d)"
a= b=
cleanup() {
  if [ -n "$a" ]; then kill "$a" 2>/dev/null || :; fi
  if [ -n "$b" ]; then kill "$b" 2>/dev/null || :; fi
  wait || :
  rm -rf "$root"
}
trap cleanup EXIT
trap 'exit 0' INT TERM
for name in links stock; do
  mkdir "$root/$name"
  node -p "require('node:crypto').randomBytes(32).toString('hex')" > "$root/$name/token"
done
export ORIGIN=https://go.example.org HOSTS=example.org
STATE_DIRECTORY="$root/links" CREDENTIALS_DIRECTORY="$root/links" sh run.sh links &
a=$!
STATE_DIRECTORY="$root/stock" CREDENTIALS_DIRECTORY="$root/stock" sh run.sh stock &
b=$!
sleep 1
kill -0 "$a" && kill -0 "$b" || exit 1
echo "Local demo only. Read each temporary key in a private terminal:"
echo "http://127.0.0.1:8311    cat $root/links/token"
echo "http://127.0.0.1:8312    cat $root/stock/token"
echo "Test redirects on http://127.0.0.1:8311/r/CODE. Ctrl+C removes demo data."
while kill -0 "$a" && kill -0 "$b"; do sleep 1; done
exit 1
