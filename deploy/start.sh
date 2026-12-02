#!/bin/sh
# Container entry point. Runs briefly as root to prepare the data volume,
# then hands over to the unprivileged "app" user for the server itself.
set -eu

mkdir -p /data/.garminconnect

# Two secrets are files, not variables. They arrive base64-encoded in
# environment variables (set with `fly secrets`) and are written to the
# volume on every start, so the secret is always the source of truth.
# (tr strips any stray line endings a Windows shell may have added.)
if [ -n "${GARMIN_TOKENS_B64:-}" ]; then
  printf '%s' "$GARMIN_TOKENS_B64" | tr -d '\r\n ' | base64 -d > /data/.garminconnect/garmin_tokens.json
fi
if [ -n "${COACH_NOTES_B64:-}" ]; then
  printf '%s' "$COACH_NOTES_B64" | tr -d '\r\n ' | base64 -d > /data/coach_notes.md
fi

chown -R app:app /data
chmod 700 /data/.garminconnect

# The file copies above are all the app needs; keep the encoded originals
# out of the server's environment.
unset GARMIN_TOKENS_B64 COACH_NOTES_B64

exec setpriv --reuid=app --regid=app --init-groups \
  uvicorn --factory tip.web.app:create_app \
  --host 0.0.0.0 --port 8080 \
  --proxy-headers --forwarded-allow-ips='*'
