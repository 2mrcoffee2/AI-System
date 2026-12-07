"""Локальная панель для смоука. Отдельный временный проект и реальные сборки Docker."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn

from agentos.core.config import Config
from agentos.core.paths import to_windows_path
from agentos.core.router import Router
from agentos.panel.panel import create_app


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=18767)
    args = parser.parse_args()
    with (TemporaryDirectory(prefix=".agentos-scene-smoke-", dir=Path.home()) as directory,
          TemporaryDirectory(prefix="agentos-scene-state-") as data):
        home = Path(directory)
        project = home / "project"
        project.mkdir()
        config = Config.model_validate({
            "roles": {"coder": {"model": "offline"}}, "ollama": {"base_url": "http://127.0.0.1:1"},
            "projects": {"allowed_roots": [to_windows_path(home)]},
        })
        app = create_app(Router(config), data, token="scene-smoke-token")
        with app.state.worker.store.connection() as db:
            db.execute("INSERT INTO projects VALUES(?,?,?,?,?,?,?,0)", (
                "studio-smoke", "3D · тестовый проект", to_windows_path(project),
                str(project), "direct", "confidential", "2026-12-04T00:00:00Z",
            ))
        uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
