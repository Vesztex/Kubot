#!/bin/sh
set -eu
data_dir="${KUBOT_DATA_DIR:-/data}"
case "$data_dir" in /|""|/app|/opt) echo "Invalid data directory" >&2; exit 64;; esac
mkdir -p "$data_dir"
chown -R --no-dereference 10001:10001 "$data_dir"
exec gosu kubot python -m kubot
