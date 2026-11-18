"""Обёртка для `agentos profile`: python scripts/profile.py [--dry-run] [--roles fast,small]."""

import sys

from agentos.cli import main

if __name__ == "__main__":
    sys.exit(main(["profile", *sys.argv[1:]]))
