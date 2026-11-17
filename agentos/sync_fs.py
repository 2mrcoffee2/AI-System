"""Операции синхронизации относительно закреплённых каталогов WSL/Linux."""

import hashlib
import os
import stat
import uuid
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def directory(path):
    if os.name != "posix":
        raise OSError("Безопасная синхронизация требует backend в WSL/Linux")
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in Path(path).absolute().parts[1:]:
            if part in {".", ".."}:
                raise ValueError("Недопустимый каталог")
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


class SyncFiles:
    def __init__(self, root, limit, excluded):
        self.root, self.limit, self.excluded = Path(root), limit, excluded

    def parts(self, relative, *, internal=False):
        if not isinstance(relative, str):
            raise TypeError("Недопустимый путь синхронизации")
        path = Path(relative)
        parts = path.parts
        if (not parts or path.is_absolute() or "\\" in relative
                or any(part in {".", ".."} for part in parts)
                or not internal and any(self.excluded(part) for part in parts)):
            raise ValueError("Недопустимый путь синхронизации")
        return parts

    @contextmanager
    def parent(self, relative, *, create=False, internal=False):
        parts = self.parts(relative, internal=internal)
        with directory(self.root) as root_fd:
            fd = os.dup(root_fd)
            try:
                for part in parts[:-1]:
                    if create:
                        try:
                            os.mkdir(part, dir_fd=fd)
                        except FileExistsError:
                            pass
                    child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                    os.close(fd)
                    fd = child
                yield fd, parts[-1]
            finally:
                os.close(fd)

    def read(self, relative):
        try:
            with self.parent(relative) as (fd, name):
                file = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                with os.fdopen(file, "rb") as stream:
                    info = os.fstat(stream.fileno())
                    if not stat.S_ISREG(info.st_mode) or info.st_size > self.limit:
                        raise ValueError("Нужен обычный файл в пределах лимита")
                    data = stream.read(self.limit + 1)
                    if len(data) > self.limit:
                        raise ValueError("Файл вырос во время синхронизации")
                    return data
        except FileNotFoundError:
            return None

    def files(self):
        result = {}

        def walk(fd, prefix):
            with os.scandir(fd) as entries:
                for entry in entries:
                    if self.excluded(entry.name) or entry.is_symlink():
                        continue
                    relative = "/".join(filter(None, [prefix, entry.name]))
                    if entry.is_dir(follow_symlinks=False):
                        child = os.open(entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                        try:
                            walk(child, relative)
                        finally:
                            os.close(child)
                    elif entry.is_file(follow_symlinks=False) and entry.stat(follow_symlinks=False).st_size <= self.limit:
                        data = self.read(relative)
                        if data is not None:
                            result[relative] = hashlib.sha256(data).hexdigest()
        with directory(self.root) as fd:
            walk(fd, "")
        return result

    def write(self, relative, data):
        with self.parent(relative, create=True) as (fd, name):
            temporary = ".agentos-tmp-" + uuid.uuid4().hex
            descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                 0o600, dir_fd=fd)
            try:
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, name, src_dir_fd=fd, dst_dir_fd=fd)
            finally:
                try:
                    os.unlink(temporary, dir_fd=fd)
                except FileNotFoundError:
                    pass

    def unlink(self, relative):
        try:
            with self.parent(relative) as (fd, name):
                os.unlink(name, dir_fd=fd)
        except FileNotFoundError:
            pass

    def trash(self, relative):
        target = ".agentos-trash/" + uuid.uuid4().hex + "/" + relative
        with self.parent(relative) as (source_fd, name), self.parent(
                target, create=True, internal=True) as (target_fd, destination):
            os.rename(name, destination, src_dir_fd=source_fd, dst_dir_fd=target_fd)
