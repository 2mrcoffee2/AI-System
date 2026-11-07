#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
commands=(
  'agentos bench --long 4096'
  'agentos bench --long 8192'
  'agentos eval --role fast'
  'agentos eval --role coder'
  'agentos eval --role heavy'
)
if [[ "${1:-}" == "--dry-run" ]]; then
  printf 'Ночной план (Ollama и Docker не запускаются):\n'
  printf '  %s\n' "${commands[@]}"
  exit 0
fi

report="docs/BASELINE.md"
{
  printf '\n## Ночной прогон %s\n\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  printf 'Коммит: `%s`\n\n' "$(git rev-parse --short HEAD)"
} >> "$report"
for size in 4096 8192; do
  printf '\n### Длинный вход: %s\n\n```text\n' "$size" >> "$report"
  agentos bench --long "$size" | tee -a "$report"
  printf '\n```\n' >> "$report"
done
for role in fast coder heavy; do
  printf '\n### Evals: %s\n\n```text\n' "$role" >> "$report"
  agentos eval --role "$role" | tee -a "$report"
  printf '\n```\n' >> "$report"
done
