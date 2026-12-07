"""Сравнение графа Pony с сохранённым эталоном ComfyUI."""

import json
from pathlib import Path

from agentos.studios.image.comfyui import ComfyOptions, ComfyUIProvider


def test_pony_workflow_matches_saved_graph():
    reference = Path(__file__).resolve().parents[1] / "evals/comfyui/pony_basic_api.json"
    graph = json.loads(reference.read_text(encoding="utf-8"))["prompt"]
    options = ComfyOptions(checkpoint="ponyDiffusionV6XL_v6StartWithThisOne.safetensors",
                           workflow="sdxl-pony-v1", width=832, height=1216, seed=123456789,
                           steps=20, cfg=7, sampler="euler_ancestral", negative_prompt="<NEGATIVE PROMPT>")
    assert ComfyUIProvider.workflow("<POSITIVE PROMPT>", options, "pony") == graph


def test_windows_launcher_uses_low_vram():
    launcher = Path(__file__).resolve().parents[1] / "scripts/run_pony.bat"
    command = next(line for line in launcher.read_text(encoding="utf-8").splitlines() if "main.py" in line)
    assert "--windows-standalone-build --lowvram" in command
