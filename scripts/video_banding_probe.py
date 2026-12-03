#!/usr/bin/env python3
"""Простая метрика полос (banding) на кадре готового клипа.

Берёт один кадр через ffmpeg, ищет в нём резкие "ступени" яркости на
горизонтальных линиях — то, что глаз видит как полосы на градиентах
(небо, тень, плавный свет сцены). Метрика грубая и сравнительная: она
не доказывает отсутствие полос, но позволяет сравнить вариант до/после
фильтра на одном и том же кадре.

Использование:
    python scripts/video_banding_probe.py клип.mp4
    python scripts/video_banding_probe.py до.mp4 после.mp4 --time 1.0
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from itertools import pairwise
from pathlib import Path

from PIL import Image

# Соседние пиксели на гладком градиенте почти не различаются; скачок
# на столько уровней яркости подряд не объясняется плавным переходом
# и считается "ступенью" полосы.
_STEP_THRESHOLD = 2
# Разница меньше этого считается "плато" (одна полоса), а не продолжением градиента.
_PLATEAU_MAX = 1


def extract_frame(video: Path, time_s: float) -> Image.Image:
    with tempfile.TemporaryDirectory() as tmp:
        frame = Path(tmp) / "frame.png"
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{time_s:.3f}",
             "-i", str(video), "-frames:v", "1", str(frame)],
            check=True,
        )
        return Image.open(frame).convert("L").copy()


def banding_score(image: Image.Image, *, sample_rows: int = 40) -> float:
    """Среднее число ступеней на строку по горизонтальным линиям кадра."""
    width, height = image.size
    if width < 8 or height < 8:
        raise ValueError("Кадр слишком мал для оценки")
    pixels = image.load()
    rows_to_sample = range(0, height, max(1, height // sample_rows))
    totals = []
    for y in rows_to_sample:
        row = [pixels[x, y] for x in range(width)]
        steps = 0
        plateau = 0
        for previous, current in pairwise(row):
            delta = current - previous
            if abs(delta) <= _PLATEAU_MAX:
                plateau += 1
            elif abs(delta) >= _STEP_THRESHOLD and plateau >= 3:
                steps += 1
                plateau = 0
            else:
                plateau = 0
        totals.append(steps)
    return sum(totals) / len(totals)


def measure(video: Path, time_s: float) -> dict:
    image = extract_frame(video, time_s)
    return {"video": str(video), "time_s": time_s, "width": image.width,
            "height": image.height, "banding_score": round(banding_score(image), 3)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("videos", nargs="+", type=Path, help="Один клип или пара до/после")
    parser.add_argument("--time", dest="time_s", type=float, default=1.0,
                         help="Секунда клипа для кадра (по умолчанию 1.0)")
    args = parser.parse_args(argv)
    if len(args.videos) > 2:
        parser.error("Укажите один клип или пару до/после")
    results = [measure(video, args.time_s) for video in args.videos]
    report: dict = {"frames": results}
    if len(results) == 2:
        before, after = results
        report["diff"] = round(after["banding_score"] - before["banding_score"], 3)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
