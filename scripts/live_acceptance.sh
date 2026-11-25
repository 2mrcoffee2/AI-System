#!/usr/bin/env bash
set -uo pipefail

cd "$(dirname "$0")/.."
dry_run=false
if [[ "${1:-}" == "--dry-run" ]]; then dry_run=true; fi
work="${AGENTOS_LIVE_WORKSPACE:-$PWD/workspace/live-acceptance}"
mkdir_command=(mkdir -p "$work")
cases=()

run_case() {
  local title="$1"; shift
  if "$dry_run"; then
    printf 'ПЛАН %-22s' "$title"
    printf '%q ' "$@"
    printf '\n'
    return
  fi
  local started ended status
  started="$(date +%s)"
  "$@"
  status=$?
  ended="$(date +%s)"
  cases+=("$title|$status|$((ended-started))")
}

if ! "$dry_run"; then "${mkdir_command[@]}"; fi
run_case 'S1 простая функция' agentos run 'Создай функцию add(a, b), тест и README' \
  --workspace "$work/simple" --verify 'python -m pytest -q'
run_case 'S3 парсер логов' agentos run --orchestrate --no-ask \
  'Создай CLI-парсер логов с подсчётом уровней и тестами' --workspace "$work/log-parser"
run_case 'S5 архив и e-mail' agentos run \
  'Создай небольшой zip с текстовым файлом, найди в нём все e-mail через готовый инструмент и запиши результат в REPORT.md' \
  --workspace "$work/archive" --verify 'test -f REPORT.md'
run_case 'S6 документация' python scripts/live_docs_fixture.py --workspace "$work/docs"
run_case 'S9 куб' agentos scene --description 'Замкнутый куб 10 на 10 на 10 мм' \
  --dimensions 10 10 10 --workspace "$work/cube"
if [[ -n "${AGENTOS_DRAFT_ID:-}" ]]; then
  run_case 'S10 Outbox dry-run' agentos message send "$AGENTOS_DRAFT_ID"
elif "$dry_run"; then
  printf 'ПЛАН %-22s%s\n' 'S10 Outbox dry-run' 'AGENTOS_DRAFT_ID=<id> agentos message send <id>'
else
  cases+=("S10 Outbox dry-run|пропущено|0")
fi

if ! "$dry_run"; then
  printf '\n%-24s %-12s %s\n' 'Сценарий' 'Код' 'Секунды'
  for row in "${cases[@]}"; do
    IFS='|' read -r title status elapsed <<< "$row"
    printf '%-24s %-12s %s\n' "$title" "$status" "$elapsed"
  done
fi
