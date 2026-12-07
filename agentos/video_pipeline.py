"""Пилотный исполнитель видеозаданий: до трёх роликов за один локальный запуск.

Этапы одного задания: клипы → WAV (Kokoro) → SRT (faster-whisper) →
:func:`agentos.video_assembler.assemble_video` → FFprobe → манифест.
Задания идут строго последовательно; GPU берётся под общей блокировкой
:mod:`agentos.gpu`, поэтому пилот не мешает панели и чужой очереди.

Это не Workflow Engine и не диспетчер: один процесс, один список заданий,
никакой параллельности и никакого общего состояния панели.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import secrets
import select
import shutil
import subprocess
import threading
import time
import wave
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .comfy_video import VideoOptions, WanVideoProvider
from .gpu import GpuCoordinator
from .resources import PACKAGE_DIR
from .video_assembler import VideoAssemblyError, VideoExport, assemble_video
from .video_worker import wav_seconds

MAX_JOBS = 3
INPUTS = "входы"
EXPORT = "экспорт"
MANIFEST = "манифест.json"
REPORT = "отчёт-пакета.json"
WORKER_TIMEOUT = 1800.0


# ---------------------------------------------------------------- конфигурация


class ToolsSpec(BaseModel):
    """Пути к внешним инструментам. Задаются конфигурацией, не угадываются."""

    model_config = ConfigDict(extra="forbid")
    ffmpeg: str = Field(default="ffmpeg", min_length=1, max_length=400)
    ffprobe: str = Field(default="ffprobe", min_length=1, max_length=400)
    # Интерпретатор процесса озвучки и ASR. На ноутбуке это Windows Python
    # из D:\aipipe\venv, который WSL запускает напрямую.
    worker_python: str = Field(default="", max_length=400)
    worker_kind: Literal["native", "windows"] = "native"
    hf_home: str = Field(default="", max_length=400)
    data_dir: str = Field(default="", max_length=400)


class WanSpec(BaseModel):
    """Поддерживаемые параметры Wan 2.2 TI2V-5B."""

    model_config = ConfigDict(extra="forbid")
    width: int = Field(default=704, ge=256, le=1280, multiple_of=16)
    height: int = Field(default=1280, ge=256, le=1280, multiple_of=16)
    frames: int = Field(default=121, ge=9, le=241)
    fps: int = Field(default=24, ge=1, le=60)
    steps: int = Field(default=30, ge=1, le=80)
    cfg: float = Field(default=5.0, ge=1.0, le=30.0)
    sampler: str = Field(default="uni_pc", min_length=1, max_length=80)
    scheduler: str = Field(default="simple", min_length=1, max_length=80)
    shift: float = Field(default=8.0, ge=1.0, le=20.0)


class SceneSpec(BaseModel):
    """Одна сцена: промпт и необязательный seed для воспроизводимости."""

    model_config = ConfigDict(extra="forbid")
    prompt: str = Field(min_length=1, max_length=2000)
    negative: str = Field(default="", max_length=2000)
    seed: int | None = Field(default=None, ge=0, le=2**53 - 1)
    # Готовый клип вместо генерации: только для фикстур и проверки автоматизации.
    clip: str = Field(default="", max_length=400)


class ExportSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fps: int = Field(default=24, ge=1, le=60)
    crf: int = Field(default=20, ge=0, le=51)
    audio_bitrate_kbps: int = Field(default=192, ge=32, le=320)
    # Опциональный фильтр против полос (banding) на градиентах Wan I2V; см. docs/VIDEO_PIPELINE.md.
    deband: bool = Field(default=False)


class JobSpec(BaseModel):
    """Вход одного видеозадания."""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{1,38}$")
    text: str = Field(min_length=1, max_length=4000)
    scenes: list[SceneSpec] = Field(min_length=1, max_length=4)
    wan: WanSpec = Field(default_factory=WanSpec)
    voice: str = Field(default="af_heart", min_length=1, max_length=60)
    # Код языка Kokoro ("a" — американский английский) и язык распознавания.
    speech_language: str = Field(default="a", min_length=1, max_length=8)
    language: str = Field(default="en", min_length=2, max_length=8)
    max_motion_frames: int | None = Field(default=None, ge=9, le=241)
    output: str = Field(min_length=1, max_length=120)
    timeout_s: float = Field(default=1800, gt=0, le=36000)

    @model_validator(mode="after")
    def check_output(self):
        path = Path(self.output)
        if path.is_absolute() or ".." in path.parts or "\\" in self.output:
            raise ValueError("Папка результата задаётся относительным путём внутри корня пакета")
        return self


class BatchSpec(BaseModel):
    """Пакет: до трёх заданий, общий корень результатов и общие инструменты."""

    model_config = ConfigDict(extra="forbid")
    root: str = Field(min_length=1, max_length=400)
    source: Literal["wan", "fixtures"] = "wan"
    asr_model: str = Field(default="Systran/faster-whisper-small", min_length=1, max_length=200)
    export: ExportSpec = Field(default_factory=ExportSpec)
    tools: ToolsSpec = Field(default_factory=ToolsSpec)
    jobs: list[JobSpec] = Field(min_length=1, max_length=MAX_JOBS)

    @model_validator(mode="after")
    def check_jobs(self):
        identifiers = [job.id for job in self.jobs]
        outputs = [job.output for job in self.jobs]
        if len(set(identifiers)) != len(identifiers):
            raise ValueError("Идентификаторы заданий повторяются")
        if len(set(outputs)) != len(outputs):
            raise ValueError("Папки результата заданий повторяются")
        if self.source == "fixtures":
            for job in self.jobs:
                if not all(scene.clip for scene in job.scenes):
                    raise ValueError(f"Задание {job.id}: для фикстур у каждой сцены нужен clip")
        return self


def load_batch(path: str | os.PathLike) -> BatchSpec:
    """Прочитать и полностью проверить конфигурацию пакета до запуска пайплайна."""
    # Не отображение YAML отсеет сама модель: сообщение pydantic точнее ручного.
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return BatchSpec.model_validate(data)


# ---------------------------------------------------------------- вспомогательное


def to_windows_path(path: Path) -> str:
    """Перевести путь WSL в путь Windows для процесса озвучки."""
    parts = path.resolve().parts
    if len(parts) >= 3 and parts[0] == "/" and parts[1] == "mnt" and len(parts[2]) == 1:
        tail = "\\".join(parts[3:])
        return f"{parts[2].upper()}:\\{tail}" if tail else f"{parts[2].upper()}:\\"
    raise ValueError(f"Путь {path} недоступен процессу Windows: перенесите его на диск Windows")


def digest(values: object) -> str:
    """Короткий отпечаток входов задания для безопасного продолжения."""
    raw = json.dumps(values, ensure_ascii=False, sort_keys=True, default=str).encode()
    return hashlib.sha256(raw).hexdigest()


@dataclass
class Stage:
    name: str
    seconds: float


@dataclass
class JobResult:
    """Итог одного задания. `open` — этап недоступен в этом окружении."""

    id: str
    status: Literal["done", "failed", "open"]
    output: str = ""
    error: str = ""
    reused: bool = False
    synthetic: bool = True
    stages: list[Stage] = field(default_factory=list)
    manifest: str = ""

    @property
    def seconds(self) -> float:
        return sum(stage.seconds for stage in self.stages)


@dataclass
class BatchResult:
    root: str
    jobs: list[JobResult]
    report: str = ""

    def summary(self) -> dict:
        slowest = max(
            (stage for job in self.jobs for stage in job.stages),
            key=lambda stage: stage.seconds, default=None,
        )
        return {
            "корень": self.root,
            "готово": sum(job.status == "done" for job in self.jobs),
            "с ошибкой": sum(job.status == "failed" for job in self.jobs),
            "открыто": sum(job.status == "open" for job in self.jobs),
            "дольше всего": {"этап": slowest.name, "секунд": round(slowest.seconds, 2)}
            if slowest else None,
            "синтетические клипы": sorted(job.id for job in self.jobs if job.synthetic),
            "настоящий Wan": sorted(job.id for job in self.jobs if not job.synthetic),
        }


class PipelineError(RuntimeError):
    """Задание остановлено с объяснением; остальные задания продолжаются."""


class VoiceTooLong(PipelineError):
    """Длительность WAV превышает доступное движение."""


def fit_voice_frames(wan: WanSpec, seconds: float, maximum: int) -> int:
    """Wan использует последовательности из 4n+1 кадров."""
    frames = max(wan.frames, math.ceil(seconds * wan.fps))
    frames = 1 + 4 * math.ceil((frames - 1) / 4)
    if frames > maximum:
        raise VoiceTooLong(
            f"Озвучка длится {seconds:.2f} с, предел профиля — {maximum / wan.fps:.2f} с. "
            "Сократите реплику или выберите более длинный профиль в разделе «Дополнительно»."
        )
    return frames


# ---------------------------------------------------------------- внешние шаги


class MediaProbe:
    """Проверка медиафайла до передачи в сборщик."""

    def __init__(self, ffprobe: str = "ffprobe"):
        self.ffprobe = ffprobe

    def probe(self, path: Path) -> dict:
        result = subprocess.run(
            [self.ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
            check=False, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120,
        )
        if result.returncode:
            raise PipelineError(f"FFprobe не прочитал {path.name}: {result.stderr.strip()[:300]}")
        try:
            report = json.loads(result.stdout)
            streams = report["streams"]
        except (ValueError, KeyError) as error:
            raise PipelineError(f"FFprobe вернул некорректный JSON для {path.name}") from error
        if not any(stream.get("codec_type") == "video" for stream in streams):
            raise PipelineError(f"В файле {path.name} нет видеопотока")
        return report


class SpeechWorker:
    """Один долгоживущий процесс Kokoro и faster-whisper на весь пакет."""

    def __init__(self, tools: ToolsSpec, staging: Path | None = None, *,
                 is_cancelled=None, offline=False):
        self.tools = tools
        self.staging = staging
        self.process: subprocess.Popen | None = None
        self.is_cancelled = is_cancelled
        self.offline = offline

    def available(self) -> bool:
        return bool(self.tools.worker_python)

    def path(self, path: Path) -> str:
        return to_windows_path(path) if self.tools.worker_kind == "windows" else str(path)

    def script(self) -> str:
        """Путь к скрипту процесса, видимый его интерпретатором.

        Пакет установлен в WSL, а интерпретатор Windows каталоги WSL не читает,
        поэтому для `worker_kind: windows` скрипт кладётся рядом с результатами
        пакета — они и так лежат на диске Windows.
        """
        source = PACKAGE_DIR / "video_worker.py"
        if self.tools.worker_kind != "windows":
            return str(source)
        if self.staging is None:
            raise PipelineError("Для worker_kind: windows нужен корень пакета на диске Windows")
        folder = self.staging / ".worker"
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / source.name
        shutil.copyfile(source, target)
        return to_windows_path(target)

    def start(self) -> None:
        if self.process is not None or not self.available():
            return
        environment = dict(os.environ, PYTHONIOENCODING="utf-8", HF_HUB_DISABLE_SYMLINKS_WARNING="1")
        if self.tools.hf_home:
            environment["HF_HOME"] = self.tools.hf_home
        if self.offline:
            environment.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
        self.process = subprocess.Popen(
            [self.tools.worker_python, "-I", self.script()],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", env=environment, shell=False,
        )

    def ask(self, request: dict) -> dict:
        if not self.available():
            raise PipelineError("Процесс озвучки не настроен: задайте tools.worker_python")
        self.start()
        assert self.process is not None and self.process.stdin and self.process.stdout
        try:
            self.process.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
            self.process.stdin.flush()
            deadline = time.monotonic() + WORKER_TIMEOUT
            while self.is_cancelled and not select.select([self.process.stdout], [], [], 0.2)[0]:
                if self.is_cancelled() or time.monotonic() >= deadline:
                    self.process.kill()
                    self.process.wait()
                    raise PipelineError("Операция озвучки или ASR остановлена")
            line = self.process.stdout.readline()
        except (BrokenPipeError, OSError) as error:
            raise PipelineError(f"Процесс озвучки оборвался: {error}") from error
        if not line:
            raise PipelineError("Процесс озвучки закрылся без ответа")
        try:
            answer = json.loads(line)
        except ValueError as error:
            # Посторонняя строка означает рассинхронизацию: следующее задание
            # получило бы чужой ответ, поэтому процесс поднимается заново.
            self.close()
            raise PipelineError(
                f"Процесс озвучки ответил не по протоколу: {line.strip()[:200]!r}"
            ) from error
        if not answer.get("ok"):
            raise PipelineError(str(answer.get("error", "неизвестная ошибка процесса озвучки")))
        return answer

    def close(self) -> None:
        if self.process is None:
            return
        try:
            if self.process.stdin:
                self.process.stdin.write(json.dumps({"command": "shutdown"}) + "\n")
                self.process.stdin.flush()
                self.process.stdin.close()
            self.process.wait(timeout=30)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            self.process.kill()
            self.process.wait()
        finally:
            self.process = None


class ClipSource:
    """Откуда берутся клипы сцены."""

    synthetic = True

    def produce(self, job: JobSpec, scene: SceneSpec, index: int, target: Path) -> dict:
        raise NotImplementedError


class FixtureClips(ClipSource):
    """Готовые файлы вместо генерации. Помечаются как синтетические."""

    synthetic = True

    def __init__(self, base: Path):
        self.base = base

    def produce(self, job: JobSpec, scene: SceneSpec, index: int, target: Path) -> dict:
        source = (self.base / scene.clip).resolve()
        if not source.is_file():
            raise PipelineError(f"Фикстура сцены {index} не найдена: {scene.clip}")
        shutil.copyfile(source, target)
        return {"источник": "фикстура", "файл": scene.clip, "синтетический": True}


class WanClips(ClipSource):
    """Настоящая генерация в локальном ComfyUI под общей блокировкой GPU."""

    synthetic = False

    def __init__(self, provider: WanVideoProvider, coordinator: GpuCoordinator, graphs: Path, *,
                 cancel=None, on_wait=None, on_event=None, on_generation=None, reference=None):
        self.provider = provider
        self.coordinator = coordinator
        self.graphs = graphs
        self.cancel = cancel if cancel is not None else threading.Event()
        self.on_wait = on_wait
        self.on_event = on_event
        self.on_generation = on_generation
        self.reference = reference

    def produce(self, job: JobSpec, scene: SceneSpec, index: int, target: Path) -> dict:
        options = VideoOptions(
            **job.wan.model_dump(),
            **({"seed": scene.seed} if scene.seed is not None else {}),
        )
        events: list[dict] = []

        def emit(name, payload):
            events.append({name: payload})
            if self.on_event:
                self.on_event(name, payload)

        # Исключительная блокировка: GPU-задания идут по одному и ждут чужую очередь.
        with self.coordinator.image_work(on_wait=self.on_wait, cancel=self.cancel):
            if self.on_generation:
                self.on_generation()
            data, clip, graph = self.provider.generate_clip(
                scene.prompt, scene.negative, options, self.cancel, emit,
                **({"reference": self.reference} if self.reference is not None else {}),
            )
        target.write_bytes(data)
        self.graphs.mkdir(parents=True, exist_ok=True)
        (self.graphs / f"сцена-{index}-граф.json").write_text(
            json.dumps(graph, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
        return {"источник": "wan", "синтетический": False, "prompt_id": clip.prompt_id,
                "seed": clip.seed, "разрешение": f"{clip.width}x{clip.height}",
                "кадров": clip.frames, "fps": clip.fps, "шагов": clip.steps,
                "файл ComfyUI": clip.filename, "события": events}


# ---------------------------------------------------------------- исполнитель


class Pipeline:
    """Последовательный прогон пакета с изоляцией отказов и манифестами."""

    def __init__(self, spec: BatchSpec, *, clips: ClipSource, worker: SpeechWorker,
                 probe: MediaProbe | None = None, clock=time.monotonic, on_stage=None, is_cancelled=lambda: False):
        self.spec = spec
        self.clips = clips
        self.worker = worker
        self.probe = probe or MediaProbe(spec.tools.ffprobe)
        self.clock = clock
        self.root = Path(spec.root).expanduser().resolve()
        self.on_stage = on_stage or (lambda *_: None)
        self.is_cancelled = is_cancelled

    def run(self, *, resume: bool = False) -> BatchResult:
        self.root.mkdir(parents=True, exist_ok=True)
        if self.worker.staging is None:
            self.worker.staging = self.root
        results = []
        try:
            for job in self.spec.jobs:
                results.append(self.run_job(job, resume=resume))
        finally:
            self.worker.close()
        batch = BatchResult(root=str(self.root), jobs=results)
        report = self.root / REPORT
        report.write_text(
            json.dumps({"сводка": batch.summary(),
                        "задания": [_job_row(job) for job in results]},
                       ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        batch.report = str(report)
        return batch

    def run_job(self, job: JobSpec, *, resume: bool) -> JobResult:
        work = self.root / job.output
        stages: list[Stage] = []
        fingerprint = digest(job.model_dump())
        reused = self.reuse(job, work, fingerprint) if resume else None
        if reused is not None:
            return reused
        try:
            deadline = self.clock() + job.timeout_s
            (work / INPUTS).mkdir(parents=True, exist_ok=True)
            (work / EXPORT).mkdir(parents=True, exist_ok=True)
            if job.max_motion_frames is not None:
                self.on_stage("tts", None)
                wav, speech = self.stage_speech(job, work, stages, deadline)
                try:
                    speech["seconds"] = wav_seconds(work / wav)
                except (EOFError, wave.Error) as error:
                    raise PipelineError("Провайдер озвучки записал некорректный WAV.") from error
                frames = fit_voice_frames(job.wan, speech["seconds"], job.max_motion_frames)
                job = job.model_copy(update={"wan": job.wan.model_copy(update={"frames": frames})})
            self.on_stage("wan", None)
            clips, clip_rows = self.stage_clips(job, work, stages, deadline)
            if job.max_motion_frames is None:
                self.on_stage("tts", None)
                wav, speech = self.stage_speech(job, work, stages, deadline)
            elif sum(float(clip["длительность"]) for clip in clip_rows) + 0.001 < speech["seconds"]:
                raise PipelineError("Исходный клип Wan короче WAV по данным FFprobe.")
            self.on_stage("asr", None)
            srt, recognition = self.stage_recognition(job, work, stages, deadline)
            self.on_stage("assembly", 0)
            result, assembly = self.stage_assembly(job, work, clips, wav, srt, stages, deadline)
        except (PipelineError, VideoAssemblyError, TimeoutError, OSError, ValueError,
                RuntimeError, LookupError) as error:
            failure = JobResult(id=job.id, status="failed", stages=stages,
                                error=f"{type(error).__name__}: {error}",
                                synthetic=self.clips.synthetic)
            self.write_manifest(job, work, failure, fingerprint, {})
            failure.manifest = str(work / MANIFEST)
            return failure
        done = JobResult(id=job.id, status="done", output=str(work / EXPORT / "ролик.mp4"),
                         stages=stages, synthetic=self.clips.synthetic)
        self.write_manifest(job, work, done, fingerprint, {
            "клипы": clip_rows, "озвучка": speech, "распознавание": recognition,
            "сборка": assembly, "ffprobe": result.ffprobe,
        })
        done.manifest = str(work / MANIFEST)
        return done

    # ---------- этапы ----------

    def stage_clips(self, job, work: Path, stages: list[Stage], deadline: float):
        start = self.clock()
        names, rows = [], []
        for index, scene in enumerate(job.scenes, start=1):
            self.check(deadline, "подготовка клипов")
            name = f"{INPUTS}/сцена {index}.mp4"
            target = work / name
            row = self.clips.produce(job, scene, index, target)
            # Клип проверяется до передачи в сборщик.
            report = self.probe.probe(target)
            video = next(stream for stream in report["streams"] if stream["codec_type"] == "video")
            row |= {"ширина": video.get("width"), "высота": video.get("height"),
                    "длительность": video.get("duration") or report["format"].get("duration")}
            if job.max_motion_frames is not None:
                count = str(video.get("nb_frames", ""))
                if count.isdigit():
                    row["кадров"] = int(count)
                try:
                    row["fps"] = float(Fraction(video["avg_frame_rate"]))
                except (KeyError, ValueError, ZeroDivisionError) as error:
                    raise PipelineError("FFprobe не подтвердил FPS исходного клипа Wan.") from error
            names.append(name)
            rows.append(row)
        stages.append(Stage("клипы", self.clock() - start))
        return names, rows

    def stage_speech(self, job, work: Path, stages: list[Stage], deadline: float):
        self.check(deadline, "озвучка")
        start = self.clock()
        name = f"{INPUTS}/голос.wav"
        answer = self.worker.ask({
            "command": "tts", "text": job.text, "voice": job.voice,
            "language": job.speech_language, "output": self.worker.path(work / name),
        })
        self.require(work / name, "озвучка")
        stages.append(Stage("озвучка", self.clock() - start))
        return name, {key: answer[key] for key in ("seconds", "chunks", "load_s", "synthesis_s")}

    def stage_recognition(self, job, work: Path, stages: list[Stage], deadline: float):
        self.check(deadline, "распознавание")
        start = self.clock()
        name = f"{INPUTS}/субтитры.srt"
        # FFmpeg есть у пайплайна, а не у процесса моделей: он может работать
        # чужим интерпретатором на другой платформе.
        decoded = work / INPUTS / "голос-16к.wav"
        self.decode(work / INPUTS / "голос.wav", decoded)
        answer = self.worker.ask({
            "command": "asr", "wav": self.worker.path(decoded),
            "output": self.worker.path(work / name), "model": self.spec.asr_model,
            "language": job.language,
            **({"text": job.text} if job.max_motion_frames is not None else {}),
        })
        self.require(work / name, "распознавание")
        stages.append(Stage("распознавание", self.clock() - start))
        return name, {key: answer.get(key) for key in
                      ("segments", "language", "wav_seconds", "covered_seconds",
                       "load_s", "recognition_s", "pyav_conflict")}

    def stage_assembly(self, job, work: Path, clips, wav: str, srt: str,
                       stages: list[Stage], deadline: float):
        remaining = deadline - self.clock()
        if remaining <= 0:
            raise TimeoutError("Задание не уложилось в timeout_s до сборки")
        start = self.clock()
        progress: list[float] = []

        def update(value):
            progress.append(value)
            self.on_stage("assembly", value)

        result = assemble_video(
            work, clips, wav, srt, f"{EXPORT}/ролик.mp4",
            export=VideoExport(**self.spec.export.model_dump(), fit_voice=job.max_motion_frames is not None),
            ffmpeg=self.spec.tools.ffmpeg, ffprobe=self.spec.tools.ffprobe,
            timeout=remaining, on_progress=update, is_cancelled=self.is_cancelled,
        )
        elapsed = self.clock() - start
        stages.append(Stage("сборка", elapsed))
        (work / EXPORT / "ffprobe.json").write_text(
            json.dumps(result.ffprobe, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
        return result, {"секунд": round(elapsed, 2), "прогресс": len(progress),
                        "файл": result.output}

    # ---------- служебное ----------

    def check(self, deadline: float, stage: str) -> None:
        if self.is_cancelled():
            raise PipelineError("Задание остановлено")
        if self.clock() >= deadline:
            raise TimeoutError(f"Задание не уложилось в timeout_s на этапе «{stage}»")

    def decode(self, source: Path, target: Path) -> None:
        """Подготовить моно-WAV 16 кГц для распознавания (обход несовместимого PyAV)."""
        result = subprocess.run(
            [self.spec.tools.ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(source),
             "-ac", "1", "-ar", "16000", "-f", "wav", str(target)],
            check=False, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=300,
        )
        if result.returncode:
            raise PipelineError(f"FFmpeg не подготовил звук для ASR: {result.stderr.strip()[:300]}")

    @staticmethod
    def require(path: Path, stage: str) -> None:
        """Этап считается пройденным, только если файл действительно появился."""
        if not path.is_file() or not path.stat().st_size:
            raise PipelineError(f"Этап «{stage}» не создал файл {path.name}")

    def reuse(self, job, work: Path, fingerprint: str) -> JobResult | None:
        """Продолжить с подтверждённого результата, если входы не менялись."""
        manifest = work / MANIFEST
        video = work / EXPORT / "ролик.mp4"
        if not manifest.is_file() or not video.is_file():
            return None
        try:
            saved = json.loads(manifest.read_text(encoding="utf-8"))
        except ValueError:
            return None
        if saved.get("отпечаток входов") != fingerprint or saved.get("статус") != "done":
            return None
        try:
            self.probe.probe(video)
        except PipelineError:
            return None
        return JobResult(id=job.id, status="done", output=str(video), reused=True,
                         synthetic=bool(saved.get("синтетические клипы", True)),
                         manifest=str(manifest))

    def write_manifest(self, job, work: Path, result: JobResult, fingerprint: str,
                       payload: dict) -> None:
        work.mkdir(parents=True, exist_ok=True)
        (work / MANIFEST).write_text(json.dumps({
            "задание": job.model_dump(),
            "отпечаток входов": fingerprint,
            "статус": result.status,
            "ошибка": result.error,
            "синтетические клипы": result.synthetic,
            "этапы": [{"этап": stage.name, "секунд": round(stage.seconds, 2)}
                      for stage in result.stages],
            "секунд всего": round(result.seconds, 2),
            **payload,
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _job_row(job: JobResult) -> dict:
    return {"id": job.id, "статус": job.status, "ошибка": job.error,
            "повторно использовано": job.reused, "синтетические клипы": job.synthetic,
            "результат": job.output, "манифест": job.manifest,
            "секунд": round(job.seconds, 2),
            "этапы": [{"этап": stage.name, "секунд": round(stage.seconds, 2)}
                      for stage in job.stages]}


def build_pipeline(spec: BatchSpec, cfg, *, base: Path, transport=None) -> Pipeline:
    """Собрать исполнитель под конфигурацию пакета: фикстуры или настоящий Wan."""
    worker = SpeechWorker(spec.tools, Path(spec.root).expanduser().resolve())
    if spec.source == "fixtures":
        clips: ClipSource = FixtureClips(base)
    else:
        data_dir = Path(spec.tools.data_dir or
                        os.environ.get("AGENTOS_DATA", "~/.local/share/agentos")).expanduser()
        clips = WanClips(
            WanVideoProvider(cfg.comfyui, transport=transport),
            GpuCoordinator(data_dir, cfg.ollama.base_url),
            Path(spec.root).expanduser().resolve() / "графы",
        )
    return Pipeline(spec, clips=clips, worker=worker)


def run_batch(path: str | os.PathLike, cfg, *, resume: bool = False, transport=None) -> BatchResult:
    """Прочитать конфигурацию, проверить её и выполнить задания последовательно."""
    spec = load_batch(path)
    pipeline = build_pipeline(spec, cfg, base=Path(path).expanduser().resolve().parent,
                              transport=transport)
    return pipeline.run(resume=resume)


def random_seed() -> int:
    return secrets.randbelow(2**53)
