"""Регистрация результатов в выбранной папке проекта и безопасное перемещение."""

import hashlib
import os
import re
import stat
import uuid
from contextlib import ExitStack, contextmanager, suppress

from .paths import ProjectPathError, ProjectPathMissing, to_windows_path, to_wsl_path

VIDEO_FILES = frozenset({"wan-clip.mp4", "wan-clip.webm", "video.mp4", "voice.wav",
                         "subtitles.srt", "ffprobe.json", "manifest.json", "first-frame.png"})


class ManagedMedia:
    def __init__(self, projects):
        self.projects = projects
        self.store = projects.store

    def root(self, windows_path):
        root = to_wsl_path(windows_path, repo_root=self.projects.cfg.root, data_dir=self.projects.data_dir)
        if not any(parent in root.parents for parent in self.projects.allowed_roots()):
            raise ProjectPathError("Папка результата вне разрешённых корней")
        if not root.is_dir():
            raise ProjectPathMissing()
        return root

    @contextmanager
    def directory(self, windows_path, folder, *, trash=False, create=False):
        """Открыть каталоги с проверкой всех компонентов и без перехода по ссылкам."""
        root = self.root(windows_path)
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        with ExitStack() as stack:
            fd = os.open(root.anchor, flags)
            stack.callback(os.close, fd)
            components = folder.split("/")
            if not (components in (["3d"], ["img"], ["video"]) or
                    (len(components) == 3 and components[0] == "3d"
                     and re.fullmatch(r"[\w -]{1,52}(?: \([0-9]{1,8}\))?", components[1])
                     and re.fullmatch(r"v[1-9][0-9]{0,8}", components[2]))):
                raise OSError("Недопустимый каталог результата")
            parts = (*root.parts[1:], *components, *(("trash",) if trash else ()))
            for index, part in enumerate(parts):
                try:
                    child = os.open(part, flags, dir_fd=fd)
                except FileNotFoundError:
                    if not create or index < len(root.parts) - 1:
                        raise
                    with suppress(FileExistsError):
                        os.mkdir(part, dir_fd=fd)
                    child = os.open(part, flags, dir_fd=fd)
                stack.callback(os.close, child)
                fd = child
            yield fd

    @staticmethod
    def name(task_id, artifact):
        return f"agentos-{task_id}-{uuid.uuid4().hex[:12]}-{artifact}"

    @staticmethod
    def info(directory, filename):
        if not re.fullmatch(r"(?:\.)?(?:agentos-[0-9a-f]{32}-[0-9a-f]{12}-)?(?:image\.png|preview\.png|first-frame\.png|"
                            r"(?:front|side|back|left|face|hands|pose|scene-reference)\.png|model\.(?:stl|scad|glb|blend|fbx|3mf)|lod[12]\.(?:glb|fbx)|"
                            r"wan-clip\.(?:mp4|webm)|video\.mp4|voice\.wav|"
                            r"subtitles\.srt|(?:ffprobe|manifest|scene-manifest|scene-report|print-report)\.json)"
                            r"(?:\.part)?", filename):
            raise OSError("Недопустимое имя управляемого файла")
        try:
            value = os.stat(filename, dir_fd=directory, follow_symlinks=False)
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(value.st_mode):
            raise OSError("Файл результата заменён нестандартным объектом")
        return value

    @classmethod
    def read_file(cls, directory, filename, limit):
        if not cls.info(directory, filename):
            raise FileNotFoundError(filename)
        fd = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            return stream.read(limit + 1)

    @classmethod
    def matches(cls, directory, filename, digest):
        if not cls.info(directory, filename):
            return False
        fd = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        with os.fdopen(fd, "rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest() == digest

    def entry(self, task_id, artifact):
        with self.store.connection() as db:
            row = db.execute("SELECT * FROM managed_media WHERE task_id=? AND artifact=?", (task_id, artifact)).fetchone()
        return dict(row) if row else None

    def registered_path(self, task_id, windows_path, artifact):
        """Подтвердить уже зарегистрированный файл по сохранённому хешу."""
        row = self.entry(task_id, artifact)
        if not row or not row["ready"] or row["windows_path"] != windows_path:
            raise FileNotFoundError(artifact)
        with self.directory(windows_path, row["folder"]) as directory:
            if not self.matches(directory, row["filename"], row["digest"]):
                raise OSError("Зарегистрированный файл результата изменён или отсутствует")
        return to_windows_path(self.root(windows_path) / row["folder"] / row["filename"])

    def publish(self, task_id, windows_path, artifact, data, *, scene_folder=None):
        folder = scene_folder or ("video" if artifact in VIDEO_FILES else "img" if artifact == "image.png" else "3d")
        filename = artifact if scene_folder else self.name(task_id, artifact)
        digest = hashlib.sha256(data).hexdigest()
        with self.store.connection() as db:
            db.execute("INSERT OR IGNORE INTO managed_media VALUES(?,?,?,?,?,?,0)",
                       (task_id, artifact, windows_path, folder, filename, digest))
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if artifact == "image.png" and db.execute("SELECT 1 FROM image_trash WHERE task_id=?", (task_id,)).fetchone():
                raise ValueError("Кадр находится в корзине")
            row = db.execute("SELECT * FROM managed_media WHERE task_id=? AND artifact=?", (task_id, artifact)).fetchone()
            filename = row["filename"]
            if row["digest"] != digest or row["windows_path"] != windows_path or row["folder"] != folder:
                raise ValueError("Зарегистрирован другой результат задачи")
            with self.directory(windows_path, folder, create=True) as directory:
                if scene_folder:
                    self.claim_scene_version(directory, task_id)
                temporary = "." + filename + ".part"
                final = self.info(directory, filename)
                partial = self.info(directory, temporary)
                if final:
                    owned = row["ready"] or partial and os.path.samestat(final, partial)
                    if not owned or not self.matches(directory, filename, digest):
                        raise FileExistsError("Имя результата уже занято")
                else:
                    if partial and not self.matches(directory, temporary, digest):
                        os.unlink(temporary, dir_fd=directory)
                        partial = None
                    if not partial:
                        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                     0o600, dir_fd=directory)
                        with os.fdopen(fd, "wb") as stream:
                            stream.write(data)
                            stream.flush()
                            os.fsync(stream.fileno())
                    os.link(temporary, filename, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
                db.execute("UPDATE managed_media SET ready=1 WHERE task_id=? AND artifact=?", (task_id, artifact))
        with self.directory(windows_path, folder) as directory, suppress(FileNotFoundError):
            os.unlink(temporary, dir_fd=directory)
        return to_windows_path(self.root(windows_path) / folder / filename)

    @staticmethod
    def claim_scene_version(directory, task_id):
        name = ".agentos-version"
        try:
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
        except FileExistsError:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(fd, "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode) or stream.read(33) != task_id.encode("ascii"):
                    raise OSError("Версия уже принадлежит другой задаче") from None
        else:
            with os.fdopen(fd, "wb") as stream:
                stream.write(task_id.encode("ascii"))
                stream.flush()
                os.fsync(stream.fileno())

    def open_video(self, row):
        with self.directory(row["windows_path"], "video") as directory:
            if not self.info(directory, row["filename"]):
                raise FileNotFoundError(row["filename"])
            fd = os.open(row["filename"], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                os.close(fd)
                raise OSError("Файл результата заменён нестандартным объектом")
            return os.fdopen(fd, "rb")

    def exists(self, row, *, trash=False, filename=None):
        try:
            with self.directory(row["windows_path"], row["folder"], trash=trash) as directory:
                return self.info(directory, filename or row["filename"]) is not None
        except (OSError, ProjectPathError):
            return False

    def read(self, row, limit, *, trash=False, filename=None):
        with self.directory(row["windows_path"], row["folder"], trash=trash) as directory:
            return self.read_file(directory, filename or row["filename"], limit)

    def move(self, row, target, *, restore=False, keep_source=False):
        """Связать новое имя, затем убрать старое. Два имени одного inode — прерванное перемещение."""
        name = row["trash_name"] if restore else row["filename"]
        with (self.directory(row["windows_path"], "img", trash=restore) as source,
              self.directory(row["windows_path"], "img", trash=not restore, create=True) as dest):
            old = self.info(source, name)
            new = self.info(dest, target)
            if new and old and not os.path.samestat(old, new):
                raise FileExistsError(target)
            if old:
                if not self.matches(source, name, row["digest"]):
                    raise OSError("Управляемый файл изменён")
                if not new:
                    os.link(name, target, src_dir_fd=source, dst_dir_fd=dest, follow_symlinks=False)
                if not keep_source:
                    os.unlink(name, dir_fd=source)
            elif not new or not self.matches(dest, target, row["digest"]):
                raise FileNotFoundError(name)

    def unlink(self, row, *, trash=False, filename=None):
        name = filename or row["filename"]
        with self.directory(row["windows_path"], row["folder"], trash=trash) as directory:
            if self.info(directory, name):
                if not self.matches(directory, name, row["digest"]):
                    raise OSError("Управляемый файл изменён")
                os.unlink(name, dir_fd=directory)
