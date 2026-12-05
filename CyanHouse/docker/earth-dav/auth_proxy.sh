#!/bin/sh
# rclone's --auth-proxy for the earth-dav container (docker-compose.yml,
# EARTH.md "WebDAV"): turns a login into that user's own folder of
# Documents, /mnt/earth/EARTH/Shared/<user> (config.json's DOCUMENTS_DIR is
# /mnt/earth/EARTH/Shared), made on first use.
#
# The login was checked already: nginx asked the API (api/services/
# earth_dav.py), which hands back `<user>:<secret>` for rclone in place of
# what the client sent. The secret (./secret beside this script, made by
# the API) only proves the request came that way; anything else is refused.
#
# rclone writes {"user": ..., "pass": ..., ...} to stdin and wants the
# backend's config on stdout; a non-zero exit refuses the login.
set -eu

SHARED=/mnt/earth/EARTH/Shared
SECRET_FILE=/earth-dav/secret

in=$(cat)
user=$(printf '%s' "$in" | sed -n 's/.*"user"[[:space:]]*:[[:space:]]*"\([A-Za-z0-9_.-]*\)".*/\1/p')
pass=$(printf '%s' "$in" | sed -n 's/.*"pass"[[:space:]]*:[[:space:]]*"\([0-9a-f]*\)".*/\1/p')
secret=$(cat "$SECRET_FILE" 2>/dev/null || true)

case "$user" in ''|.|..|.*) echo "bad user" >&2; exit 1 ;; esac
if [ -z "$secret" ] || [ "$pass" != "$secret" ]; then
    echo "refused $user: not sent by nginx" >&2
    exit 1
fi
# Never a folder on the internal disk under the bare mount point.
if ! mountpoint -q /mnt/earth || [ ! -d "$SHARED" ]; then
    echo "Earth is not mounted" >&2
    exit 1
fi
mkdir -p "$SHARED/$user"
printf '{"type": "local", "_root": "%s/%s"}\n' "$SHARED" "$user"
