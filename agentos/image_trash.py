"""Корзина управляемых PNG. История задачи и её референс остаются в том же каталоге."""

import os
import re
import sqlite3
import stat
from contextlib import ExitStack, contextmanager, suppress
from datetime import UTC, datetime, timedelta
from pathlib import PureWindowsPath

from .paths import ProjectPathError

RETENTION = timedelta(days=30)
CLEAN_INTERVAL_S = 3600
# Производные экспорта сейчас формируются в памяти. Здесь перечислены имена
# управляемых копий, которые можно удалять вместе с оригиналом.
OWNED_FILES = ("image.png", "thumbnail.png", "thumb.png", "export.png", "parameters.json")


def stamp(moment):
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


class ImageTrash:
    def __init__(self, store, data_dir, *, now=None, managed=None):
        self.store = store
        self.data_dir = data_dir
        self.managed = managed
        self.now = now or (lambda: datetime.now(UTC))

    @contextmanager
    def media_directory(self, task_id):
        """Закрепить каталоги и запретить переход по символическому пути."""
        if not re.fullmatch("[0-9a-f]{32}", task_id):
            raise FileNotFoundError(task_id)
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        with ExitStack() as opened:
            fd = os.open(self.data_dir, flags)
            opened.callback(os.close, fd)
            for part in ("runs", task_id, "media"):
                fd = os.open(part, flags, dir_fd=fd)
                opened.callback(os.close, fd)
            yield fd

    @staticmethod
    def regular_file(directory, name):
        try:
            mode = os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode
        except FileNotFoundError:
            return False
        if not stat.S_ISREG(mode):
            raise OSError("Хранилище изображения содержит нестандартный файл")
        return True

    def entry(self, task_id):
        return self.managed.entry(task_id, "image.png") if self.managed else None

    def exists(self, task_id, *, trash_name=None):
        entry = self.entry(task_id)
        if entry and entry["ready"]:
            return self.managed.exists(entry, trash=trash_name is not None, filename=trash_name)
        return self.internal_exists(task_id)

    def internal_exists(self, task_id):
        try:
            with self.media_directory(task_id) as directory:
                return self.regular_file(directory, "image.png")
        except OSError:
            return False

    def contains(self, task_id):
        with self.store.connection() as db:
            return db.execute("SELECT 1 FROM image_trash WHERE task_id=?", (task_id,)).fetchone() is not None

    def available(self, task_id):
        return not self.contains(task_id) and self.exists(task_id)

    def put(self, task_id):
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            saved = db.execute("SELECT phase FROM image_trash WHERE task_id=?", (task_id,)).fetchone()
            if saved is None:
                task = db.execute("SELECT status FROM tasks WHERE id=? AND kind='image'", (task_id,)).fetchone()
                if not task or task["status"] != "done" or not self.exists(task_id):
                    raise KeyError(task_id)
                entry = self.entry(task_id)
                phase, name = ("move", entry["filename"]) if entry and entry["ready"] else (None, None)
                db.execute("INSERT INTO image_trash(task_id,deleted_at,phase,trash_name) VALUES(?,?,?,?)",
                           (task_id, stamp(self.now()), phase, name))
            elif saved["phase"] != "move":
                return
        self.finish_move(task_id)

    def restore(self, task_id):
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            saved = db.execute("SELECT * FROM image_trash WHERE task_id=?", (task_id,)).fetchone()
            if not saved:
                restored = db.execute(
                    "SELECT 1 FROM events WHERE task_id=? AND component='image_restored' LIMIT 1",
                    (task_id,)).fetchone()
                if restored and self.exists(task_id):
                    return
                raise KeyError(task_id)
            if saved["phase"] == "move" or (saved["phase"] != "restore" and self.expiry(saved["deleted_at"]) <= self.now()):
                raise ValueError("Срок восстановления истёк или корзина ещё обрабатывает файл.")
            if saved["phase"] != "restore" and not self.exists(task_id, trash_name=saved["trash_name"]):
                raise ValueError("Срок восстановления истёк или файл уже недоступен.")
            if saved["trash_name"] is None:
                db.execute("DELETE FROM image_trash WHERE task_id=?", (task_id,))
                self.store._event(db, task_id, "image_restored", {})
                return
            if saved["phase"] != "restore":
                entry = self.entry(task_id)
                db.execute("UPDATE image_trash SET phase='restore',restore_name=? WHERE task_id=?",
                           (entry["filename"], task_id))
        self.finish_move(task_id)

    @staticmethod
    def shared_path(db, entry, name, *, trash):
        """Другие записи могут ссылаться на то же имя в старой базе."""
        return db.execute("""SELECT 1 FROM managed_media m
            LEFT JOIN image_trash b ON b.task_id=m.task_id
            WHERE m.task_id<>? AND m.artifact='image.png' AND m.ready=1
              AND m.windows_path=? COLLATE NOCASE AND m.folder=?
              AND (CASE WHEN ? THEN b.trash_name=? COLLATE NOCASE ELSE
                  ((b.task_id IS NULL OR b.phase='move') AND m.filename=? COLLATE NOCASE)
                  OR (b.phase='restore' AND b.restore_name=? COLLATE NOCASE) END)
            LIMIT 1""", (entry["task_id"], entry["windows_path"], entry["folder"],
                         trash, name, name, name)).fetchone() is not None

    def finish_move(self, task_id):
        """Довести записанное намерение до согласованных SQLite и файлов."""
        for _ in range(2):
            with self.store.connection() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("""SELECT m.*,b.phase,b.trash_name,b.restore_name FROM image_trash b
                    JOIN managed_media m ON m.task_id=b.task_id AND m.artifact='image.png'
                    WHERE b.task_id=? AND b.phase IN ('move','restore')""", (task_id,)).fetchone()
                if not row:
                    return
                restore = row["phase"] == "restore"
                column = "restore_name" if restore else "trash_name"
                destination = row[column]
                try:
                    source = row["trash_name"] if restore else row["filename"]
                    shared = self.shared_path(db, row, source, trash=restore)
                    self.managed.move(row, destination, restore=restore, keep_source=shared)
                except FileExistsError:
                    db.execute(f"UPDATE image_trash SET {column}=? WHERE task_id=?",
                               (self.managed.name(task_id, "image.png"), task_id))
                    continue
                if restore:
                    db.execute("UPDATE managed_media SET filename=? WHERE task_id=? AND artifact='image.png'",
                               (destination, task_id))
                    if destination != row["filename"]:
                        path = str(PureWindowsPath(row["windows_path"]) / "img" / destination)
                        self.store._event(db, task_id, "media_save", {"paths": {"image.png": path}})
                    db.execute("DELETE FROM image_trash WHERE task_id=?", (task_id,))
                    self.store._event(db, task_id, "image_restored", {})
                else:
                    db.execute("UPDATE image_trash SET phase=NULL WHERE task_id=?", (task_id,))
                return
        raise FileExistsError("Имя файла в корзине занято")

    @staticmethod
    def expiry(deleted_at):
        return datetime.fromisoformat(deleted_at) + RETENTION

    def list(self, project_id):
        with self.store.connection() as db:
            rows = db.execute("""SELECT t.id,t.request,t.project_id,b.deleted_at,b.trash_name,
                COALESCE(m.filename,'image.png') AS original_name,
                COALESCE(json_extract(j.options,'$.options.seed'),
                    (SELECT json_extract(payload,'$.parameters.seed') FROM events
                     WHERE task_id=t.id AND component='media_result' ORDER BY sequence DESC LIMIT 1)) AS seed,
                json_extract(j.options,'$.series_id') AS series_id,
                json_extract(j.options,'$.series_index') AS series_index
                FROM image_trash b JOIN tasks t ON t.id=b.task_id
                LEFT JOIN panel_jobs j ON t.id=j.task_id
                LEFT JOIN managed_media m ON t.id=m.task_id AND m.artifact='image.png'
                WHERE t.project_id IS ? AND b.deleted_at > ? AND b.phase IS NULL
                ORDER BY b.deleted_at DESC, t.id DESC""", (project_id, stamp(self.now() - RETENTION))).fetchall()
        return [{**dict(row), "expires_at": stamp(self.expiry(row["deleted_at"]))}
                for row in rows if self.exists(row["id"], trash_name=row["trash_name"])]

    def thumbnail(self, task_id, limit):
        with self.store.connection() as db:
            row = db.execute("SELECT * FROM image_trash WHERE task_id=?", (task_id,)).fetchone()
            if not row or row["phase"] or self.expiry(row["deleted_at"]) <= self.now():
                raise KeyError(task_id)
            if row["trash_name"]:
                return self.managed.read(self.entry(task_id), limit, trash=True, filename=row["trash_name"])
            with self.media_directory(task_id) as directory:
                if not self.regular_file(directory, "image.png"):
                    raise KeyError(task_id)
                fd = os.open("image.png", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
                with os.fdopen(fd, "rb") as stream:
                    return stream.read(limit + 1)

    def purge(self):
        """Удалять только просроченное. Незавершённую операцию можно повторить."""
        with self.store.connection() as db:
            pending = db.execute("SELECT task_id FROM image_trash WHERE phase IS NOT NULL").fetchall()
        for row in pending:
            with suppress(OSError, ProjectPathError):
                self.finish_move(row["task_id"])
        cutoff = stamp(self.now() - RETENTION)
        with self.store.connection() as db:
            expired = db.execute("SELECT task_id FROM image_trash WHERE deleted_at<=?", (cutoff,)).fetchall()
        removed = 0
        for row in expired:
            task_id = row["task_id"]
            with self.store.connection() as db:
                db.execute("BEGIN IMMEDIATE")
                item = db.execute("SELECT * FROM image_trash WHERE task_id=? AND deleted_at<=? AND phase IS NULL",
                                  (task_id, cutoff)).fetchone()
                if not item:
                    continue
                try:
                    if item["trash_name"]:
                        entry = self.entry(task_id)
                        if not entry:
                            continue
                        name = item["trash_name"]
                        if not self.shared_path(db, entry, name, trash=True):
                            self.managed.unlink(entry, trash=True, filename=name)
                    self.unlink_owned(task_id)
                except (OSError, ProjectPathError):
                    # Запись сохраняет задачу и срок даже при частичном удалении.
                    continue
                db.execute("DELETE FROM managed_media WHERE task_id=? AND artifact='image.png'", (task_id,))
                db.execute("DELETE FROM image_trash WHERE task_id=?", (task_id,))
                removed += 1
        return removed

    def unlink_owned(self, task_id):
        # Имена из разных задач независимы. unlink не затрагивает другие жёсткие ссылки.
        with suppress(FileNotFoundError), self.media_directory(task_id) as directory:
            for name in OWNED_FILES:
                if self.regular_file(directory, name):
                    with suppress(FileNotFoundError):
                        os.unlink(name, dir_fd=directory)

    def maintain(self, stop):
        """Периодическая очистка выполняется и во время длительной генерации."""
        while not stop.wait(CLEAN_INTERVAL_S):
            with suppress(sqlite3.Error):
                self.purge()
