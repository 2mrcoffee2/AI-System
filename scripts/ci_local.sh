#!/usr/bin/env bash
set -euo pipefail

repo_root=$(git -C "$(dirname "${BASH_SOURCE[0]}")/.." rev-parse --show-toplevel)
tmp_dir=$(mktemp -d /tmp/agentos-ci.XXXXXX)
trap 'rm -rf -- "$tmp_dir"' EXIT
clone_dir="$tmp_dir/repo"
export HOME="$tmp_dir/home"
mkdir -p "$HOME"
export GIT_CONFIG_GLOBAL=/dev/null
export GIT_CONFIG_NOSYSTEM=1
while IFS= read -r variable; do
  unset "$variable"
done < <(compgen -e | grep '^AGENTOS_' || true)

printf 'Клонирую %s во временный каталог\n' "$repo_root"
git clone --quiet --no-hardlinks "$repo_root" "$clone_dir"
git -C "$clone_dir" checkout --quiet "$(git -C "$repo_root" rev-parse HEAD)"
if [[ -e "$clone_dir/.env" || -e "$clone_dir/config.local.yaml" ]]; then
  printf 'В чистом клоне обнаружена локальная конфигурация\n' >&2
  exit 2
fi

cd "$clone_dir"
python3.12 -m venv .venv
export PATH="$clone_dir/.venv/bin:$PATH"
python -V
pip install -e '.[dev]'
pip freeze
ruff check . --output-format=github
pytest -q -m 'not live and not docker' -n auto
pytest -q -m security
python scripts/check_state.py
