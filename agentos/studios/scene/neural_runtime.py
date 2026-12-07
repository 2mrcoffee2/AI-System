"""Прерываемый исполнитель локального 3D-инференса и доводки."""

from __future__ import annotations

import json
import subprocess
import time
import uuid
from threading import Event

from ...tools.base import ToolError
from ...tools.sandbox import DockerExecutor, ExecResult


class RunControl:
    def __init__(self, seconds: float, cancel: Event | None = None):
        self.cancel = cancel or Event()
        self.deadline = time.monotonic() + seconds

    def remaining(self):
        return self.deadline - time.monotonic()

    def is_set(self):
        return self.cancel.is_set() or self.remaining() <= 0

    def wait(self, seconds):
        return self.cancel.wait(max(0, min(seconds, self.remaining()))) or self.is_set()

    def check(self):
        if self.cancel.is_set():
            raise InterruptedError("Нейро-генерация отменена.")
        if self.remaining() <= 0:
            raise TimeoutError("Истёк общий таймаут нейро-генерации.")


class NeuralDocker(DockerExecutor):
    """Собственный контейнер с поллингом отмены и закрытым сетевым интерфейсом."""

    def __init__(self, ws, image, sandbox, control, *, model_dir=None, progress=None):
        mounts = [(model_dir, "/models")] if model_dir is not None else None
        super().__init__(ws, image, sandbox.memory, sandbox.cpus, False, readonly_mounts=mounts)
        self.control = control
        self.gpu = model_dir is not None
        self.model_dir = model_dir
        self.progress = progress
        self.last_percent = 0

    def run(self, cmd, timeout_s=180):
        return self.execute(timeout_s, cmd=cmd)

    def execute(self, timeout_s, *, cmd="", executable=None):
        self.control.check()
        self.ws.assert_no_secrets()
        timeout = min(float(timeout_s), self.control.remaining())
        ends = time.monotonic() + timeout
        name = f"agentos-neural-{uuid.uuid4().hex[:12]}"
        argv = self.build_command(cmd, name, executable=executable)
        if self.gpu:
            argv[2:2] = ["--gpus", "device=0"]
        try:
            process = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       encoding="utf-8", errors="replace")
        except FileNotFoundError as error:
            raise ToolError("Docker недоступен для нейро-генерации.") from error
        try:
            while True:
                self.control.check()
                if time.monotonic() >= ends:
                    return ExecResult(-9, "", "", timed_out=True)
                try:
                    out, error = process.communicate(timeout=min(.25, max(.01, ends-time.monotonic())))
                    self.control.check()
                    self._raise_start_error(subprocess.CompletedProcess(argv, process.returncode, out, error))
                    return ExecResult(process.returncode, out, error)
                except subprocess.TimeoutExpired:
                    self.read_progress()
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
                subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False, timeout=10)

    def read_progress(self):
        if self.progress is None:
            return
        try:
            with self.ws.open_file("progress.json", "rb") as stream:
                payload = json.loads(stream.read(4097))
            value = payload.get("percent") if isinstance(payload, dict) else None
        except (OSError, ValueError, ToolError):
            return
        if type(value) is int and self.last_percent < value <= 100:
            self.last_percent = value
            self.progress(value)
