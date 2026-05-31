#!/usr/bin/env bash
# Reaper for stuck VS Code/Kiro ripgrep workers.
#
# These leak occasionally and pin CPU at 200-300% per process. They are
# always children of the Kiro main binary and live under
# /opt/kiro/resources/app/node_modules/@vscode/ripgrep. We never want them
# alive longer than ~60 seconds.
#
# Usage:
#     ./bin/kill-stuck-rg.sh             # safe — only reports
#     ./bin/kill-stuck-rg.sh --apply     # actually kill the offenders
#
# Exit codes:
#     0 — nothing stuck (or apply succeeded)
#     1 — stuck workers detected and --apply was not passed

set -euo pipefail

THRESHOLD_SECONDS=30
APPLY=0
[[ "${1-}" == "--apply" ]] && APPLY=1

# Find every kiro-spawned rg process with elapsed time, in seconds.
# `ps -o etimes` is non-portable but Arch's procps supports it.
mapfile -t lines < <(
  ps -eo pid=,etimes=,args= \
    | awk '/\/opt\/kiro\/.*ripgrep/ && $2 > '"$THRESHOLD_SECONDS"' { print $1" "$2 }'
)

if [[ ${#lines[@]} -eq 0 ]]; then
  echo "✅ no stuck ripgrep workers (threshold ${THRESHOLD_SECONDS}s)"
  exit 0
fi

echo "⚠️ stuck ripgrep workers detected (older than ${THRESHOLD_SECONDS}s):"
for ln in "${lines[@]}"; do
  pid=${ln%% *}
  age=${ln##* }
  echo "  PID $pid  (running ${age}s)"
done

if [[ "$APPLY" -ne 1 ]]; then
  echo
  echo "Re-run with --apply to kill them."
  exit 1
fi

for ln in "${lines[@]}"; do
  pid=${ln%% *}
  kill "$pid" 2>/dev/null || true
done
sleep 0.5
# Force-kill anything still alive.
for ln in "${lines[@]}"; do
  pid=${ln%% *}
  if kill -0 "$pid" 2>/dev/null; then
    kill -9 "$pid" 2>/dev/null || true
  fi
done
echo "✅ killed ${#lines[@]} stuck worker(s)"
