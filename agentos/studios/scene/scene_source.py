"""Выдача только подтверждённого исходника OpenSCAD."""

import re
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

from ...core.sync_fs import SyncFiles, directory
from ...tools.base import ToolError
from ...tools.gitsnap import Snapshots
from ...tools.workspace import Workspace
from .scene_tools import openscad_command

SCAD_NAME = "model.scad"
SCAD_LIMIT = 32_000_000


def source_files(root: Path) -> SyncFiles:
    return SyncFiles(root, SCAD_LIMIT, lambda _: False)


def legacy_scad(run: Path, result: dict, check: dict) -> bytes | None:
    """Связать сохранённый SCAD с успешной компиляцией последней попытки."""
    child = check.get("child_id")
    if (check.get("status") != "ok" or check.get("attempt") != result.get("attempts")
            or not isinstance(child, str) or not re.fullmatch(r"[0-9a-f]{32}", child)):
        return None
    state = run / "scene-state"
    database = state / "state.sqlite"
    snapshots = state / "runs" / child / "snapshots.git"
    mesh = "_renders/model.stl"
    command = f"rm -f {mesh} && {openscad_command(SCAD_NAME, mesh)} && test -s {mesh}"
    try:
        with directory(state), directory(snapshots):
            if any(path.is_symlink() for path in (database, state / "state.sqlite-wal", state / "state.sqlite-shm")):
                return None
            with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
                proof = db.execute("""SELECT 1 FROM actions a JOIN tasks t ON t.id=a.task_id
                    WHERE t.id=? AND t.status='done' AND a.status='finished'
                    AND json_extract(a.payload,'$.stage')='verify'
                    AND json_extract(a.payload,'$.command')=?
                    AND json_extract(a.result,'$.exit_code')=0
                    AND json_extract(a.result,'$.timed_out')=0 LIMIT 1""", (child, command)).fetchone()
            if proof:
                work = run / "scene-work"
                data = source_files(work).read(SCAD_NAME)
                if data and Snapshots(Workspace(work), snapshots).matches_file(SCAD_NAME, data):
                    return data
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError, ToolError):
        return None
    return None
