"""T19.1: сбор, формат и запись измерений `agentos profile` на подставных клиентах."""

import json

import httpx

from agentos import cli, perf
from agentos.config import Config
from agentos.state import Store


def cfg():
    return Config.model_validate({"roles": {"fast": {"model": "m-fast"}, "embed": {"model": "m-embed"}}})


def test_dry_run_collects_every_group_without_real_services(monkeypatch):
    monkeypatch.setattr("agentos.perf.subprocess.run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no process")))
    rows = perf.collect(cfg(), dry_run=True, roles=None, docker_runs=2)
    groups = {row.group for row in rows}
    assert {"ollama", "gpu", "docker", "sqlite", "sse", "панель", "comfyui"} <= groups
    names = [row.name for row in rows]
    assert not any("m-embed" in name for name in names)
    assert {row.source for row in rows if row.group in {"ollama", "docker", "comfyui", "gpu"}} == {"dry-run"}
    ttft = [row for row in rows if "время первого токена" in row.name]
    assert [row.name.split(" · ")[1] for row in ttft] == ["холодный", "тёплый"]
    rate = next(row for row in rows if "холодный · токены/с" in row.name)
    assert rate.value == 40.0 and rate.unit == "ток/с"
    frame = next(row for row in rows if row.group == "comfyui")
    assert frame.value == 180.1 and "832×1216" in frame.name


def test_unavailable_services_marked_for_human():
    def down(request):
        raise httpx.ConnectError("down", request=request)

    rows = perf.ollama_roles(cfg(), None, transport=httpx.MockTransport(down), source="машина агента")
    assert rows[0].source == perf.HUMAN and rows[0].value is None and "agentos profile" in rows[0].note
    frames = perf.comfy_frames("http://127.0.0.1:8188", transport=httpx.MockTransport(down), source="x")
    assert frames[0].source == perf.HUMAN
    empty = perf.comfy_frames("http://127.0.0.1:8188", source="x",
                              transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"jobs": []})))
    assert empty[0].value is None and "нет завершённых" in empty[0].name
    assert perf.nvidia_smi(run=lambda *a, **k: (_ for _ in ()).throw(OSError())) is None


def test_markdown_format_and_metrics_table(tmp_path):
    rows = [perf.Measurement("ollama", "fast · TTFT", 812.5, "мс", "машина агента", details={"count": 2}),
            perf.Measurement("comfyui", "кадр", None, "", perf.HUMAN, "сгенерируйте кадр")]
    text = perf.render_markdown(rows, title="T", command="agentos profile", created="2026-11-18")
    assert "| fast · TTFT | 812.5 | мс | машина агента | count=2 |" in text
    assert "| кадр | — |  | измерить человеку | сгенерируйте кадр |" in text
    assert text.count("## ") == 2
    store = Store(tmp_path / "state.sqlite")
    assert perf.save_metrics(store, rows, "run1") == 2
    with store.connection() as db:
        saved = [dict(row) for row in db.execute("SELECT * FROM metrics ORDER BY id")]
    assert [row["name"] for row in saved] == ["fast · TTFT", "кадр"] and saved[1]["value"] is None
    assert json.loads(saved[0]["details"])["count"] == 2


def test_stage_durations_from_journal(tmp_path):
    store = Store(tmp_path / "state.sqlite")
    task = store.create("x")
    for stage, tool in (("plan", None), ("tool", "write_file"), ("verify", None)):
        action = store.begin_action(task, {"stage": stage, **({"tool": tool} if tool else {})})
        store.finish_action(action, {"ok": True})
    with store.connection() as db:
        store._event(db, task, "final_review", {"critic_passed": True})
    names = [row.name for row in perf.stage_durations(store, source="x")]
    assert any("план" in name for name in names) and any("запись файла" in name for name in names)
    assert any("проверка" in name for name in names) and any("критик" in name for name in names)
    assert perf.stage_durations(Store(tmp_path / "empty.sqlite"), source="x")[0].source == perf.HUMAN


def test_cli_dry_run_writes_report(tmp_path, monkeypatch, capsys):
    config = cfg()
    monkeypatch.setattr(cli, "load_config", lambda path=None: config)
    monkeypatch.setattr(cli, "Router", lambda c: type("R", (), {"cfg": c})())
    output = tmp_path / "perf.md"
    assert cli.main(["profile", "--dry-run", "--docker-runs", "1", "--output", str(output)]) == 0
    text = output.read_text(encoding="utf-8")
    assert "agentos profile --dry-run" in text and "dry-run" in text and "## sqlite" in text
    assert "Отчёт:" in capsys.readouterr().out
