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

import hashlib
import json
import os
import re
import sys
import textwrap
import time
import wave
from difflib import SequenceMatcher
from pathlib import Path

SAMPLE_RATE = 24000
ASR_RATE = 16000
SILERO_CIS_FILE = "v5_cis_base_nostress.pt"
SILERO_CIS_SHA256 = "0405777e332906f0644e08a680f7cfdc2137ea864090079c1fdd30a43c1b8761"
SILERO_CIS_VOICE = "ru_ekaterina"


def silero_cis_verified(path):
    try:
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest() == SILERO_CIS_SHA256
    except OSError:
        return False


def timestamp(seconds: float) -> str:
    """Метка времени SRT вида ЧЧ:ММ:СС,мсс."""
    seconds, milliseconds = divmod(round(max(0.0, seconds) * 1000), 1000)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{milliseconds:03d}"


def authored_captions(text, segments, duration):
    """Оставить текст реплики, а время взять из распознавания самого WAV."""
    if not segments:
        return
    lines = textwrap.wrap(text, width=28, break_long_words=False, break_on_hyphens=False)
    words = [word for segment in segments for word in (segment.words or [])]
    source = text.split()
    start = max(0, words[0].start if words else segments[0].start)
    end = min(duration, words[-1].end if words else segments[-1].end)
    offsets = {0: start, len(source): end}

    def comparable(word):
        return re.sub(r"[^\w]", "", word.casefold().replace("ё", "е"))

    matcher = SequenceMatcher(None, [comparable(word) for word in source],
                              [comparable(word.word) for word in words], autojunk=False)
    for left, right, size in matcher.get_matching_blocks():
        for index in range(size):
            offsets[left + index] = min(max(start, words[right + index].start), end)

    anchors = sorted(offsets)

    def at(index):
        if index in offsets:
            return offsets[index]
        upper = next(anchor for anchor in anchors if anchor > index)
        lower = max(anchor for anchor in anchors if anchor < index)
        return offsets[lower] + (offsets[upper] - offsets[lower]) * (index - lower) / (upper - lower)

    consumed = 0
    for index in range(0, len(lines), 2):
        cue = "\n".join(lines[index:index + 2])
        first = at(consumed)
        consumed += len(cue.split())
        yield first, at(consumed), cue


def russian_speech_text(text):
    """Развернуть числа и распространённые сокращения только для синтеза."""
    from num2words import num2words

    def hours(match):
        value = int(match[1])
        unit = "часов"
        if value % 100 not in range(11, 15):
            unit = {1: "час", 2: "часа", 3: "часа", 4: "часа"}.get(value % 10, unit)
        return f"{num2words(value, lang='ru')} {unit}" + ("." if match.end() == len(text) else "")

    prepared = re.sub(r"\b(\d{1,2})[ \t]+ч\.(?=\s|$)", hours, text, flags=re.IGNORECASE)
    for short, full in ((r"т\.\s*е\.", "то есть"), (r"т\.\s*д\.", "так далее"),
                        (r"т\.\s*п\.", "тому подобное")):
        prepared = re.sub(r"\b" + short + r"(?=\s|$|[,!?])", full, prepared, flags=re.IGNORECASE)
    return re.sub(r"(?<!\w)\d{1,12}(?!\w)", lambda match: num2words(int(match[0]), lang="ru"), prepared)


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
        self._silero = {}
        self._accentor = None
        self._transcribers = {}
        self._pyav = None

    # ---------- озвучка ----------

    def speech(self, language: str):
        if language not in self._speech:
            from kokoro import KPipeline

            start = time.monotonic()
            self._speech[language] = (KPipeline(lang_code=language, device="cpu"), time.monotonic() - start)
        pipeline, load_s = self._speech[language]
        return pipeline, load_s

    def tts(self, request: dict) -> dict:
        import numpy
        import soundfile

        text = str(request["text"])
        output = Path(request["output"])
        output.parent.mkdir(parents=True, exist_ok=True)
        if request.get("language") == "ru":
            voice = request["voice"]
            cis = voice == SILERO_CIS_VOICE
            model, load_s = self.silero(cis)
            start = time.monotonic()
            chunks = [model.apply_tts(text=self.accent(part) if cis else part, speaker=voice,
                                      sample_rate=SAMPLE_RATE, put_accent=not cis, put_yo=not cis)
                      for part in textwrap.wrap(russian_speech_text(text), width=700, break_long_words=False)]
        else:
            pipeline, load_s = self.speech(str(request.get("language", "a")))
            start = time.monotonic()
            chunks = [audio for _, _, audio in pipeline(text, voice=str(request.get("voice", "af_heart")))]
        if not chunks:
            raise ValueError("Провайдер озвучки не вернул звук")
        audio = numpy.concatenate(chunks) if len(chunks) > 1 else chunks[0]
        soundfile.write(str(output), audio, SAMPLE_RATE)
        return {"seconds": len(audio) / SAMPLE_RATE, "chunks": len(chunks),
                "load_s": load_s, "synthesis_s": time.monotonic() - start}

    def silero(self, cis=False):
        if cis not in self._silero:
            import torch

            start = time.monotonic()
            path = Path(os.environ["HF_HOME"]) / "silero" / (SILERO_CIS_FILE if cis else "v5_ru.pt")
            if cis and not silero_cis_verified(path):
                raise ValueError("Silero CIS: отсутствуют проверенные веса для ru_ekaterina")
            torch.set_num_threads(min(4, os.cpu_count() or 1))
            model = torch.package.PackageImporter(str(path)).load_pickle("tts_models", "model")
            model.to(torch.device("cpu"))
            self._silero[cis] = (model, time.monotonic() - start)
        return self._silero[cis]

    def accent(self, text):
        if self._accentor is None:
            from silero_stress import load_accentor

            self._accentor = load_accentor()
        return self._accentor(text)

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
            word_timestamps=bool(request.get("text")),
        )
        items = list(segments)
        elapsed = time.monotonic() - start
        limit = wav_seconds(wav)
        lines, previous_end, rows = [], 0.0, []
        script = request.get("text")
        cues = authored_captions(script, items, limit) if script else (
            (segment.start, min(segment.end, limit), segment.text.strip()) for segment in items
        )
        for start, end, text in cues:
            start = max(start, previous_end)
            if not text or end <= start:
                continue
            previous_end = end
            index = len(rows) + 1
            rows.append({"index": index, "start": start, "end": end, "text": text})
            lines.append(f"{index}\n{timestamp(start)} --> {timestamp(end)}\n{text}\n")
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
