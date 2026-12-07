"""F3.1: прогон набора качества 3D-персонажей (evals/3d).

Полный прогон требует локальной Ollama и Docker-образа agentos-sandbox:3d-assets:
    python scripts/eval_3d.py --out runs/3d-2026-12-02
План без модели и Docker (проверяется тестами):
    python scripts/eval_3d.py --dry-run

На выходе: <out>/contact-sheet.png (один лист со всеми видами) и <out>/scores.json.
Оценку vision заполняет локальная модель роли `vision`, если она установлена;
поле `owner` в каждой строке владелец заполняет руками — без него качество
считается неоценённым.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from urllib.parse import urlsplit

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agentos.core.router import AgentOSError
from agentos.studios.scene.eval_3d import (
    SHEET_NAME,
    TABLE_NAME,
    contact_sheet,
    dry_run,
    load_requests,
    render_request,
    rescore,
    runs_on,
    score_row,
    score_with_vision,
    table,
    write_table,
)
from agentos.studios.scene.scene_pipeline import vision_available
from agentos.tools.base import ToolError

REQUESTS = ROOT / "evals" / "3d" / "requests.json"
KIT_REQUESTS = ROOT / "evals" / "3d" / "run1.json"
RUN2_REQUESTS = ROOT / "evals" / "3d" / "run2.json"


def build_router():
    """Роутер по конфигурации владельца; облако выключено принудительно."""

    from agentos.core.config import load_config
    from agentos.core.router import Router

    cfg = load_config(ROOT / "config.yaml")
    cfg.cloud.enabled = False
    return Router(cfg, httpx.Client(trust_env=False)), cfg


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Набор качества 3D-персонажей")
    parser.add_argument("--requests", help="файл набора запросов")
    parser.add_argument("--path", choices=("legacy", "kit", "run2"), default="legacy", help="движок оценки")
    parser.add_argument("--out", default=str(ROOT / "runs" / "3d-quality"), help="папка отчёта")
    parser.add_argument("--only", nargs="*", help="только эти идентификаторы запросов")
    parser.add_argument("--dry-run", action="store_true", help="план без Ollama и Docker")
    parser.add_argument("--no-vision", action="store_true", help="не звать визуальную модель")
    parser.add_argument("--rescore", help="пересчитать качество в готовом scores.json после правок owner")
    args = parser.parse_args(argv)

    if args.rescore:
        import json
        data = rescore(json.loads(Path(args.rescore).read_text(encoding="utf-8")))
        print("таблица:", write_table(data, args.rescore))
        print("средняя оценка владельца:", data["average"], "· строк без оценки:", len(data["owner_pending"]))
        return 0

    defaults = {"legacy": REQUESTS, "kit": KIT_REQUESTS, "run2": RUN2_REQUESTS}
    source = Path(args.requests) if args.requests else defaults[args.path]
    requests = load_requests(source)
    if args.only:
        requests = [item for item in requests if item.id in set(args.only)]
        if not requests:
            print("Ни один идентификатор не совпал с набором")
            return 2
    out = Path(args.out)
    if args.dry_run:
        for line in dry_run(requests, vision=not args.no_vision, path=args.path):
            print(line)
        rows = [score_row(request, status="not_rendered", error="--dry-run: без Docker и Ollama")
                for request in requests]
        print("таблица:", write_table(table(rows, sheet=None), out / TABLE_NAME))
        return 0

    router, cfg = build_router()
    if urlsplit(cfg.ollama.base_url).hostname not in {"localhost", "127.0.0.1", "::1"}:
        if args.path == "legacy":
            print("Для старого шаблона нужна локальная Ollama.")
            return 1
        router = None
    try:
        use_vision = router is not None and not args.no_vision and vision_available(router)
    except (AgentOSError, OSError, httpx.HTTPError):
        use_vision = False
    if not use_vision:
        print("Визуальная модель недоступна или отключена: оценку vision не ставим")
    rows = []
    for request in requests:
        if not runs_on(request, args.path):
            rows.append(score_row(request, status="planned", error="Маршрут запланирован."))
            continue
        print("—", request.id, flush=True)
        try:
            built = render_request(request, out, out / "work", None if args.path == "run2" else router, cfg.sandbox,
                                   requests_root=source.parent, path=args.path, printer=cfg.print)
        except (AgentOSError, ToolError, OSError, ValueError, httpx.HTTPError) as error:
            print("   не собрано:", error)
            rows.append(score_row(request, status="failed", error=str(error)))
            continue
        row = score_row(request, status="rendered", views=built["views"], report=built["report"])
        if use_vision:
            try:
                row = score_row(request, status="rendered", views=built["views"], report=built["report"],
                                vision=score_with_vision(row, request, router, out, path=args.path))
            except (AgentOSError, ToolError, OSError, ValueError, httpx.HTTPError) as error:
                print("   оценка vision не получена:", error)
                row["vision_error"] = str(error)
        rows.append(row)
    print("лист:", contact_sheet([row for row in rows if row["status"] != "planned"], out / SHEET_NAME, out))
    data = table(rows)
    data["path"] = args.path
    data["vision_model"] = router.role("vision").model if use_vision else None
    print("таблица:", write_table(data, out / TABLE_NAME))
    print("vision_average:", data["vision_average"], "· fidelity_average (IoU силуэта):",
          data["fidelity_average"], "· оценка владельца:", data["average"])
    print("fidelity — подсказка для выбора кандидата, не замена оценки владельца.")
    print("Заполните поле owner в каждой строке: без него качество считается неоценённым.")
    return int(any(row["status"] == "failed" or row["validity"]["status"] == "failed" for row in rows))


if __name__ == "__main__":
    raise SystemExit(main())
