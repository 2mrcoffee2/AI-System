#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
hooks_dir="$(git rev-parse --git-path hooks)"
mkdir -p "$hooks_dir"
cat > "$hooks_dir/pre-push" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
"$(git rev-parse --show-toplevel)/scripts/check.sh"
EOF
chmod +x "$hooks_dir/pre-push"
printf 'Хук pre-push установлен: %s\n' "$hooks_dir/pre-push"
