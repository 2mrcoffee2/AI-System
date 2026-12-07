import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentos.studios.video import video_assembler as video

_CLIPS = ["клипы/первый клип.mp4", "клипы/второй 'клип'.MP4"]
_WAV = "голос 1.wav"
_SRT = "русский текст.srt"
_OUTPUT = "экспорт/новый ролик.mp4"


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "рабочая папка"
    for name in (*_CLIPS, _WAV, _SRT, _OUTPUT):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(name.encode())
    return root


@pytest.fixture
def fake(monkeypatch):
    state = SimpleNamespace(
        calls=[], stopped=[], mode="ok", clock=10.0,
        probe={
            "streams": [
                {"codec_type": "video", "codec_name": "h264", "width": 1080, "height": 1920,
                 "sample_aspect_ratio": "1:1", "pix_fmt": "yuv420p", "avg_frame_rate": "24/1",
                 "duration": "1.250"},
                {"codec_type": "audio", "codec_name": "aac", "sample_rate": "48000",
                 "channels": 2, "duration": "1.250"},
            ],
            "format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2", "duration": "1.250"},
        },
    )
    monkeypatch.setattr(video, "time", SimpleNamespace(monotonic=lambda: state.clock))
    monkeypatch.setattr(video.shutil, "which", lambda executable: f"/mock/{executable}")

    class FakeProcess:
        def __init__(self, args, *, cwd, stdin, stdout, stderr, shell, pass_fds):
            assert shell is False and stdin == video.subprocess.DEVNULL
            inputs = [args[index + 1] for index, arg in enumerate(args) if arg == "-i"]
            expected_fds = tuple(int(name.rsplit("/", 1)[1]) for name in inputs
                                 if name.startswith("/proc/self/fd/"))
            assert pass_fds == expected_fds
            source_names = [os.pread(fd, 256, 0).decode() for fd in pass_fds]
            state.calls.append((args, source_names))
            self.stage = args[-1]
            self.progress_fd = stdout.fileno()
            self.returncode = None
            self.polls = 0
            self.code = 0
            work = Path(cwd)
            if args[0].endswith("probe"):
                if pass_fds:
                    data = {"streams": [{"codec_type": "audio", "duration": "1.25"}], "format": {}}
                    if state.mode == "bad_wav":
                        data["streams"][0]["duration"] = "nan"
                else:
                    assert (work / "result.mp4").is_file()
                    data = state.probe
                payload = b"not JSON" if state.mode == "bad_json" else json.dumps(data).encode()
                os.write(stdout.fileno(), payload)
            elif self.stage == "subtitles.ass":
                (work / self.stage).write_bytes(b"ass")
                if state.mode == "bad_srt":
                    self.code = 1
                    os.write(stderr.fileno(), "Неверный формат SRT".encode())
            else:
                assert (work / "subtitles.ass").is_file()
                (work / self.stage).write_bytes(b"new mp4")
                if state.mode == "failure":
                    self.code = 1
                    os.write(stderr.fileno(), "Ошибка декодирования".encode())

        def __enter__(self):
            return self

        def __exit__(self, *_):
            assert self.returncode is not None

        def wait(self, timeout=None):
            if self.returncode is not None:
                return self.returncode
            if self.stage == "result.mp4":
                self.polls += 1
                if self.polls == 1:
                    os.write(self.progress_fd, b"frame=1\nout_time_us=625000\nout_time")
                elif self.polls == 2:
                    os.write(self.progress_fd, b"_us=1000000\nprogress=continue\n")
                if self.polls <= 2 or state.mode == "hang":
                    state.clock += timeout
                    raise video.subprocess.TimeoutExpired("ffmpeg", timeout)
            self.returncode = self.code
            return self.returncode

        def kill(self):
            state.stopped.append(self.stage)
            self.returncode = -9

    monkeypatch.setattr(video.subprocess, "Popen", FakeProcess)
    return state


def _assemble(workspace, **overrides):
    options = {
        "clips": _CLIPS, "wav": _WAV, "srt": _SRT, "output": _OUTPUT,
        "export": video.VideoExport(fps=24, crf=23, audio_bitrate_kbps=128),
    }
    options.update(overrides)
    return video.assemble_video(workspace, **options)


def _assert_previous(workspace):
    assert (workspace / _OUTPUT).read_bytes() == _OUTPUT.encode()
    assert not list((workspace / _OUTPUT).parent.glob(".video-*"))


def test_build_command_and_publish_verified_video(workspace, fake):
    progress = []
    result = _assemble(workspace, ffmpeg="custom-ffmpeg", ffprobe=Path("custom-ffprobe"),
                       on_progress=progress.append)
    wav_probe, subtitle, render, final_probe = fake.calls
    assert wav_probe[0][0] == "/mock/custom-ffprobe"
    assert wav_probe[1] == [_WAV]
    assert subtitle[0][subtitle[0].index("-f") + 1] == "srt"
    assert subtitle[1] == [_SRT]
    args, source_names = render
    assert args[0] == "/mock/custom-ffmpeg"
    assert source_names == [*_CLIPS, _WAV]
    assert args.count("-enable_drefs") == 2
    assert args.count("-protocol_whitelist") == 3
    for option, value in {
        "-progress": "pipe:1", "-t": "1.250000", "-r": "24", "-crf": "23", "-b:a": "128k",
        "-c:v": "libx264", "-c:a": "aac",
    }.items():
        assert args[args.index(option) + 1] == value
    graph = args[args.index("-filter_complex") + 1]
    assert graph.count("crop=1080:1920,setsar=1") == 2
    assert "[clip0][clip1]concat=n=2:v=1:a=0" in graph
    assert "tpad=stop_mode=clone:stop=-1,ass=subtitles.ass" in graph
    assert "[2:a:0]asetpts=PTS-STARTPTS" in graph
    assert final_probe[0][final_probe[0].index("-i") + 1] == "result.mp4"
    assert progress == [0, 0.5, 0.8, 1]
    assert result.output == _OUTPUT
    assert result.ffprobe["format"]["filename"] == _OUTPUT
    assert (workspace / _OUTPUT).read_bytes() == b"new mp4"
    assert not list((workspace / _OUTPUT).parent.glob(".video-*"))


def test_deband_filter_disabled_by_default(workspace, fake):
    _assemble(workspace)
    _, _, render, _ = fake.calls
    args, _ = render
    graph = args[args.index("-filter_complex") + 1]
    assert "gradfun" not in graph


def test_deband_filter_added_when_enabled(workspace, fake):
    _assemble(workspace, export=video.VideoExport(fps=24, crf=23, audio_bitrate_kbps=128, deband=True))
    _, _, render, _ = fake.calls
    args, _ = render
    graph = args[args.index("-filter_complex") + 1]
    assert graph.count("gradfun=strength=1.2:radius=16") == 2


@pytest.mark.parametrize("binary", ["ffmpeg", "ffprobe"])
def test_missing_binary(workspace, fake, monkeypatch, binary):
    monkeypatch.setattr(video.shutil, "which", lambda name: None if name == binary else f"/mock/{name}")
    with pytest.raises(video.VideoAssemblyError, match=f"Не найден {binary}"):
        _assemble(workspace)
    assert fake.calls == []
    _assert_previous(workspace)


@pytest.mark.parametrize(("options", "message"), [
    ({"clips": []}, "непустой список"),
    ({"clips": ["missing.mp4"]}, "missing.mp4"),
    ({"clips": ["клип.txt"]}, "Ожидается файл"),
    ({"clips": [_OUTPUT]}, "совпадать"),
    ({"output": "missing/результат.mp4"}, "missing"),
    ({"srt": "субтитры\n.srt"}, "недопустимые символы"),
    ({"export": video.VideoExport(fps=0)}, "Недопустимые параметры"),
])
def test_invalid_input(workspace, fake, options, message):
    with pytest.raises(video.VideoAssemblyError, match=message):
        _assemble(workspace, **options)
    assert fake.calls == []
    _assert_previous(workspace)


@pytest.mark.security
@pytest.mark.parametrize("bad", ["../escape.mp4", "/tmp/escape.mp4", r"foo\bar.mp4",
                                  ".git/config.mp4", ".env.local/input.mp4", "ссылка.mp4"])
def test_rejects_unsafe_media_paths(workspace, fake, bad):
    (workspace / "ссылка.mp4").symlink_to(workspace / _CLIPS[0])
    with pytest.raises(video.VideoAssemblyError):
        _assemble(workspace, clips=[bad])
    assert fake.calls == []
    _assert_previous(workspace)


@pytest.mark.security
def test_rejects_symlink_output_directory(workspace, fake):
    (workspace / "ссылка").symlink_to(workspace / "экспорт", target_is_directory=True)
    with pytest.raises(video.VideoAssemblyError, match="Символические ссылки"):
        _assemble(workspace, output="ссылка/новый ролик.mp4")
    assert fake.calls == []
    _assert_previous(workspace)


def test_rejects_empty_media(workspace, fake):
    (workspace / _WAV).write_bytes(b"")
    with pytest.raises(video.VideoAssemblyError, match="непустой обычный файл"):
        _assemble(workspace)
    assert fake.calls == []
    _assert_previous(workspace)


@pytest.mark.parametrize(("mode", "message"), [
    ("failure", r"Ошибка сборки FFmpeg \(код 1\): Ошибка декодирования"),
    ("bad_json", "некорректный JSON"),
    ("bad_wav", "корректной длительностью"),
    ("bad_srt", "Ошибка подготовки субтитров FFmpeg.*Неверный формат SRT"),
])
def test_process_error_preserves_previous_video(workspace, fake, mode, message):
    fake.mode = mode
    with pytest.raises(video.VideoAssemblyError, match=message):
        _assemble(workspace)
    _assert_previous(workspace)


def test_bad_output_preserves_previous_video(workspace, fake):
    fake.probe["streams"][0]["width"] = 720
    with pytest.raises(video.VideoAssemblyError, match="результат не соответствует"):
        _assemble(workspace)
    _assert_previous(workspace)


def test_timeout_kills_and_reaps_child(workspace, fake):
    fake.mode = "hang"
    with pytest.raises(video.VideoAssemblyTimeout, match="Истекло время"):
        _assemble(workspace, timeout=0.25)
    assert fake.stopped == ["result.mp4"]
    _assert_previous(workspace)


def test_cancel_during_render_kills_and_reaps_child(workspace, fake):
    progress = []
    with pytest.raises(video.VideoAssemblyCancelled, match="отменена"):
        _assemble(workspace, on_progress=progress.append, is_cancelled=lambda: 0.5 in progress)
    assert fake.stopped == ["result.mp4"]
    _assert_previous(workspace)


def test_cancel_before_atomic_publication(workspace, fake):
    progress = []
    with pytest.raises(video.VideoAssemblyCancelled):
        _assemble(workspace, on_progress=progress.append, is_cancelled=lambda: 1 in progress)
    assert len(fake.calls) == 4
    assert fake.stopped == []
    _assert_previous(workspace)


@pytest.mark.security
def test_clip_swapped_after_validation_is_not_opened(workspace, fake, monkeypatch):
    resolve = video.Workspace.resolve

    def swap_after_resolve(self, rel, **kwargs):
        path = resolve(self, rel, **kwargs)
        if rel == _CLIPS[0]:
            path.unlink()
            path.symlink_to(workspace / _CLIPS[1])
        return path

    monkeypatch.setattr(video.Workspace, "resolve", swap_after_resolve)
    with pytest.raises(video.VideoAssemblyError):
        _assemble(workspace)
    assert fake.calls == []
    _assert_previous(workspace)
