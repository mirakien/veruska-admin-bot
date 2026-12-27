#!/usr/bin/env bash
set -euo pipefail

# Sync google_token.json from /config (addon_config) into /data whenever it is new or updated
if [[ -f /config/google_token.json ]] && [[ ! -f /data/google_token.json || /config/google_token.json -nt /data/google_token.json ]]; then
  cp /config/google_token.json /data/google_token.json
fi

exec python -m veruska_bot.main
