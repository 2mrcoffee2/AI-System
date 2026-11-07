#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
ruff check .
pytest -q
# Три сценария на подставной модели; не обращаются к Ollama.
pytest -q tests/test_engine.py tests/test_critic.py tests/test_execution.py
