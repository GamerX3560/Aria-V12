#!/usr/bin/env bash
# Background loop wrapper around bin/kill-stuck-rg.sh
# ───────────────────────────────────────────────────────────
# Runs as a user systemd service; checks every 30s. If two
# stuck ripgrep workers are pinning CPU for >30s the reaper
# kills them and the next iteration confirms.

set -euo pipefail

ARIA_DIR="${ARIA_DIR:-$HOME/aria}"
REAPER="$ARIA_DIR/bin/kill-stuck-rg.sh"
INTERVAL="${ARIA_REAPER_INTERVAL:-30}"

trap 'echo "reaper: exit"; exit 0' TERM INT

while true; do
  # --apply only kills; it doesn't error if nothing's stuck.
  "$REAPER" --apply >/dev/null 2>&1 || true
  sleep "$INTERVAL"
done
