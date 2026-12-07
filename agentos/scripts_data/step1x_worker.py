"""Точка входа venv Step1X. Импорты модели выполняются внутри Docker."""

import json
import os
import sys
from pathlib import Path

WORK = Path("/work")
MODELS = Path("/models")


def emit_file(filename, data):
    temporary = WORK / (filename + ".tmp")
    temporary.write_text(json.dumps(data), encoding="utf-8")
    temporary.replace(WORK / filename)


def main():
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    if not (3, 10) <= sys.version_info[:2] <= (3, 12) or sys.prefix == sys.base_prefix:
        raise RuntimeError("Worker требует Python 3.10–3.12 из отдельного venv.")
    payload = json.loads((WORK / "request.json").read_text(encoding="utf-8"))
    seed, triangles = payload["seed"], payload["target_triangles"]
    if (payload.get("version") != 1 or payload["provider"] != "step1x-3d"
            or payload["reference"] != "reference.png" or not (MODELS / "model_index.json").is_file()
            or type(seed) is not int or not 0 <= seed < 2**32
            or type(triangles) is not int or not 100 <= triangles <= 200_000):
        raise ValueError("Недопустимый запрос Step1X или отсутствует локальная конфигурация модели.")

    from PIL import Image

    with Image.open(WORK / "reference.png", formats=["PNG"]) as reference:
        if reference.mode != "RGBA":
            emit_file("response.json", {"version": 1, "error": "reference_alpha_required"})
            return
        transparent, opaque = reference.getchannel("A").getextrema()
        if transparent != 0 or opaque != 255:
            emit_file("response.json", {"version": 1, "error": "reference_alpha_required"})
            return

    import torch

    cuda = tuple(map(int, (torch.version.cuda or "0.0").split(".")[:2]))
    if cuda < (12, 8) or not torch.cuda.is_available():
        raise RuntimeError("Для Step1X нужен CUDA PyTorch версии 12.8 или новее.")
    major, minor = torch.cuda.get_device_capability(0)
    if major == 12 and f"sm_{major}{minor}" not in torch.cuda.get_arch_list():
        raise RuntimeError(f"PyTorch не содержит CUDA-код для sm_{major}{minor}.")
    from step1x3d_geometry.models.pipelines.pipeline import Step1X3DGeometryPipeline

    emit_file("progress.json", {"percent": 8})
    pipeline = Step1X3DGeometryPipeline.from_pretrained(
        str(MODELS), local_files_only=True, use_safetensors=True, torch_dtype=torch.float16,
    ).to("cuda")
    generator = torch.Generator(device="cuda").manual_seed(seed)
    emit_file("progress.json", {"percent": 30})
    output = pipeline(image=str(WORK / "reference.png"), generator=generator,
                      num_inference_steps=50, guidance_scale=7.5, max_facenum=triangles,
                      force_remove_background=False)
    mesh = output.mesh[0]
    if mesh is None or mesh.is_empty:
        raise RuntimeError("Step1X вернул пустую сетку.")
    emit_file("progress.json", {"percent": 90})
    mesh.export(str(WORK / "step1x.glb"))
    emit_file("response.json", {"version": 1, "mesh": "step1x.glb"})
    emit_file("progress.json", {"percent": 100})


if __name__ == "__main__":
    main()
