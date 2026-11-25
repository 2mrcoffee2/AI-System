#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
output="${1:-/mnt/d/AI_Agent_System/agent-os-snapshot.zip}"
if [[ -n "$(git status --porcelain)" ]]; then
  echo "Есть незакоммиченные файлы; снимок содержит только HEAD." >&2
fi
mkdir -p "$(dirname "$output")"
git archive --format=zip --prefix=agent-os/ -o "$output" HEAD
printf '%s\n' "$output"
