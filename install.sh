#!/bin/sh
# Install Gargle as a systemd service on Debian/Ubuntu. Run as root from the project folder.
# Re-running upgrades the code and keeps your config and index.
set -eu
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }
here=$(cd "$(dirname "$0")" && pwd)

if ! python3 -c 'import sys,sqlite3; assert sys.version_info>=(3,9); sqlite3.connect(":memory:").execute("create virtual table t using fts5(a)")' 2>/dev/null; then
  echo "Need python3 >= 3.9 with SQLite FTS5. On Debian/Ubuntu: apt install python3" >&2; exit 1
fi

id gargle >/dev/null 2>&1 || useradd --system --home-dir /var/lib/gargle --shell /usr/sbin/nologin gargle
mkdir -p /opt/gargle /etc/gargle
rm -rf /opt/gargle/gargle /opt/gargle/deploy
cp -r "$here/gargle" "$here/deploy" /opt/gargle/
find /opt/gargle -name __pycache__ -prune -exec rm -rf {} +
chmod 755 /opt/gargle/deploy/run.sh

if [ ! -f /etc/gargle/gargle.conf ]; then
  cp "$here/deploy/gargle.conf" /etc/gargle/gargle.conf
  echo "Created /etc/gargle/gargle.conf -- edit it for your network."
fi
[ -f /etc/gargle/hosts.txt ] || printf '# One hostname or URL per line, e.g.\n# dinoisland.beach\n' > /etc/gargle/hosts.txt
cp "$here/deploy/gargle.service" /etc/systemd/system/gargle.service
systemctl daemon-reload
systemctl enable gargle >/dev/null
systemctl restart gargle
sleep 2
systemctl --no-pager --lines=5 status gargle || true
echo
echo "Gargle is running. Browse to http://$(hostname -I | awk '{print $1}')/"
echo "Logs: journalctl -u gargle -f    Config: /etc/gargle/gargle.conf"
