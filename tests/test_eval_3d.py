"""F3.1: набор качества 3D — план без Docker, лист видов и таблица оценок."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from agentos.studios.scene import eval_3d
from agentos.studios.scene.eval_3d import (
    CRITERION_KEYS,
    VIEW_NAMES,
    Eval3DRequest,
    QualityScore,
    blank_scores,
    contact_sheet,
    dry_run,
    load_requests,
    rescore,
    score_row,
    score_with_vision,
    table,
    view_strip,
    write_table,
)
from agentos.studios.scene.scene_asset import quality_state

ROOT = Path(__file__).parents[1]
REQUESTS = ROOT / "evals" / "3d" / "requests.json"


def make_request(name="robot"):
    return Eval3DRequest(id=name, prompt="Робот с антеннами", features=["антенны"], expect=["две антенны"])


def test_fixed_set_has_ten_unique_requests_and_matching_criteria():
    requests = load_requests(REQUESTS)
    assert len(requests) == 10
    assert len({item.id for item in requests}) == 10
    criteria = json.loads((ROOT / "evals" / "3d" / "criteria.json").read_text(encoding="utf-8"))
    assert [item["key"] for item in criteria["criteria"]] == list(CRITERION_KEYS)


def test_duplicate_identifier_is_rejected(tmp_path):
    path = tmp_path / "requests.json"
    path.write_text(json.dumps({"requests": [{"id": "robot", "prompt": "a"}, {"id": "robot", "prompt": "b"}]}),
                    encoding="utf-8")
    with pytest.raises(ValueError, match="Повторяющиеся"):
        load_requests(path)


def test_dry_run_plans_every_request_without_docker_or_ollama():
    requests = load_requests(REQUESTS)
    lines = dry_run(requests)
    assert lines[0].startswith("запросов=10")
    assert "front, side, back, three_quarter" in lines[0]
    for request in requests:
        assert any(line.startswith(request.id + ":") for line in lines)


def test_score_row_and_table_carry_fidelity_as_a_hint_not_a_replacement():
    """H.5: fidelity рядом с vision_average и owner, не заменяет их."""
    with_fidelity = score_row(make_request("robot-a"), status="rendered",
                              report={"fidelity": {"silhouette_iou": 0.8, "color_delta": 12.5}})
    without_fidelity = score_row(make_request("robot-b"), status="rendered", report={})
    assert with_fidelity["fidelity"] == {"silhouette_iou": 0.8, "color_delta": 12.5}
    assert without_fidelity["fidelity"] is None
    data = table([with_fidelity, without_fidelity])
    assert data["fidelity_average"] == 0.8
    assert data["average"] is None  # оценка владельца не заполнена — не fidelity её не заменяет


def test_dry_run_script_writes_empty_table(tmp_path, monkeypatch):
    import importlib.util

    spec = importlib.util.spec_from_file_location("eval_3d_cli", ROOT / "scripts" / "eval_3d.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "build_router", lambda: pytest.fail("--dry-run не должен звать Ollama"))
    assert module.main(["--dry-run", "--out", str(tmp_path)]) == 0
    data = json.loads((tmp_path / "scores.json").read_text(encoding="utf-8"))
    assert data["requests"] == 10 and data["rendered"] == 0 and data["contact_sheet"] is None
    assert data["average"] is None and len(data["owner_pending"]) == 10
    assert all(row["status"] == "not_rendered" for row in data["rows"])


def test_row_quality_is_not_assessed_until_owner_scores_every_criterion():
    row = score_row(make_request(), status="rendered", report={"triangles": 5000, "roundtrip": True})
    assert row["validity"]["triangles"] == 5000 and row["validity"]["roundtrip"] is True
    assert row["quality"]["status"] == "not_assessed" and row["quality"]["average"] is None
    partial = {key: 4 for key in CRITERION_KEYS[:-1]}
    assert quality_state(partial)["status"] == "not_assessed"
    full = dict.fromkeys(CRITERION_KEYS, 4)
    assert quality_state(full) == {"status": "assessed", "scores": full, "average": 4.0,
                                   "source": None, "detail": "Средняя оценка качества 4.0 из 5 по 7 критериям"}


def test_vision_score_does_not_make_quality_assessed():
    vision = dict.fromkeys(CRITERION_KEYS, 5) | {"comment": "хорошо"}
    row = score_row(make_request(), status="rendered", vision=vision)
    assert row["vision_average"] == 5.0
    assert row["quality"]["status"] == "not_assessed"
    assert table([row])["average"] is None and table([row])["vision_average"] == 5.0


def test_rescore_picks_up_owner_scores(tmp_path):
    rows = [score_row(make_request("robot"), status="rendered"),
            score_row(make_request("cat"), status="rendered")]
    path = write_table(table(rows), tmp_path / "scores.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["rows"][0]["owner"] = dict.fromkeys(CRITERION_KEYS, 3)
    data["rows"][0]["owner"]["face"] = 1
    updated = rescore(data)
    assert updated["rows"][0]["quality"]["status"] == "assessed"
    assert updated["rows"][0]["quality"]["average"] == pytest.approx(2.71, abs=0.01)
    assert updated["owner_pending"] == ["cat"]
    assert updated["average"] == pytest.approx(2.71, abs=0.01)
    assert updated["created"] == data["created"] and updated["rescored"]


def test_contact_sheet_is_one_png_with_a_cell_per_view(tmp_path):
    frame = Image.new("RGB", (64, 96), (200, 30, 30))
    (tmp_path / "robot").mkdir()
    frame.save(tmp_path / "robot" / "front.png")
    rows = [score_row(make_request("robot"), status="rendered", views={"front": "robot/front.png"}),
            score_row(make_request("cat"), status="failed")]
    path = contact_sheet(rows, tmp_path / "contact-sheet.png", tmp_path)
    with Image.open(path) as sheet:
        assert sheet.format == "PNG"
        assert sheet.width == eval_3d.LABEL_WIDTH + len(VIEW_NAMES) * (eval_3d.CELL + eval_3d.GUTTER)
        assert sheet.height == 28 + 2 * (eval_3d.CELL + eval_3d.GUTTER)


def test_view_strip_holds_four_views_and_missing_renders_do_not_break_it(tmp_path):
    row = score_row(make_request(), status="failed")
    with Image.open(__import__("io").BytesIO(view_strip(row, tmp_path))) as strip:
        assert strip.width == len(VIEW_NAMES) * (eval_3d.CELL + eval_3d.GUTTER)


def test_vision_scoring_is_skipped_without_the_role(tmp_path):
    router = SimpleNamespace(cfg=SimpleNamespace(roles={}),
                             chat=lambda *args, **kwargs: pytest.fail("роли vision нет"))
    row = score_row(make_request(), status="rendered")
    assert score_with_vision(row, make_request(), router, tmp_path) is None


def test_vision_scoring_sends_one_image_and_returns_five_point_scores(tmp_path):
    scores = QualityScore(**(dict.fromkeys(CRITERION_KEYS, 2) | {"comment": "руки слиплись"}))
    sent = {}

    def chat(role, messages, **kwargs):
        sent.update(role=role, messages=messages, kwargs=kwargs)
        return SimpleNamespace(parsed=scores)

    router = SimpleNamespace(cfg=SimpleNamespace(roles={"vision": object()}),
                             role=lambda name: SimpleNamespace(model="qwen3-vl:4b"),
                             installed_models=lambda: ["qwen3-vl:4b"], chat=chat)
    row = score_row(make_request(), status="rendered")
    result = score_with_vision(row, make_request(), router, tmp_path)
    assert result == dict.fromkeys(CRITERION_KEYS, 2) | {"comment": "руки слиплись"}
    assert sent["role"] == "vision" and len(sent["messages"][0]["images"]) == 1
    assert sent["kwargs"]["schema"] is QualityScore and sent["kwargs"]["think"] is False
    assert "Робот с антеннами" in sent["messages"][0]["content"]
    assert all(key in sent["messages"][0]["content"] for key in CRITERION_KEYS)


def test_scores_outside_one_to_five_are_rejected():
    with pytest.raises(ValueError):
        QualityScore(**(dict.fromkeys(CRITERION_KEYS, 6)))
    assert blank_scores() == dict.fromkeys(CRITERION_KEYS, None)


def test_render_request_asks_for_the_back_view_and_collects_four_files(tmp_path, monkeypatch):
    """Набор просит вид сзади явно; обычный прогон панели его не заказывает."""
    captured = {}

    class Spec:
        rigged = False

        def model_dump(self):
            return {"kind": "robot", "rigged": False}

    def fake_spec(prompt, features, reference, mode, router, stage, on_observation=None):
        captured.update(prompt=prompt, features=features, reference=reference, mode=mode)
        return Spec(), None, "fake-coder"

    def fake_render(work, sandbox, stage, data, reference_image=None):
        captured["data"] = data
        work = Path(work)
        work.mkdir(parents=True, exist_ok=True)
        for name in ("front.png", "side.png", "back.png", "preview.png"):
            Image.new("RGB", (32, 32), (10, 90, 10)).save(work / name)
        return SimpleNamespace(root=work), {"triangles": 1234, "roundtrip": {"triangles": 1234}}

    monkeypatch.setattr(eval_3d, "build_asset_spec", fake_spec)
    monkeypatch.setattr(eval_3d, "render_asset", fake_render)
    built = eval_3d.render_request(make_request(), tmp_path / "out", tmp_path / "work", None, None)
    assert captured["data"]["views"] == list(VIEW_NAMES) and captured["reference"] is None
    assert sorted(built["views"]) == sorted(VIEW_NAMES)
    for relative in built["views"].values():
        assert (tmp_path / "out" / relative).is_file()


def test_blender_script_renders_back_view_only_on_request():
    from agentos.resources import read_script

    source = read_script("blender_asset.py")
    assert 'if "back" in (data.get("views") or ()):' in source
    assert 'render(scene, "back.png")' in source
    assert "back.png" not in str(__import__("agentos.studios.scene.scene_asset", fromlist=["ASSET_FILES"]).ASSET_FILES)
