"""Долгоживущий процесс озвучки и распознавания речи.

Запускается отдельным интерпретатором (на ноутбуке — Windows Python из
`D:\\aipipe\\venv`), потому что Kokoro и faster-whisper живут именно там.
Модели загружаются один раз и переиспользуются между заданиями пакета.

Протокол — строки JSON в stdin, строки JSON в stdout:

    {"command": "ping"}
    {"command": "tts", "text": ..., "voice": ..., "language": ..., "output": ...}
    {"command": "asr", "wav": ..., "output": ..., "model": ..., "language": ...}
                       # wav — готовый моно-WAV 16 кГц, его готовит пайплайн
    {"command": "shutdown"}

Модуль не импортирует остальной AgentOS: он должен запускаться чужим
интерпретатором без установленного пакета.
"""

from __future__ import annotations

import json
import os
import sys
import time
import wave
from pathlib import Path

SAMPLE_RATE = 24000
ASR_RATE = 16000


def timestamp(seconds: float) -> str:
    """Метка времени SRT вида ЧЧ:ММ:СС,мсс."""
    seconds = max(0.0, seconds)
    hours, rest = divmod(seconds, 3600)
    minutes, rest = divmod(rest, 60)
    whole = int(rest)
    return f"{int(hours):02d}:{int(minutes):02d}:{whole:02d},{round((rest - whole) * 1000):03d}"


def pyav_conflict() -> str:
    """Проверить, умеет ли PyAV в этом окружении открывать файл так, как ждёт faster-whisper.

    Возвращает описание конфликта или пустую строку. Обход (декодирование через
    FFmpeg) применяется всегда, но факт конфликта попадает в манифест задания.
    """
    try:
        import inspect

        import av
    except ImportError as error:  # PyAV может отсутствовать целиком
        return f"PyAV недоступен: {error}"
    try:
        parameters = inspect.signature(av.open).parameters
    except (TypeError, ValueError):
        return "Подпись av.open недоступна для проверки"
    if "metadata_errors" in parameters or any(
        parameter.kind is parameter.VAR_KEYWORD for parameter in parameters.values()
    ):
        return ""
    return "av.open() без параметра metadata_errors: faster_whisper.audio.decode_audio несовместим"


def wav_seconds(path: Path) -> float:
    with wave.open(str(path)) as handle:
        return handle.getnframes() / handle.getframerate()


class Worker:
    """Хранит загруженные модели между командами одного пакета."""

    def __init__(self) -> None:
        self._speech = {}
        self._transcribers = {}
        self._pyav = None

    # ---------- озвучка ----------

    def speech(self, language: str):
        if language not in self._speech:
            from kokoro import KPipeline

            start = time.monotonic()
            self._speech[language] = (KPipeline(lang_code=language), time.monotonic() - start)
        pipeline, load_s = self._speech[language]
        return pipeline, load_s

    def tts(self, request: dict) -> dict:
        import numpy
        import soundfile

        text = str(request["text"])
        output = Path(request["output"])
        output.parent.mkdir(parents=True, exist_ok=True)
        pipeline, load_s = self.speech(str(request.get("language", "a")))
        start = time.monotonic()
        chunks = [audio for _, _, audio in pipeline(text, voice=str(request.get("voice", "af_heart")))]
        if not chunks:
            raise ValueError("Kokoro не вернул звук")
        audio = numpy.concatenate(chunks) if len(chunks) > 1 else chunks[0]
        soundfile.write(str(output), audio, SAMPLE_RATE)
        return {"seconds": len(audio) / SAMPLE_RATE, "chunks": len(chunks),
                "load_s": load_s, "synthesis_s": time.monotonic() - start}

    # ---------- распознавание ----------

    def transcriber(self, model: str):
        if model not in self._transcribers:
            from faster_whisper import WhisperModel

            start = time.monotonic()
            self._transcribers[model] = (
                WhisperModel(model, device="cpu", compute_type="int8"), time.monotonic() - start,
            )
        return self._transcribers[model]

    def read(self, path: Path):
        """Прочитать готовый моно-WAV 16 кГц: декодированием занимается пайплайн.

        Своего FFmpeg у процесса нет — он может работать чужим интерпретатором
        на другой платформе. Путь `faster_whisper.audio.decode_audio` не трогаем
        из-за несовместимого PyAV, модель получает готовый массив.
        """
        import soundfile

        samples, rate = soundfile.read(str(path), dtype="float32")
        if rate != ASR_RATE or samples.ndim != 1:
            raise ValueError(f"Нужен моно-WAV {ASR_RATE} Гц для распознавания: {path.name}")
        return samples

    def asr(self, request: dict) -> dict:
        wav = Path(request["wav"])
        output = Path(request["output"])
        output.parent.mkdir(parents=True, exist_ok=True)
        if self._pyav is None:
            self._pyav = pyav_conflict()
        samples = self.read(wav)
        model, load_s = self.transcriber(str(request.get("model", "Systran/faster-whisper-small")))
        start = time.monotonic()
        segments, info = model.transcribe(
            samples, language=str(request.get("language", "en")), beam_size=5, vad_filter=False,
        )
        items = list(segments)
        elapsed = time.monotonic() - start
        limit = wav_seconds(wav)
        lines, previous_end, rows = [], 0.0, []
        for index, segment in enumerate(items, start=1):
            text = segment.text.strip()
            if not text or segment.end <= segment.start or segment.start < previous_end - 0.001:
                raise ValueError(f"Сегмент {index} нарушает порядок или пуст")
            previous_end = segment.end
            rows.append({"index": index, "start": segment.start, "end": segment.end, "text": text})
            lines.append(f"{index}\n{timestamp(segment.start)} --> {timestamp(segment.end)}\n{text}\n")
        if not lines:
            raise ValueError("Распознавание не дало ни одного сегмента")
        output.write_text("\n".join(lines), encoding="utf-8", newline="\n")
        return {"segments": rows, "language": info.language, "probability": info.language_probability,
                "wav_seconds": limit, "covered_seconds": previous_end,
                "load_s": load_s, "recognition_s": elapsed, "pyav_conflict": self._pyav}

    # ---------- цикл ----------

    def handle(self, request: dict) -> dict:
        command = request.get("command")
        if command == "ping":
            return {"ok": True, "pyav_conflict": pyav_conflict(), "python": sys.version.split()[0]}
        if command == "tts":
            return {"ok": True, **self.tts(request)}
        if command == "asr":
            return {"ok": True, **self.asr(request)}
        raise ValueError(f"Неизвестная команда: {command!r}")


def main() -> int:
    # Kokoro, huggingface_hub и faster-whisper печатают предупреждения в stdout.
    # Протокол идёт по собственной копии дескриптора, а обычный stdout уводится
    # в stderr, иначе посторонняя строка ломает разбор ответа.
    channel = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8", newline="\n")
    sys.stdout = sys.stderr
    # Интерпретатор Windows декодирует stdin по кодировке системы, и кириллица
    # в путях приходит искажённой. Кодировку задаём сами, не полагаясь на окружение.
    sys.stdin.reconfigure(encoding="utf-8")
    worker = Worker()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
            if request.get("command") == "shutdown":
                break
            answer = worker.handle(request)
        except Exception as error:  # noqa: BLE001 — ответ клиенту вместо падения процесса
            answer = {"ok": False, "error": f"{type(error).__name__}: {error}"}
        channel.write(json.dumps(answer, ensure_ascii=False) + "\n")
        channel.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
