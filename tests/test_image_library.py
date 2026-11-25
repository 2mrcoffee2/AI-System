"""T19.10: библиотека пресетов, история запросов проекта, повтор с seed, экспорт параметров с кадром."""

import io
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from agentos.comfyui import (
    ComfyOptions,
    ComfyUIProvider,
    apply_preset,
    chosen_preset,
    find_preset,
    prompt_with_prefix,
)
from agentos.config import ComfyUICfg, Config
from agentos.panel import create_app
from agentos.png_meta import a1111_text, with_text
from tests.test_comfyui import isolated_router, server

PRESETS = ComfyUICfg().presets
PONY = "ponyDiffusionV6XL_v6StartWithThisOne.safetensors"
SDXL = "sd_xl_base_1.0.safetensors"
REFERENCE = json.loads((Path(__file__).parents[1] / "evals" / "comfyui" / "pony_basic_api.json")
                       .read_text(encoding="utf-8"))["prompt"]


def topology(graph):
    return {key: (node["class_type"], {name: value for name, value in node["inputs"].items() if isinstance(value, list)})
            for key, node in graph.items()}


def graph_for(checkpoint, **options):
    selected = ComfyOptions.model_validate(apply_preset({"checkpoint": checkpoint, **options}, PRESETS))
    preset = next((item for item in PRESETS if item.name == selected.preset), None)
    return ComfyUIProvider.workflow(prompt_with_prefix("рыцарь", preset), selected, "agentos_x"), selected


def test_library_contents_and_auto_choice():
    names = [item.name for item in PRESETS]
    assert names == ["pony-v6-xl", "pony-portrait", "pony-landscape", "pony-draft", "sdxl-basic", "sdxl-draft"]
    assert [item.name for item in PRESETS if item.auto] == ["pony-v6-xl"]
    assert find_preset(PONY, PRESETS).name == "pony-v6-xl"
    assert find_preset(SDXL, PRESETS) is None  # стилевые пресеты сами не подставляются
    assert all(item.title for item in PRESETS)


@pytest.mark.security
@pytest.mark.parametrize("preset", [item.name for item in ComfyUICfg().presets])
def test_presets_never_add_graph_nodes(preset):
    checkpoint = PONY if preset.startswith("pony") else SDXL
    graph, selected = graph_for(checkpoint, preset=preset)
    base, _ = graph_for(checkpoint, workflow=selected.workflow)
    assert topology(graph) == topology(base)
    if selected.workflow == "sdxl-pony-v1":
        assert topology(graph) == topology(REFERENCE)
    assert sorted(graph) == sorted(base)


def test_chosen_preset_style_size_and_validation():
    portrait = apply_preset({"checkpoint": PONY, "preset": "pony-portrait"}, PRESETS)
    assert portrait["preset"] == "pony-portrait" and (portrait["width"], portrait["height"]) == (832, 1216)
    assert prompt_with_prefix("рыцарь", chosen_preset("pony-portrait", PONY, PRESETS)) == (
        "score_9, score_8_up, score_7_up, portrait, upper body, detailed face, soft lighting, рыцарь")
    landscape = apply_preset({"checkpoint": PONY, "preset": "pony-landscape"}, PRESETS)
    assert (landscape["width"], landscape["height"]) == (1216, 832)
    assert apply_preset({"checkpoint": PONY, "preset": "pony-draft"}, PRESETS)["steps"] == 12
    sdxl = apply_preset({"checkpoint": SDXL, "preset": "sdxl-basic"}, PRESETS)
    assert sdxl["workflow"] == "basic-v1" and sdxl["negative_prompt"].startswith("low quality")
    with pytest.raises(ValueError, match="для другой модели|рассчитан на модель"):
        apply_preset({"checkpoint": SDXL, "preset": "pony-portrait"}, PRESETS)
    with pytest.raises(ValueError, match="не найден"):
        apply_preset({"checkpoint": PONY, "preset": "hires-fix"}, PRESETS)
    explicit = apply_preset({"checkpoint": PONY, "preset": "pony-portrait", "steps": 30}, PRESETS)
    assert explicit["steps"] == 30  # явное значение человека сильнее пресета


def png(color=(10, 20, 30)):
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), color).save(buffer, "PNG")
    return buffer.getvalue()


def test_png_text_roundtrip_keeps_pixels():
    original = png()
    marked = with_text(original, {"parameters": "рыцарь\nSteps: 25, Seed: 7", "agentos": json.dumps({"seed": 7})})
    image = Image.open(io.BytesIO(marked))
    assert image.text["parameters"] == "рыцарь\nSteps: 25, Seed: 7" and json.loads(image.text["agentos"]) == {"seed": 7}
    assert image.tobytes() == Image.open(io.BytesIO(original)).tobytes()
    again = Image.open(io.BytesIO(with_text(marked, {"parameters": "новое"})))
    assert again.text["parameters"] == "новое" and "agentos" in again.text  # тот же ключ заменён, а не задвоен
    with pytest.raises(ValueError):
        with_text(b"not a png", {"a": "b"})
    text = a1111_text({"prompt": "p", "prompt_sent": "score_9, p", "negative_prompt": "n", "steps": 25,
                       "sampler": "euler", "cfg": 7.0, "seed": 1, "checkpoint": "m", "width": 832, "height": 1216,
                       "preset": "pony-v6-xl"})
    assert text == ("score_9, p\nNegative prompt: n\nSteps: 25, Sampler: euler, CFG scale: 7.0, Seed: 1, "
                    "Size: 832x1216, Model: m, Preset: pony-v6-xl")


def wait_done(client, task, headers):
    for _ in range(300):
        detail = client.get(f"/tasks/{task}", headers=headers).json()
        if detail["status"] in {"done", "failed"}:
            return detail
        time.sleep(.01)
    raise AssertionError("кадр не готов")


def test_history_export_and_repeat_through_api(tmp_path):
    with server() as (provider, _state):
        cfg = Config.model_validate({"roles": {"coder": {"model": "fake"}},
                                     "comfyui": {"enabled": True, "endpoint": provider.endpoint}})
        router = isolated_router(cfg, {"замок на скале": "castle on a cliff", "лес ночью": "forest at night",
                                       "люди": "people", "секретный проект Б": "private project B"})
        app = create_app(router, tmp_path / "data", token="test")
        with app.state.worker.store.connection() as db:
            for name in ("a", "b"):
                (tmp_path / name).mkdir()
                db.execute("INSERT INTO projects VALUES(?,?,?,?,?,?,?,0)",
                           (name, name, "D:\\" + name, str(tmp_path / name), "mirror", "confidential", "now"))
        headers = {"Host": "localhost", "Authorization": "Bearer test"}
        with TestClient(app) as client:
            for name in ("a", "b"):
                text = client.get("/art-consent", headers=headers, params={"project_id": name}).json()["text"]
                client.post("/art-consent", headers=headers, json={"project_id": name, "text": text})

            def generate(project, prompt, seed, **options):
                response = client.post("/images/tasks", headers=headers, json={
                    "prompt": prompt, "provider": "comfyui", "project_id": project,
                    # В подставном ComfyUI есть только sampler euler; явное значение сильнее пресета.
                    "options": {"checkpoint": "test.safetensors", "seed": seed, "steps": 20, "sampler": "euler",
                                **options}})
                assert response.status_code == 201, response.text
                return wait_done(client, response.json()["id"], headers)

            first = generate("a", "замок на скале", 77, preset="sdxl-basic")
            generate("a", "замок на скале", 78)
            generate("a", "лес ночью", 79, negative_prompt="люди")
            generate("b", "секретный проект Б", 80)
            history = client.get("/images/prompts", headers=headers, params={"project_id": "a"}).json()["prompts"]
            assert [item["prompt"] for item in history] == ["forest at night", "castle on a cliff"]
            assert [item["description"] for item in history] == ["лес ночью", "замок на скале"]
            assert history[1]["count"] == 2 and "seed" not in history[1]["options"]
            assert history[0]["options"]["negative_prompt"] == "people" and history[0]["provider"] == "comfyui"
            assert all("private project B" not in item["prompt"] for item in history)  # История другого проекта не видна.
            assert client.get("/images/prompts", headers=headers, params={"project_id": "zzz"}).status_code == 404

            task = first["id"]
            parameters = client.get(f"/media/{task}/parameters.json", headers=headers)
            assert parameters.headers["content-disposition"] == 'attachment; filename="image-77.json"'
            data = parameters.json()
            assert (data["prompt"], data["seed"], data["preset"], data["steps"]) == ("castle on a cliff", 77, "sdxl-basic", 20)
            assert data["description"] == "замок на скале"
            assert data["checkpoint"] == "test.safetensors" and data["generator"] == "Agent-OS"
            exported = client.get(f"/media/{task}/export.png", headers=headers)
            plain = client.get(f"/media/{task}/image.png", headers=headers).content
            image = Image.open(io.BytesIO(exported.content))
            assert "Seed: 77" in image.text["parameters"] and json.loads(image.text["agentos"])["seed"] == 77
            assert image.tobytes() == Image.open(io.BytesIO(plain)).tobytes()

            # Повтор с тем же seed: те же параметры и тот же seed дают тот же граф.
            again = generate("a", "замок на скале", 77, preset="sdxl-basic")
            assert again["media_result"]["parameters"] == first["media_result"]["parameters"]
            assert client.get("/media/nope/export.png", headers=headers).status_code == 404
