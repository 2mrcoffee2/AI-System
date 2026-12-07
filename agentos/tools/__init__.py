"""Слой инструментов Agent-OS."""

from __future__ import annotations

from pathlib import Path

from ..core.config import Config
from .base import Tool, ToolError, ToolRegistry, ToolResult
from .fs import register_fs_tools
from .gitsnap import Snapshots, register_git_tools
from .sandbox import DockerExecutor, Executor, LocalExecutor, register_shell_tools
from .workspace import Workspace

__all__ = [
    "DockerExecutor",
    "Executor",
    "LocalExecutor",
    "Snapshots",
    "Tool",
    "ToolError",
    "ToolRegistry",
    "ToolResult",
    "Workspace",
    "build_executor",
    "build_registry",
]


def build_executor(cfg: Config, ws: Workspace, *, warm: bool = False) -> Executor:
    """warm=True — тёплый контейнер задачи; владелец обязан вызвать close() по завершении."""
    sb = cfg.sandbox
    if sb.mode == "local":
        return LocalExecutor(ws)
    return DockerExecutor(ws, sb.image, sb.memory, sb.cpus, sb.allow_network, warm=warm and sb.warm)


def build_registry(cfg: Config, workdir: str | Path) -> tuple[ToolRegistry, Workspace, Snapshots]:
    """Собирает набор инструментов для одной задачи в папке workdir."""
    ws = Workspace(workdir)
    snaps = Snapshots(ws)
    reg = ToolRegistry(max_output_chars=cfg.sandbox.max_output_chars)
    register_fs_tools(reg, ws)
    register_shell_tools(reg, build_executor(cfg, ws), cfg.sandbox.default_timeout_s, cfg.sandbox.max_timeout_s)
    register_git_tools(reg, snaps)
    return reg, ws, snaps
