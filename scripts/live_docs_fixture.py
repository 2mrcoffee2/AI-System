"""Живой сценарий S6: модель читает сохранённую страницу через подставную сеть."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from agentos.agent.engine import TaskService
from agentos.agent.web_tools import WebClient
from agentos.core.config import load_config
from agentos.core.router import Router
from agentos.projects.project import load_project


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workspace", required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    workspace = Path(args.workspace).expanduser().resolve()
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / ".agentos-project.yaml").write_text("mode: open\n", encoding="utf-8")
    page = (root / "evals" / "fixtures" / "tinygraph.html").read_bytes()
    rss = (b"<rss><channel><item><title>TinyGraph guide</title>"
           b"<link>https://docs.example.org/tinygraph/guide</link>"
           b"<description>Graph API</description></item></channel></rss>")

    def fetcher(url, _ip, _max_bytes, _timeout):
        if url.startswith("https://www.bing.com/search?"):
            return 200, {"content-type": "application/rss+xml"}, rss
        if url == "https://docs.example.org/tinygraph/guide":
            return 200, {"content-type": "text/html"}, page
        return 404, {"content-type": "text/plain"}, b""

    cfg = load_config(root / "config.yaml")
    router = Router(cfg)
    web = WebClient(cfg, load_project(workspace, cfg), resolver=lambda _host: ["93.184.216.34"],
                    fetcher=fetcher)
    service = TaskService(router, os.environ.get("AGENTOS_DATA"))
    task = service.run("Изучи TinyGraph через study_library, создай example.py с рабочим "
                       "примером и укажи URL и дату источника в README.md.",
                       workspace=workspace, verify="test -s example.py", web_client=web)
    status = service.store.task(task)["status"]
    print(f"S6 фикстура: {task} {status}")
    return 0 if status == "done" else 1


if __name__ == "__main__":
    raise SystemExit(main())
