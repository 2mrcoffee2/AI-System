"""T17.5: документация ComfyUI для GTX 1660 Ti содержит команды запуска и раздел о чёрных кадрах."""

from pathlib import Path

DOC = (Path(__file__).parents[1] / "docs" / "COMFYUI.md").read_text(encoding="utf-8")


def test_doc_has_model_file_launch_and_black_frames():
    assert "ponyDiffusionV6XL_v6StartWithThisOne.safetensors" in DOC and "models\\checkpoints" in DOC
    assert "LoRA не нужна" in DOC
    assert "main.py --windows-standalone-build --lowvram" in DOC
    assert "### Чёрные кадры" in DOC and "--fp32-vae" in DOC and "--force-fp32" in DOC
    assert "180,1 с" in DOC and "оценка" in DOC
    assert "huggingface.co/AstraliteHeart/pony-diffusion-v6" in DOC
    assert "### Порядок проверки" in DOC
