#!/bin/sh
# Run from a reviewed checkout of the repository on a dedicated Linux host.
set -eu
cd "$(dirname "$0")"
test "$(id -u)" = 0
export PATH=/usr/local/bin:/usr/bin:/bin
node -e "if(process.versions.node.split('.')[0]!=='24')process.exit(1);require('node:sqlite')"
command -v curl >/dev/null
systemd-analyze verify ./aj@.service
test -s /etc/aj/links.env
test -f /etc/aj/stock.env
for name in links stock; do
  test -s "/etc/aj/$name.key"
  chmod 600 "/etc/aj/$name.key"
done
if cmp -s /etc/aj/links.key /etc/aj/stock.key; then echo 'Use separate credentials' >&2; exit 2; fi
install -d -m 755 /opt/aj
release=$(mktemp -d /opt/aj/release.XXXXXXXX)
chmod 755 "$release"
install -m 644 server.mjs store.mjs console.js index.html run.sh backup.mjs smoke.sh "$release/"
old=$(readlink /opt/aj/current || true)
activate() {
  ln -s "$1" /opt/aj/.next-$$
  mv -Tf /opt/aj/.next-$$ /opt/aj/current
}
install -m 644 aj@.service /etc/systemd/system/aj@.service
systemctl daemon-reload
activate "$release"
if systemctl restart aj@links aj@stock; then
  for n in 1 2 3 4 5; do
    sleep 1
    if sh "$release/smoke.sh"; then
      systemctl enable aj@links aj@stock
      echo "Active $release, previous $old"
      exit 0
    fi
  done
fi
systemctl stop aj@links aj@stock
if [ -n "$old" ]; then
  activate "$old"
  systemctl restart aj@links aj@stock
  sleep 2
  sh "$old/smoke.sh"
fi
echo 'Activation failed. Inspect journal and verify the previous release.' >&2
exit 1
