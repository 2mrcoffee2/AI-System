"""Корзина управляемых PNG. История задачи и её референс остаются в том же каталоге."""

import os
import re
import sqlite3
import stat
from contextlib import ExitStack, contextmanager, suppress
from datetime import UTC, datetime, timedelta

RETENTION = timedelta(days=30)
CLEAN_INTERVAL_S = 3600
# Производные экспорта сейчас формируются в памяти. Здесь перечислены имена
# управляемых копий, которые можно удалять вместе с оригиналом.
OWNED_FILES = ("image.png", "thumbnail.png", "thumb.png", "export.png", "parameters.json")


def stamp(moment):
    return moment.astimezone(UTC).isoformat(timespec="microseconds")


class ImageTrash:
    def __init__(self, store, data_dir, *, now=None):
        self.store = store
        self.data_dir = data_dir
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

    def exists(self, task_id):
        try:
            with self.media_directory(task_id) as directory:
                return self.regular_file(directory, "image.png")
        except OSError:
            return False

    def available(self, task_id):
        with self.store.connection() as db:
            return (db.execute("SELECT 1 FROM image_trash WHERE task_id=?", (task_id,)).fetchone() is None
                    and self.exists(task_id))

    def put(self, task_id):
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM image_trash WHERE task_id=?", (task_id,)).fetchone():
                return
            task = db.execute("SELECT status FROM tasks WHERE id=? AND kind='image'", (task_id,)).fetchone()
            if not task or task["status"] != "done" or not self.exists(task_id):
                raise KeyError(task_id)
            db.execute("INSERT INTO image_trash(task_id, deleted_at) VALUES(?,?)", (task_id, stamp(self.now())))

    def restore(self, task_id):
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT deleted_at FROM image_trash WHERE task_id=?", (task_id,)).fetchone()
            if not row:
                raise KeyError(task_id)
            if self.expiry(row["deleted_at"]) <= self.now() or not self.exists(task_id):
                raise ValueError("Срок восстановления истёк или файл уже недоступен.")
            db.execute("DELETE FROM image_trash WHERE task_id=?", (task_id,))

    @staticmethod
    def expiry(deleted_at):
        return datetime.fromisoformat(deleted_at) + RETENTION

    def list(self, project_id):
        with self.store.connection() as db:
            rows = db.execute("""SELECT t.id, t.request, b.deleted_at FROM image_trash b
                JOIN tasks t ON t.id=b.task_id WHERE t.project_id IS ? AND b.deleted_at > ?
                ORDER BY b.deleted_at DESC, t.id DESC""", (project_id, stamp(self.now() - RETENTION))).fetchall()
        return [{**dict(row), "expires_at": stamp(self.expiry(row["deleted_at"]))}
                for row in rows if self.exists(row["id"])]

    def thumbnail(self, task_id, limit):
        with self.store.connection() as db:
            row = db.execute("SELECT deleted_at FROM image_trash WHERE task_id=?", (task_id,)).fetchone()
            if not row or self.expiry(row["deleted_at"]) <= self.now():
                raise KeyError(task_id)
            with self.media_directory(task_id) as directory:
                if not self.regular_file(directory, "image.png"):
                    raise KeyError(task_id)
                fd = os.open("image.png", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
                with os.fdopen(fd, "rb") as stream:
                    return stream.read(limit + 1)

    def purge(self):
        """Удалять только просроченное. Незавершённую операцию можно повторить."""
        cutoff = stamp(self.now() - RETENTION)
        with self.store.connection() as db:
            expired = db.execute("SELECT task_id FROM image_trash WHERE deleted_at<=?", (cutoff,)).fetchall()
        removed = 0
        for row in expired:
            task_id = row["task_id"]
            with self.store.connection() as db:
                db.execute("BEGIN IMMEDIATE")
                if not db.execute("SELECT 1 FROM image_trash WHERE task_id=? AND deleted_at<=?",
                                  (task_id, cutoff)).fetchone():
                    continue
                try:
                    self.unlink_owned(task_id)
                except OSError:
                    # Запись сохраняет задачу и срок даже при частичном удалении.
                    continue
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
