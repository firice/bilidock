#!/bin/sh

set -e

DATA_DIR="${BILIDOCK_DATA_DIR:-/data}"
APP_USER="bilidock"
APP_UID="$(id -u "$APP_USER" 2>/dev/null || echo 10001)"
APP_GID="$(id -g "$APP_USER" 2>/dev/null || echo 10001)"

if [ "$(id -u)" = "0" ]; then
    mkdir -p "$DATA_DIR"

    chown -R "$APP_UID:$APP_GID" "$DATA_DIR" 2>/dev/null || true

    chown "$APP_UID:$APP_GID" /app 2>/dev/null || true
    if command -v setpriv >/dev/null 2>&1; then
        exec setpriv --reuid="$APP_UID" --regid="$APP_GID" --clear-groups -- "$@"
    fi
    echo "setpriv is required to drop privileges" >&2
    exit 126
fi

exec "$@"
