"""Проекты и режим конфиденциальности.

Режим хранится в файле `.agentos-project.yaml` в папке проекта:

    mode: confidential   # облако закрыто полностью (по умолчанию)
    mode: open           # облако разрешено, но только с подтверждением каждого запроса
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from pathlib import Path

import yaml

from .config import Config
from .paths import (
    ProjectPathError,
    ProjectPathMissing,
    project_directory_available,
    reject_redirects,
    to_windows_path,
    to_wsl_path,
)
from .project_sync import ProjectSync
from .stacks import stack_for_template
from .state import Store

PROJECT_FILE = ".agentos-project.yaml"


@dataclass(frozen=True)
class Project:
    name: str
    path: Path
    mode: str  # confidential | open

    @property
    def is_open(self) -> bool:
        return self.mode == "open"


def load_project(path: str | Path, cfg: Config) -> Project:
    p = Path(path).resolve()
    mode = cfg.projects.default_mode
    f = p / PROJECT_FILE
    if f.is_file():
        data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        mode = data.get("mode", mode)
    if mode not in ("confidential", "open"):
        # Неизвестное значение трактуем как самый строгий режим.
        mode = "confidential"
    return Project(name=p.name, path=p, mode=mode)


class ProjectRegistry:
    """Реестр папок Windows; запись не удаляет файлы проекта."""

    def __init__(self, store: Store, data_dir: str | Path, cfg: Config):
        self.store = store
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.cfg = cfg

    def allowed_roots(self) -> list[Path]:
        with self.store.connection() as db:
            recorded = [row["path"] for row in db.execute("SELECT path FROM allowed_roots")]
        values = [*self.cfg.projects.allowed_roots, *recorded]
        roots = []
        for value in values:
            try:
                root = to_wsl_path(value, repo_root=self.cfg.root, data_dir=self.data_dir)
                if root.is_dir():
                    roots.append(root)
            except ProjectPathError:
                # Отключённый диск или заменённый каталог не разрешает доступ.
                continue
        return roots

    def workspace_path(self, project: dict) -> Path:
        root = Path(project["wsl_path"])
        reject_redirects(root)
        if project["mode_sync"] == "direct":
            actual = to_wsl_path(project["windows_path"], repo_root=self.cfg.root, data_dir=self.data_dir)
            if root != actual or not any(parent in root.parents for parent in self.allowed_roots()):
                raise ProjectPathError("Рабочая папка вышла за пределы разрешённого корня")
        if not project_directory_available(root):
            raise ProjectPathMissing()
        return root

    def allow_root(self, windows_path: str) -> str:
        path = to_wsl_path(windows_path, repo_root=self.cfg.root, data_dir=self.data_dir)
        if not path.is_dir():
            raise ProjectPathError("Разрешённый корень должен существовать и быть папкой")
        normalized = to_windows_path(path)
        with self.store.connection() as db:
            db.execute("INSERT OR IGNORE INTO allowed_roots(path,added) VALUES(?,?)",
                       (normalized, self.store.now()))
        return normalized

    def add(self, name: str, windows_path: str,
            mode_sync: str = "mirror", privacy: str = "confidential",
            template: str = "empty") -> str:
        if not re.fullmatch(r"[^/\\\x00-\x1f]{1,100}", name.strip()):
            raise ValueError("Имя проекта должно быть коротким и не содержать разделителей")
        if mode_sync not in {"mirror", "direct"} or privacy not in {"confidential", "open"}:
            raise ValueError("Неизвестный режим проекта")
        if privacy == "open":
            raise PermissionError("Открытый режим включается отдельно с подтверждением человека")
        stack_for_template(template)
        target = to_wsl_path(windows_path, repo_root=self.cfg.root, data_dir=self.data_dir)
        if not any(root in target.parents for root in self.allowed_roots()):
            raise ProjectPathError("Папка вне разрешённых корней; добавьте корень через agentos project allow")
        normalized = to_windows_path(target)
        with self.store.connection() as db:
            if db.execute("SELECT 1 FROM projects WHERE windows_path=?", (normalized,)).fetchone():
                raise ValueError("Эта папка уже зарегистрирована")
        identifier = uuid.uuid4().hex
        work = (str(self.data_dir / "projects" / identifier / "work")
                if mode_sync == "mirror" else str(target))
        target.mkdir(parents=True, exist_ok=True)
        if not any(target.iterdir()):
            self._create_template(target, template, name.strip(), self.cfg.unity.version)
        settings = target / ".agentos" / "project.yaml"
        reject_redirects(settings)
        settings.parent.mkdir(parents=True, exist_ok=True)
        if not settings.exists():
            text = f"name: {name.strip()!r}\nmode: {mode_sync}\nprivacy: confidential\n"
            if template == "unity":
                from .unity import project_settings

                text += project_settings(self.cfg.unity.version)
            settings.write_text(text, encoding="utf-8", newline="\n")
        if mode_sync == "mirror":
            ProjectSync(target, work, self.data_dir / "projects" / identifier,
                        self.cfg.projects.max_sync_file_mb).sync_in()
        from .tools.gitsnap import Snapshots
        from .tools.workspace import Workspace
        snapshot = Snapshots(Workspace(work), self.data_dir / "runs" / identifier / "snapshots.git")
        snapshot.snapshot("импорт проекта")
        with self.store.connection() as db:
            db.execute("INSERT INTO projects VALUES(?,?,?,?,?,?,?,0)",
                       (identifier, name.strip(), normalized, work,
                        mode_sync, privacy, self.store.now()))
        return identifier

    @staticmethod
    def _create_template(target: Path, template: str, name: str, unity_version: str = "2022.3") -> None:
        """Файлы шаблона; список допустимых шаблонов берётся из реестра стеков."""
        if template == "python":
            (target / "README.md").write_text(f"# {name}\n", encoding="utf-8", newline="\n")
            (target / "pyproject.toml").write_text(
                "[project]\nname = \"new-project\"\nversion = \"0.1.0\"\nrequires-python = \">=3.12\"\n",
                encoding="utf-8", newline="\n")
        elif template == "node":
            (target / "README.md").write_text(f"# {name}\n", encoding="utf-8", newline="\n")
            (target / "package.json").write_text(
                '{"name":"new-project","version":"0.1.0","private":true}\n',
                encoding="utf-8", newline="\n")
        elif template == "csharp":
            from .dotnet import csharp_template

            ProjectRegistry._write_files(target, csharp_template(name))
        elif template == "unity":
            from .unity import template as unity_template

            ProjectRegistry._write_files(target, unity_template(name, unity_version))

    @staticmethod
    def _write_files(target: Path, files: dict[str, str]) -> None:
        """Записать файлы шаблона в пустую новую папку; пути фиксированы шаблоном."""
        for relative, text in files.items():
            path = target / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")

    def list(self, include_archived: bool = False) -> list[dict]:
        clause = "" if include_archived else "WHERE archived=0"
        with self.store.connection() as db:
            return [dict(row) for row in db.execute(
                f"SELECT * FROM projects {clause} ORDER BY name")]

    def show(self, identifier: str | None = None) -> dict:
        if identifier is None:
            with self.store.connection() as db:
                row = db.execute("SELECT value FROM settings WHERE key='current_project'").fetchone()
            if row is None:
                raise KeyError("Текущий проект не выбран")
            identifier = row["value"]
        with self.store.connection() as db:
            row = db.execute("SELECT * FROM projects WHERE id=?", (identifier,)).fetchone()
        if row is None:
            raise KeyError(identifier)
        return dict(row)

    def use(self, identifier: str) -> dict:
        project = self.show(identifier)
        if project["archived"]:
            raise ValueError("Архивный проект нельзя выбрать")
        with self.store.connection() as db:
            db.execute("""INSERT INTO settings(key,value) VALUES('current_project',?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value""", (identifier,))
        return project

    def archive(self, identifier: str) -> None:
        self.show(identifier)
        with self.store.connection() as db:
            db.execute("UPDATE projects SET archived=1 WHERE id=?", (identifier,))
            db.execute("DELETE FROM settings WHERE key='current_project' AND value=?", (identifier,))

    def set_privacy(self, identifier: str, privacy: str, confirm) -> None:
        """Открытый режим разрешается только после явного подтверждения."""
        project = self.show(identifier)
        if privacy not in {"confidential", "open"}:
            raise ValueError("Неизвестный режим конфиденциальности")
        if project["privacy"] == privacy:
            return
        if privacy == "open" and not confirm(project):
            raise PermissionError("Открытый режим не подтверждён человеком")
        with self.store.connection() as db:
            db.execute("UPDATE projects SET privacy=? WHERE id=?", (privacy, identifier))
            db.execute("INSERT INTO project_audit(project_id,timestamp,action,details) VALUES(?,?,?,?)",
                       (identifier, self.store.now(), "privacy_changed",
                        f"{project['privacy']} -> {privacy}"))
        # Смена режима требует заново подтвердить условие для изображений (S17).
        from .art_consent import ArtConsent

        ArtConsent(self.store).revoke(identifier)

    def remove(self, identifier: str) -> None:
        """Удалить только строку реестра, оставив обе папки на месте."""
        self.show(identifier)
        with self.store.connection() as db:
            db.execute("DELETE FROM settings WHERE key='current_project' AND value=?", (identifier,))
            db.execute("DELETE FROM projects WHERE id=?", (identifier,))
