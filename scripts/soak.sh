#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ "${1:-}" == "--dry-run" ]]; then
  printf 'План: 30 задач через очередь, отчёт ресурсов, очистка контейнеров agentos-* старше часа.\n'
  exit 0
fi
report="docs/SOAK-$(date -u +%Y%m%d-%H%M%S).md"
data_dir="${AGENTOS_DATA:-$HOME/.local/share/agentos}"
before_db="$(du -b "$data_dir/state.sqlite" 2>/dev/null | cut -f1 || true)"
for n in $(seq 1 30); do
  agentos queue add "Создай небольшой модуль и проверку для функции обработки строки, вариант $n" >/dev/null
done
/usr/bin/time -v -o "${report%.md}.time" agentos queue run > "${report%.md}.log" 2>&1 || true
peak_mem="$(sed -n 's/.*Maximum resident set size (kbytes): //p' "${report%.md}.time")"
after_db="$(du -b "$data_dir/state.sqlite" 2>/dev/null | cut -f1 || true)"
{
  printf '# Ночной прогон\n\nВремя UTC: %s\n\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  printf 'Задач: 30\nПик памяти воркера: %s КБ\nРазмер БД: %s → %s байт\nРазмер лога: %s байт\n\n' "${peak_mem:-неизвестно}" "${before_db:-0}" "${after_db:-0}" "$(stat -c%s "${report%.md}.log")"
  printf '## Статусы и эскалации\n\n```text\n'
  AGENTOS_SOAK_DB="$data_dir/state.sqlite" python -c 'import os,sqlite3; db=sqlite3.connect(os.environ["AGENTOS_SOAK_DB"]); print(db.execute("select status,count(*) from tasks group by status").fetchall()); print("Эскалации:",db.execute("select count(*) from events where component=\"cloud\"").fetchone()[0])' || true
  printf '\n```\n'
  printf '## Остаточные контейнеры\n\n```text\n'
  docker ps -a --filter name=agentos- --format '{{.Names}} {{.Status}}' || true
  printf '\n```\n'
} > "$report"
python -c 'from agentos.docker_cleanup import cleanup; print("Очищены:", cleanup(dry_run=False))' >> "$report"
printf 'Отчёт: %s\n' "$report"
