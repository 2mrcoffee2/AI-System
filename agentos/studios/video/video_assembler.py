"""Независимая CPU-сборка вертикального ролика в рабочей папке задачи."""

from __future__ import annotations

import json
import math
import os
import shutil
import stat
import subprocess
import time
from collections.abc import Callable, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory, TemporaryFile
from typing import BinaryIO

from ...core.paths import ProjectPathError, reject_redirects
from ...tools.base import ToolError
from ...tools.workspace import Workspace

_WIDTH, _HEIGHT = 1080, 1920
_RENDERED = "result.mp4"
_SUBTITLES = "subtitles.ass"
_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


class VideoAssemblyError(RuntimeError):
    """Сборка завершилась ошибкой до публикации MP4."""


class VideoAssemblyTimeout(VideoAssemblyError):
    """Истекло общее время сборки."""


class VideoAssemblyCancelled(VideoAssemblyError):
    """Запрошена отмена сборки."""


@dataclass(frozen=True)
class VideoExport:
    """Параметры кодирования H.264 и AAC."""

    fps: int = 30
    crf: int = 20
    audio_bitrate_kbps: int = 192
    fit_voice: bool = False
    deband: bool = False


@dataclass(frozen=True)
class VideoAssemblyResult:
    """Путь относительно рабочей папки и JSON-отчёт FFprobe."""

    output: str
    ffprobe: dict


@contextmanager
def _directory(root_fd: int, parts: Sequence[str]):
    """Закрепить каталог, открывая каждый компонент без перехода по ссылкам."""
    fd = os.dup(root_fd)
    try:
        for part in parts:
            child = os.open(part, _DIRECTORY_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _media_path(workspace: Workspace, name: str, extension: str) -> Path:
    if not isinstance(name, str) or any(ord(char) < 32 for char in name):
        raise VideoAssemblyError("Имя медиафайла содержит недопустимые символы")
    workspace.resolve(name)
    path = Path(name)
    if path.suffix.lower() != extension:
        raise VideoAssemblyError(f"Ожидается файл {extension}: {name}")
    return path


def _open_input(root_fd: int, path: Path) -> BinaryIO:
    with _directory(root_fd, path.parts[:-1]) as parent:
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        fd = os.open(path.name, flags, dir_fd=parent)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or not info.st_size:
        os.close(fd)
        raise VideoAssemblyError(f"Нужен непустой обычный файл: {path}")
    return os.fdopen(fd, "rb")


def _binary(name: str, override: str | Path | None) -> str:
    executable = shutil.which(os.fspath(override) if override is not None else name)
    if not executable:
        raise VideoAssemblyError(f"Не найден {name}: укажите путь к исполняемому файлу")
    return os.path.abspath(executable)


def _input_args(demuxer: str, source: str) -> list[str]:
    args = ["-protocol_whitelist", "file", "-f", demuxer]
    if demuxer == "mov":
        args += ["-enable_drefs", "0"]
    return [*args, "-i", source]


def _render_args(
    clips: Sequence[str], wav: str, seconds: float, export: VideoExport,
) -> list[str]:
    args = ["-progress", "pipe:1", "-filter_complex_threads", "2"]
    filters = []
    resize = (
        f"scale={_WIDTH}:{_HEIGHT}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos,"
        f"pad={_WIDTH}:{_HEIGHT}:(ow-iw)/2:(oh-ih)/2"
        if export.fit_voice else
        f"scale=w='max({_WIDTH},ceil({_HEIGHT}*dar/2)*2)':"
        f"h='max({_HEIGHT},ceil({_WIDTH}/dar/2)*2)',crop={_WIDTH}:{_HEIGHT}"
    )
    deband = ",gradfun=strength=1.2:radius=16" if export.deband else ""
    for index, clip in enumerate(clips):
        args += ["-threads", "2", *_input_args("mov", clip)]
        filters.append(
            f"[{index}:V:0]setpts=PTS-STARTPTS,fps={export.fps}:eof_action=pass,"
            f"{resize}{deband},setsar=1,format=yuv420p[clip{index}]"
        )
    labels = "".join(f"[clip{index}]" for index in range(len(clips)))
    captions = (
        f"subtitles={_SUBTITLES}:force_style='FontName=DejaVu Sans,FontSize=12,"
        "Outline=2,Alignment=2,MarginV=36,MarginL=12,MarginR=12'"
        if export.fit_voice else f"tpad=stop_mode=clone:stop=-1,ass={_SUBTITLES}"
    )
    filters.append(
        f"{labels}concat=n={len(clips)}:v=1:a=0,"
        f"settb=1/{export.fps},setpts=N,{captions}[video]"
    )
    filters.append(f"[{len(clips)}:a:0]asetpts=PTS-STARTPTS[audio]")
    return [
        *args, *_input_args("wav", wav), "-filter_complex", ";".join(filters),
        "-map", "[video]", "-map", "[audio]", "-map_metadata", "-1", "-map_chapters", "-1",
        "-t", f"{seconds:.6f}", "-r", str(export.fps),
        "-c:v", "libx264", "-threads:v", "2", "-preset", "fast", "-crf", str(export.crf),
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "48000", "-ac", "2",
        "-b:a", f"{export.audio_bitrate_kbps}k", "-movflags", "+faststart", "-f", "mp4", _RENDERED,
    ]


class _Processes:
    def __init__(self, cwd: str, deadline: float, cancelled: Callable[[], bool]):
        self.cwd = cwd
        self.deadline = deadline
        self.cancelled = cancelled

    def check(self) -> float:
        if self.cancelled():
            raise VideoAssemblyCancelled("Сборка видео отменена")
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise VideoAssemblyTimeout("Истекло время сборки видео")
        return remaining

    def run(
        self, args: list[str], stage: str, *, fds: tuple[int, ...],
        progress: Callable[[float], None] | None = None, duration: float = 0,
    ) -> str:
        self.check()
        with (TemporaryFile(dir=self.cwd) as stdout, TemporaryFile(dir=self.cwd) as stderr,
              subprocess.Popen(
                  args, cwd=self.cwd, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                  shell=False, pass_fds=fds,
              ) as process):
            try:
                position = 0
                while process.returncode is None:
                    try:
                        process.wait(timeout=min(0.1, self.check()))
                    except subprocess.TimeoutExpired:
                        pass
                    if progress is not None:
                        position = self._progress(stdout, position, progress, duration)
                self.check()
                if process.returncode:
                    stderr.seek(max(0, stderr.seek(0, os.SEEK_END) - 4096))
                    detail = stderr.read().decode("utf-8", errors="replace").strip()
                    raise VideoAssemblyError(f"{stage} (код {process.returncode}): {detail or 'нет диагностики'}")
                stdout.seek(0)
                return stdout.read().decode("utf-8", errors="replace") if progress is None else ""
            finally:
                if process.returncode is None:
                    process.kill()
                    process.wait()

    @staticmethod
    def _progress(
        stdout: BinaryIO, position: int, progress: Callable[[float], None], duration: float,
    ) -> int:
        complete, newline, _ = os.pread(stdout.fileno(), 65536, position).rpartition(b"\n")
        if not newline:
            return position
        for line in reversed(complete.splitlines()):
            key, _, value = line.partition(b"=")
            if key == b"out_time_us" and value.lstrip(b"-").isdigit():
                progress(min(0.99, max(0.0, int(value) / 1_000_000 / duration)))
                break
        return position + len(complete) + 1


def _probe(
    processes: _Processes, executable: str, source: str, demuxer: str, *, fds: tuple[int, ...] = (),
) -> dict:
    raw = processes.run(
        [executable, "-v", "error", *_input_args(demuxer, source),
         "-show_streams", "-show_format", "-of", "json"],
        "Ошибка FFprobe", fds=fds,
    )
    try:
        report = json.loads(raw)
        if not isinstance(report["streams"], list) or not isinstance(report["format"], dict):
            raise TypeError
    except (ValueError, KeyError, TypeError) as error:
        raise VideoAssemblyError("FFprobe вернул неполный или некорректный JSON") from error
    return report


def _duration(metadata: dict) -> float:
    seconds = float(metadata["duration"])
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError
    return seconds


def _wav_duration(report: dict) -> float:
    try:
        audio = next(stream for stream in report["streams"] if stream["codec_type"] == "audio")
        seconds = _duration(audio if "duration" in audio else report["format"])
        if seconds < 0.5 / 48000:
            raise ValueError
        return seconds
    except (StopIteration, KeyError, TypeError, ValueError) as error:
        raise VideoAssemblyError("WAV не содержит аудиодорожку с корректной длительностью") from error


def _verify(report: dict, seconds: float, export: VideoExport) -> None:
    try:
        video, audio = report["streams"]
        fps, denominator = map(int, video["avg_frame_rate"].split("/"))
        tolerance = 1 / export.fps + 0.025
        if (
            video["codec_type"] != "video" or video["codec_name"] != "h264"
            or (video["width"], video["height"]) != (_WIDTH, _HEIGHT)
            or video["sample_aspect_ratio"] != "1:1" or video["pix_fmt"] != "yuv420p"
            or denominator <= 0 or fps != export.fps * denominator
            or audio["codec_type"] != "audio" or audio["codec_name"] != "aac"
            or int(audio["sample_rate"]) != 48000 or audio["channels"] != 2
            or "mp4" not in report["format"]["format_name"].split(",")
            or any(abs(_duration(stream) - seconds) > tolerance
                   for stream in (video, audio, report["format"]))
        ):
            raise ValueError
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise VideoAssemblyError("FFprobe: результат не соответствует профилю MP4 1080×1920 или длительности WAV") from error


def assemble_video(
    workspace_root: str | Path, clips: Sequence[str], wav: str, srt: str, output: str, *,
    export: VideoExport | None = None, ffmpeg: str | Path | None = None,
    ffprobe: str | Path | None = None, timeout: float = 300,
    on_progress: Callable[[float], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> VideoAssemblyResult:
    """Собрать и проверить MP4, затем атомарно опубликовать его в существующем каталоге."""
    if export is None:
        export = VideoExport()
    if not clips or isinstance(clips, str):
        raise VideoAssemblyError("Нужен непустой список MP4")
    if (type(export.fps) is not int or not 1 <= export.fps <= 60
            or type(export.crf) is not int or not 0 <= export.crf <= 51
            or type(export.audio_bitrate_kbps) is not int or not 32 <= export.audio_bitrate_kbps <= 320
            or not math.isfinite(timeout) or timeout <= 0):
        raise VideoAssemblyError("Недопустимые параметры экспорта или таймаут")
    deadline = time.monotonic() + timeout
    try:
        root = Path(workspace_root).absolute()
        reject_redirects(root)
        if not root.is_dir():
            raise VideoAssemblyError("Рабочая папка задачи должна существовать")
        workspace = Workspace(root, create=False)
        clip_paths = [_media_path(workspace, name, ".mp4") for name in clips]
        wav_path = _media_path(workspace, wav, ".wav")
        srt_path = _media_path(workspace, srt, ".srt")
        destination = _media_path(workspace, output, ".mp4")
        if destination in clip_paths:
            raise VideoAssemblyError("Результат не может совпадать с исходным клипом")
        with (ExitStack() as stack,
              _directory_root(root) as root_fd,
              _directory(root_fd, destination.parts[:-1]) as parent):
            sources = [stack.enter_context(_open_input(root_fd, path)).fileno()
                       for path in (*clip_paths, wav_path, srt_path)]
            _check_destination(parent, destination.name)
            ffmpeg_bin, ffprobe_bin = _binary("ffmpeg", ffmpeg), _binary("ffprobe", ffprobe)
            with (TemporaryDirectory(dir=f"/proc/self/fd/{parent}", prefix=".video-",
                                     ignore_cleanup_errors=True) as temporary,
                  _directory(parent, [Path(temporary).name]) as temp_fd):
                return _assemble(
                    _Processes(f"/proc/self/fd/{temp_fd}", deadline, is_cancelled or (lambda: False)),
                    ffmpeg_bin, ffprobe_bin, sources, export, on_progress,
                    temp_fd, parent, destination,
                )
    except (ToolError, ProjectPathError, OSError) as error:
        raise VideoAssemblyError(f"Сборка видео: {error}") from error


@contextmanager
def _directory_root(root: Path):
    fd = os.open(root.anchor, _DIRECTORY_FLAGS)
    try:
        with _directory(fd, root.parts[1:]) as directory:
            yield directory
    finally:
        os.close(fd)


def _check_destination(parent: int, name: str) -> None:
    try:
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return
    if not stat.S_ISREG(info.st_mode):
        raise VideoAssemblyError("Имя результата занято: нужен обычный MP4-файл")


def _assemble(
    processes: _Processes, ffmpeg: str, ffprobe: str, sources: list[int], export: VideoExport,
    on_progress: Callable[[float], None] | None, temp_fd: int, parent: int, destination: Path,
) -> VideoAssemblyResult:
    last_progress = -1.0

    def emit(value: float) -> None:
        nonlocal last_progress
        if on_progress is not None and value > last_progress:
            on_progress(value)
            last_progress = value

    processes.check()
    emit(0)
    *clip_fds, wav_fd, srt_fd = sources
    *clips, wav, srt = (f"/proc/self/fd/{fd}" for fd in sources)
    seconds = _wav_duration(_probe(processes, ffprobe, wav, "wav", fds=(wav_fd,)))
    ffmpeg_base = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-xerror"]
    processes.run(
        [*ffmpeg_base, *_input_args("srt", srt), "-map", "0:s:0", "-c:s", "ass",
         "-abort_on", "empty_output", "-f", "ass", _SUBTITLES],
        "Ошибка подготовки субтитров FFmpeg", fds=(srt_fd,),
    )
    processes.run(
        [*ffmpeg_base, *_render_args(clips, wav, seconds, export)],
        "Ошибка сборки FFmpeg", fds=(*clip_fds, wav_fd), progress=emit, duration=seconds,
    )
    report = _probe(processes, ffprobe, _RENDERED, "mov")
    _verify(report, seconds, export)
    report["format"]["filename"] = destination.as_posix()
    with _open_input(temp_fd, Path(_RENDERED)) as result:
        os.fsync(result.fileno())
    _check_destination(parent, destination.name)
    emit(1)
    processes.check()
    os.replace(_RENDERED, destination.name, src_dir_fd=temp_fd, dst_dir_fd=parent)
    return VideoAssemblyResult(destination.as_posix(), report)
