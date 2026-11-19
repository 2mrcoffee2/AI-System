#!/bin/bash
# T19.7: время основного прогона тестов «до» и «после» одной командой.
# Использование: scripts/time_tests.sh <коммит-до> [повторов]
# «До» — чистый клон указанного коммита, последовательно; «после» — рабочее дерево,
# последовательно и с pytest-xdist (-n auto). Нужен активированный .venv с dev-зависимостями.
set -u
before=${1:?укажите коммит «до», например cccba35}
repeats=${2:-2}
root=$(cd "$(dirname "$0")/.." && pwd)
clone=$(mktemp -d /tmp/agentos-time-XXXX)
git clone -q "$root" "$clone" && git -C "$clone" checkout -q "$before"

run() {
  local dir=$1; shift
  local out start end
  out=$(mktemp)
  start=$(date +%s.%N)
  (cd "$dir" && python -m pytest -q -m 'not live and not docker' -p no:cacheprovider "$@" > "$out" 2>&1)
  end=$(date +%s.%N)
  printf '%s %s: %s; по часам %.1f с\n' "$(basename "$dir")" "$*" "$(tail -1 "$out")" "$(echo "$end - $start" | bc)"
  rm -f "$out"
}

for _ in $(seq "$repeats"); do
  run "$clone" -p no:randomly -p no:xdist
  run "$root" -p no:randomly
  run "$root" -n auto
done
rm -rf "$clone"
