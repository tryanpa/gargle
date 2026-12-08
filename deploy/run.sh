#!/bin/sh
# Turns /etc/gargle/gargle.conf (loaded by systemd) into `gargle run` arguments.
set -e
args="--db ${GARGLE_DB:-/var/lib/gargle/gargle.db} run --host ${GARGLE_HOST:-0.0.0.0} --port ${GARGLE_PORT:-80}"
args="$args --workers ${GARGLE_WORKERS:-8} --delay ${GARGLE_DELAY:-1.0} --recrawl-hours ${GARGLE_RECRAWL_HOURS:-24}"
for a in $GARGLE_ALLOW;    do args="$args --allow $a"; done
for s in $GARGLE_SEEDS;    do args="$args --seed $s"; done
for c in $GARGLE_DISCOVER; do args="$args --discover $c"; done
[ -n "$GARGLE_HOSTS_FILE" ] && args="$args --hosts-file $GARGLE_HOSTS_FILE"
[ "$GARGLE_INSECURE_TLS" = "1" ] && args="$args --insecure-tls"
[ "$GARGLE_IGNORE_ROBOTS" = "1" ] && args="$args --ignore-robots"
cd "${GARGLE_HOME:-/opt/gargle}"
exec python3 -u -m gargle $args
