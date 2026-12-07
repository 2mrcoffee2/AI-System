"""H.5: метрика соответствия референсу — вид спереди модели против референсного фото.

Подсказка для выбора кандидата, а не замена оценки владельца: поле «качество» в
scene-report.json (agentos/scene_asset.py::quality_state) по-прежнему считается
только по owner. `fidelity` — отдельное поле рядом.

Отступление от буквальной постановки H.5: там сказано «запуск в контейнере,
numpy есть». Весь расчёт здесь сделан только на Pillow (already a dependency,
agentos/eval_3d.py уже декодирует PNG через неё) и работает и на хосте, и в
контейнере без новой зависимости numpy — с тем же результатом. render.png и
reference уже лежат на хосте (та же рабочая папка, что видит Docker), так что
сам пересчёт не требует отдельного запуска в песочнице.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageChops, ImageStat

WHITE_THRESHOLD = 245


def silhouette_mask(image: Image.Image, threshold: int = WHITE_THRESHOLD) -> Image.Image:
    """Маска силуэта: не-белые пиксели (фон рендера и референса предполагается белым)."""
    grayscale = image.convert("L")
    return grayscale.point(lambda p: 255 if p < threshold else 0, mode="L").convert("1")


def _pixel_count(mask: Image.Image) -> int:
    return int(ImageStat.Stat(mask).sum[0] / 255)


def silhouette_iou(render: Image.Image, reference: Image.Image, threshold: int = WHITE_THRESHOLD) -> float:
    """IoU силуэтов; референс масштабируется под размер рендера. 0 силуэтов обоих — IoU 1."""
    if reference.size != render.size:
        reference = reference.resize(render.size, Image.Resampling.LANCZOS)
    render_mask = silhouette_mask(render, threshold)
    reference_mask = silhouette_mask(reference, threshold)
    union = _pixel_count(ImageChops.logical_or(render_mask, reference_mask))
    if union == 0:
        return 1.0
    intersection = _pixel_count(ImageChops.logical_and(render_mask, reference_mask))
    return intersection / union


def color_delta(render: Image.Image, reference: Image.Image, threshold: int = WHITE_THRESHOLD) -> float | None:
    """Среднее цветовое расстояние по пересечению силуэтов. None — силуэты не пересекаются."""
    if reference.size != render.size:
        reference = reference.resize(render.size, Image.Resampling.LANCZOS)
    render_rgb, reference_rgb = render.convert("RGB"), reference.convert("RGB")
    region = ImageChops.logical_and(silhouette_mask(render, threshold), silhouette_mask(reference, threshold))
    if _pixel_count(region) == 0:
        return None
    diff = ImageChops.difference(render_rgb, reference_rgb)
    mean = ImageStat.Stat(diff, mask=region).mean
    return sum(value ** 2 for value in mean) ** 0.5


def on_white(image: Image.Image) -> Image.Image:
    if "A" not in image.getbands():
        return image.convert("RGB")
    background = Image.new("RGB", image.size, "white")
    background.paste(image, mask=image.getchannel("A"))
    return background


def fidelity(render_path: str | Path, reference_path: str | Path,
            threshold: int = WHITE_THRESHOLD) -> dict:
    """{"silhouette_iou": 0..1, "color_delta": 0..441.7 или None} для scene-report.json."""
    with Image.open(render_path) as render, Image.open(reference_path) as reference:
        render, reference = on_white(render), on_white(reference)
        return {"silhouette_iou": round(silhouette_iou(render, reference, threshold), 4),
                "color_delta": (round(delta, 2) if (delta := color_delta(render, reference, threshold))
                                is not None else None)}
