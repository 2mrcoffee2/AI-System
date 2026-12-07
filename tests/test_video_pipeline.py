"""Пилотный исполнитель видеозаданий: вход, изоляция отказов, манифесты, отчёт.

Тесты не вызывают настоящие ComfyUI, Kokoro, faster-whisper и FFmpeg:
клипы, процесс озвучки, FFprobe и сборщик заменены скриптованными объектами.
"""

import json
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from agentos.studios.video import video_pipeline as pipeline
from agentos.studios.video.video_assembler import VideoAssemblyResult
from agentos.studios.video.video_pipeline import (
    BatchSpec,
    JobSpec,
    MediaProbe,
    Pipeline,
    PipelineError,
    SpeechWorker,
    ToolsSpec,
    build_pipeline,
    load_batch,
    to_windows_path,
)
from agentos.studios.video.video_worker import (
    Worker,
    authored_captions,
    pyav_conflict,
    timestamp,
)

PROBE = {"streams": [{"codec_type": "video", "width": 704, "height": 1280},
                     {"codec_type": "audio"}],
         "format": {"duration": "5.042", "format_name": "mov,mp4,m4a,3gp,3g2,mj2"}}


def batch_data(root: Path, count: int = 3, **overrides) -> dict:
    jobs = [{"id": f"job-{index}", "text": f"Pilot text {index}.",
             "output": f"ролик-{index}",
             "scenes": [{"prompt": f"scene {index}", "clip": f"клип {index}.mp4"}]}
            for index in range(1, count + 1)]
    return {"root": str(root), "source": "fixtures", "jobs": jobs, **overrides}


class FakeProbe(MediaProbe):
    def __init__(self):
        super().__init__("ffprobe")
        self.seen: list[str] = []

    def probe(self, path: Path) -> dict:
        self.seen.append(path.name)
        if not path.is_file() or not path.stat().st_size:
            raise PipelineError(f"FFprobe не прочитал {path.name}")
        return PROBE


class FakeWorker(SpeechWorker):
    """Скриптованный процесс: считает запуски, чтобы подтвердить переиспользование."""

    def __init__(self, fail_on: str = ""):
        super().__init__(ToolsSpec(worker_python="/нет/python"))
        self.starts = 0
        self.running = False
        self.requests: list[dict] = []
        self.fail_on = fail_on
        self.closed = 0

    def start(self) -> None:
        if not self.running:
            self.running = True
            self.starts += 1

    def path(self, path: Path) -> str:
        return str(path)

    def ask(self, request: dict) -> dict:
        self.start()
        self.requests.append(request)
        if self.fail_on and request["command"] == self.fail_on:
            raise PipelineError("скриптованный отказ процесса озвучки")
        if request["command"] == "tts":
            Path(request["output"]).write_bytes(b"RIFFfake")
            return {"ok": True, "seconds": 13.4, "chunks": 1, "load_s": 1.0, "synthesis_s": 2.0}
        Path(request["output"]).write_text("1\n00:00:00,000 --> 00:00:01,000\nhi\n", encoding="utf-8")
        return {"ok": True, "segments": [{"index": 1, "start": 0.0, "end": 1.0, "text": "hi"}],
                "language": "en", "wav_seconds": 13.4, "covered_seconds": 1.0,
                "load_s": 0.5, "recognition_s": 0.4, "pyav_conflict": "av.open() без metadata_errors"}

    def close(self) -> None:
        self.running = False
        self.closed += 1


class FakeClips(pipeline.ClipSource):
    synthetic = True

    def __init__(self, missing: str = ""):
        self.missing = missing

    def produce(self, job, scene, index, target: Path) -> dict:
        if job.id == self.missing:
            raise PipelineError(f"Фикстура сцены {index} не найдена: {scene.clip}")
        target.write_bytes(b"fake clip")
        return {"источник": "фикстура", "файл": scene.clip, "синтетический": True}


@pytest.fixture
def assembled(monkeypatch):
    """Подменить сборщик: создаёт MP4 и возвращает отчёт FFprobe."""
    calls = []

    def fake_assemble(root, clips, wav, srt, output, *, export, timeout, on_progress=None, **_):
        calls.append({"root": Path(root), "clips": list(clips), "wav": wav, "srt": srt,
                      "output": output, "timeout": timeout, "export": export})
        for value in (0.0, 0.5, 1.0):
            if on_progress:
                on_progress(value)
        target = Path(root) / output
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"mp4")
        return VideoAssemblyResult(output, {
            "streams": [{"codec_type": "video", "width": 1080, "height": 1920},
                        {"codec_type": "audio"}],
            "format": {"filename": output, "duration": "13.475"},
        })

    monkeypatch.setattr(pipeline, "assemble_video", fake_assemble)
    return calls


class FakePipeline(Pipeline):
    """Пайплайн без настоящего FFmpeg: подготовка звука для ASR заменена."""

    decodes: list[Path]

    def decode(self, source: Path, target: Path) -> None:
        self.decodes = [*getattr(self, "decodes", []), source]
        if not source.is_file():
            raise PipelineError("FFmpeg не подготовил звук для ASR: нет исходника")
        target.write_bytes(b"RIFF16k")


def make(spec: BatchSpec, clips=None, worker=None, probe=None, **kwargs) -> FakePipeline:
    return FakePipeline(spec, clips=clips or FakeClips(), worker=worker or FakeWorker(),
                        probe=probe or FakeProbe(), **kwargs)


def test_narration_limit_uses_real_wav_before_wan(tmp_path):
    class LongSpeech(FakeWorker):
        def ask(self, request):
            assert request["command"] == "tts"
            with wave.open(request["output"], "wb") as stream:
                stream.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
                stream.writeframes(b"\0\0" * 8000 * 4)
            return {"seconds": 1.0, "chunks": 1, "load_s": 0, "synthesis_s": 0}

    class NoWan(FakeClips):
        def produce(self, *_):
            pytest.fail("Wan must not run after a duration rejection")

    data = batch_data(tmp_path, count=1)
    data["jobs"][0].update(max_motion_frames=65, wan={"frames": 33})
    spec = BatchSpec.model_validate(data)
    stages = []
    result = make(spec, clips=NoWan(), worker=LongSpeech(),
                  on_stage=lambda name, _: stages.append(name)).run_job(spec.jobs[0], resume=False)
    assert stages == ["tts"]
    assert result.status == "failed" and "VoiceTooLong: Озвучка длится 4.00 с" in result.error
    assert pipeline.fit_voice_frames(spec.jobs[0].wan, 2.55, 65) == 65


def test_authored_captions_keep_original_russian_with_asr_timings():
    words = [SimpleNamespace(word=word, start=start, end=end) for word, start, end in (
        ("Её", .1, .25), ("ждёт", .25, .45), ("домой", .45, .95),
        ("в", 1.2, 1.27), ("семь", 1.3, 1.55), ("часов", 1.55, 1.91),
        ("зажгли", 1.94, 2.4), ("свет", 2.4, 2.72),
    )]
    cues = list(authored_captions("Ёж идёт домой. В 7 ч. зажгли свет.",
                                  [SimpleNamespace(words=words)], 2.7))
    assert len(cues) == 1
    start, end, text = cues[0]
    assert (start, end) == (.1, 2.7)
    assert text.split() == ["Ёж", "идёт", "домой.", "В", "7", "ч.", "зажгли", "свет."]
    assert all(len(line) <= 28 for line in text.splitlines())


# ---------------------------------------------------------------- вход


def test_load_batch_validates_and_reads(tmp_path):
    path = tmp_path / "задания.yaml"
    path.write_text(yaml.safe_dump(batch_data(tmp_path / "out"), allow_unicode=True),
                    encoding="utf-8")
    spec = load_batch(path)
    assert len(spec.jobs) == 3
    assert spec.jobs[0].wan.width == 704 and spec.jobs[0].wan.frames == 121
    assert spec.export.fps == 24


@pytest.mark.parametrize(("change", "message"), [
    ({"jobs": "too many"}, "at most 3"),
    ({"source": "fixtures"}, "нужен clip"),
    ({"ids": "same"}, "Идентификаторы заданий повторяются"),
    ({"outputs": "same"}, "Папки результата заданий повторяются"),
    ({"output": "/tmp/x"}, "относительным путём"),
    ({"output": r"..\x"}, "относительным путём"),
    ({"width": 700}, "multiple of 16"),
    ({"frames": 1000}, "less than or equal to 241"),
])
def test_invalid_batch_rejected(tmp_path, change, message):
    data = batch_data(tmp_path / "out")
    if change.get("jobs"):
        data["jobs"] = data["jobs"] + [dict(data["jobs"][0], id="job-4", output="ролик-4")]
    if change.get("source"):
        data["jobs"][0]["scenes"][0].pop("clip")
    if change.get("ids"):
        data["jobs"][1]["id"] = data["jobs"][0]["id"]
    if change.get("outputs"):
        data["jobs"][1]["output"] = data["jobs"][0]["output"]
    if "output" in change:
        data["jobs"][0]["output"] = change["output"]
    if "width" in change:
        data["jobs"][0]["wan"] = {"width": change["width"]}
    if "frames" in change:
        data["jobs"][0]["wan"] = {"frames": change["frames"]}
    with pytest.raises(ValueError, match=message):
        BatchSpec.model_validate(data)


def test_deband_export_flag_disabled_by_default(tmp_path, assembled):
    spec = BatchSpec.model_validate(batch_data(tmp_path / "out", count=1))
    make(spec).run()
    assert assembled[0]["export"].deband is False


def test_deband_export_flag_reaches_assembler(tmp_path, assembled):
    spec = BatchSpec.model_validate(batch_data(tmp_path / "out", count=1, export={"deband": True}))
    make(spec).run()
    assert assembled[0]["export"].deband is True


def test_windows_path_translation():
    assert to_windows_path(Path("/mnt/d/aipipe/video3/ролик.mp4")) == r"D:\aipipe\video3\ролик.mp4"
    with pytest.raises(ValueError, match="недоступен процессу Windows"):
        to_windows_path(Path("/home/mrc/ролик.mp4"))


# ---------------------------------------------------------------- прогон


def test_batch_runs_three_jobs_and_reuses_one_worker(tmp_path, assembled):
    spec = BatchSpec.model_validate(batch_data(tmp_path / "out"))
    worker, probe = FakeWorker(), FakeProbe()
    batch = make(spec, worker=worker, probe=probe).run()

    assert [job.status for job in batch.jobs] == ["done"] * 3
    assert worker.starts == 1, "процесс озвучки должен подниматься один раз на весь пакет"
    assert worker.closed == 1
    assert len(assembled) == 3
    # Клип проверяется FFprobe до передачи в сборщик.
    assert probe.seen == ["сцена 1.mp4"] * 3
    summary = batch.summary()
    assert summary["готово"] == 3 and summary["с ошибкой"] == 0
    assert summary["синтетические клипы"] == ["job-1", "job-2", "job-3"]
    assert summary["настоящий Wan"] == []
    assert summary["дольше всего"]["этап"] in {"клипы", "озвучка", "распознавание", "сборка"}
    assert json.loads(Path(batch.report).read_text(encoding="utf-8"))["сводка"] == summary


def test_manifest_records_inputs_stages_and_pyav_conflict(tmp_path, assembled):
    spec = BatchSpec.model_validate(batch_data(tmp_path / "out", count=1))
    batch = make(spec).run()
    manifest = json.loads(Path(batch.jobs[0].manifest).read_text(encoding="utf-8"))
    assert manifest["статус"] == "done"
    assert manifest["задание"]["text"] == "Pilot text 1."
    assert manifest["синтетические клипы"] is True
    assert [row["этап"] for row in manifest["этапы"]] == ["клипы", "озвучка", "распознавание", "сборка"]
    assert manifest["распознавание"]["pyav_conflict"]
    assert manifest["ffprobe"]["streams"][0]["width"] == 1080
    assert (Path(spec.root) / "ролик-1" / "экспорт" / "ffprobe.json").is_file()


def test_failed_job_keeps_the_others(tmp_path, assembled):
    spec = BatchSpec.model_validate(batch_data(tmp_path / "out"))
    batch = make(spec, clips=FakeClips(missing="job-2")).run()

    assert [job.status for job in batch.jobs] == ["done", "failed", "done"]
    failed = batch.jobs[1]
    assert "не найдена" in failed.error
    assert Path(failed.manifest).is_file()
    manifest = json.loads(Path(failed.manifest).read_text(encoding="utf-8"))
    assert manifest["статус"] == "failed" and manifest["ошибка"] == failed.error
    for index in (0, 2):
        assert Path(batch.jobs[index].output).is_file()
    summary = batch.summary()
    assert summary["готово"] == 2 and summary["с ошибкой"] == 1 and summary["открыто"] == 0


def test_speech_failure_is_isolated(tmp_path, assembled):
    spec = BatchSpec.model_validate(batch_data(tmp_path / "out", count=1))
    batch = make(spec, worker=FakeWorker(fail_on="asr")).run()
    assert batch.jobs[0].status == "failed"
    assert "скриптованный отказ" in batch.jobs[0].error
    assert [row["этап"] for row in
            json.loads(Path(batch.jobs[0].manifest).read_text(encoding="utf-8"))["этапы"]] \
        == ["клипы", "озвучка"]


def test_timeout_stops_job_before_assembly(tmp_path, assembled):
    data = batch_data(tmp_path / "out", count=1)
    data["jobs"][0]["timeout_s"] = 5
    spec = BatchSpec.model_validate(data)
    ticks = iter([0, 10, 20, 30, 40, 50])
    batch = make(spec, clock=lambda: next(ticks)).run()
    assert batch.jobs[0].status == "failed"
    assert "timeout_s" in batch.jobs[0].error
    assert assembled == []


# ---------------------------------------------------------------- продолжение


def test_resume_reuses_confirmed_result(tmp_path, assembled):
    spec = BatchSpec.model_validate(batch_data(tmp_path / "out", count=1))
    first = make(spec).run()
    assert first.jobs[0].reused is False
    second = make(spec).run(resume=True)
    assert second.jobs[0].status == "done" and second.jobs[0].reused is True
    assert len(assembled) == 1, "сборка не должна повторяться для подтверждённого результата"


def test_resume_rebuilds_when_inputs_changed(tmp_path, assembled):
    data = batch_data(tmp_path / "out", count=1)
    make(BatchSpec.model_validate(data)).run()
    data["jobs"][0]["text"] = "Другой текст озвучки."
    second = make(BatchSpec.model_validate(data)).run(resume=True)
    assert second.jobs[0].reused is False
    assert len(assembled) == 2


def test_resume_rebuilds_when_result_unreadable(tmp_path, assembled):
    spec = BatchSpec.model_validate(batch_data(tmp_path / "out", count=1))
    first = make(spec).run()
    Path(first.jobs[0].output).write_bytes(b"")
    second = make(spec).run(resume=True)
    assert second.jobs[0].reused is False


def test_build_pipeline_picks_fixtures(tmp_path):
    from agentos.core.config import Config

    cfg = Config.model_validate({"roles": {"fast": {"model": "x"}}})
    spec = BatchSpec.model_validate(batch_data(tmp_path / "out", count=1))
    runner = build_pipeline(spec, cfg, base=tmp_path)
    assert isinstance(runner.clips, pipeline.FixtureClips)
    assert runner.clips.synthetic is True


# ---------------------------------------------------------------- процесс озвучки


def test_worker_timestamp_and_ping():
    assert timestamp(0) == "00:00:00,000"
    assert timestamp(3.5) == "00:00:03,500"
    assert timestamp(3661.25) == "01:01:01,250"
    answer = Worker().handle({"command": "ping"})  # модели не загружаются
    assert answer["ok"] is True and "pyav_conflict" in answer


def test_worker_subprocess_keeps_utf8_and_clean_protocol(tmp_path):
    """Регрессия живого прогона: кириллица в путях и посторонний вывод в stdout.

    Процесс поднимается текущим интерпретатором, модели не загружаются.
    """
    import subprocess
    import sys

    script = Path(pipeline.__file__).with_name("video_worker.py")
    process = subprocess.Popen([sys.executable, "-I", str(script), "ffmpeg"],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
    try:
        process.stdin.write(json.dumps(
            {"command": "нет", "output": str(tmp_path / "папка" / "голос.wav")},
            ensure_ascii=False) + "\n")
        process.stdin.flush()
        answer = json.loads(process.stdout.readline())
        process.stdin.write(json.dumps({"command": "ping"}) + "\n")
        process.stdin.flush()
        second = json.loads(process.stdout.readline())
    finally:
        process.stdin.close()
        process.wait(timeout=30)
    assert answer["ok"] is False and "нет" in answer["error"]
    assert second["ok"] is True, "протокол не должен сбиваться после ошибки"


def test_worker_rejects_unknown_command():
    with pytest.raises(ValueError, match="Неизвестная команда"):
        Worker().handle({"command": "нет"})


def test_pyav_conflict_detection():
    """Проверка не падает независимо от того, установлен PyAV или нет."""
    assert isinstance(pyav_conflict(), str)


def test_speech_worker_requires_configuration():
    worker = SpeechWorker(ToolsSpec())
    assert worker.available() is False
    with pytest.raises(PipelineError, match="tools.worker_python"):
        worker.ask({"command": "ping"})


def test_worker_script_staged_for_windows_interpreter(tmp_path, monkeypatch):
    """Регрессия: интерпретатор Windows не читает каталоги WSL (живой прогон 27.11.2026)."""
    staging = tmp_path / "mnt" / "d" / "пакет"
    staging.mkdir(parents=True)
    monkeypatch.setattr(pipeline, "to_windows_path",
                        lambda path: "D:\\" + path.name)
    worker = SpeechWorker(ToolsSpec(worker_python="python.exe", worker_kind="windows"), staging)
    assert worker.script() == "D:\\video_worker.py"
    staged = staging / ".worker" / "video_worker.py"
    assert staged.is_file() and staged.read_text(encoding="utf-8").startswith('"""')


def test_protocol_desync_restarts_worker(tmp_path):
    """Регрессия: посторонняя строка в stdout рассинхронизировала процесс (живой прогон)."""

    class NoisyProcess:
        def __init__(self):
            self.stdin = self
            self.stdout = self
            self.killed = False

        def write(self, _value):
            return None

        def flush(self):
            return None

        def close(self):
            return None

        def readline(self):
            return "WARNING: Defaulting repo_id to hexgrad/Kokoro-82M\n"

        def wait(self, timeout=None):
            return 0

        def kill(self):
            self.killed = True

    worker = SpeechWorker(ToolsSpec(worker_python="python.exe"), tmp_path)
    worker.process = NoisyProcess()
    with pytest.raises(PipelineError, match="не по протоколу"):
        worker.ask({"command": "tts"})
    assert worker.process is None, "после рассинхронизации процесс поднимается заново"


def test_asr_decoding_runs_on_the_pipeline_side(tmp_path, assembled):
    """Процессу моделей FFmpeg не нужен: звук готовит пайплайн (живой прогон)."""
    spec = BatchSpec.model_validate(batch_data(tmp_path / "out", count=1))
    worker = FakeWorker()
    runner = make(spec, worker=worker)
    runner.run()
    assert runner.decodes == [Path(spec.root) / "ролик-1" / "входы" / "голос.wav"]
    asked = next(row for row in worker.requests if row["command"] == "asr")
    assert asked["wav"].endswith("голос-16к.wav")


def test_stage_requires_produced_file(tmp_path, assembled):
    class SilentWorker(FakeWorker):
        def ask(self, request):
            self.start()
            return {"ok": True, "seconds": 1.0, "chunks": 1, "load_s": 0.0, "synthesis_s": 0.0}

    spec = BatchSpec.model_validate(batch_data(tmp_path / "out", count=1))
    batch = make(spec, worker=SilentWorker()).run()
    assert batch.jobs[0].status == "failed"
    assert "не создал файл голос.wav" in batch.jobs[0].error


def test_worker_script_native_stays_in_package():
    worker = SpeechWorker(ToolsSpec(worker_python="python3"))
    assert worker.script().endswith("agentos/studios/video/video_worker.py")


def test_worker_script_without_staging_is_explained():
    worker = SpeechWorker(ToolsSpec(worker_python="python.exe", worker_kind="windows"))
    with pytest.raises(PipelineError, match="корень пакета на диске Windows"):
        worker.script()


def test_fixture_clips_reject_missing_file(tmp_path):
    source = pipeline.FixtureClips(tmp_path)
    job = JobSpec(id="job-1", text="t", output="o", scenes=[{"prompt": "p", "clip": "нет.mp4"}])
    with pytest.raises(PipelineError, match="не найдена"):
        source.produce(job, job.scenes[0], 1, tmp_path / "цель.mp4")
