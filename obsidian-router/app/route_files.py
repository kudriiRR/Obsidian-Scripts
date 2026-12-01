import os
import shutil
import time
from pathlib import Path

from frontmatter import write_note


class RoutingFiles:
    """Операции с файлами во время обычной маршрутизации."""

    def source(self, path: Path) -> Path:
        return path

    def exists(self, path: Path) -> bool:
        return path.exists()

    def is_file(self, path: Path) -> bool:
        return path.is_file()

    def is_dir(self, path: Path) -> bool:
        return path.is_dir()

    def timestamp(self, path: Path, field: str) -> float:
        return getattr(self.source(path).stat(), field)

    def read(self, path: Path) -> str:
        return self.source(path).read_bytes().decode("utf-8")

    def write(self, path: Path, original: str, updated: str) -> None:
        write_note(path, original, updated)

    def write_template(self, path: Path, updated: str) -> None:
        path.write_text(updated, encoding="utf-8")

    def move(self, path: Path, destination: Path) -> None:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), str(destination))

    def rename(self, path: Path, destination: Path) -> None:
        path.rename(destination)

    def delete(self, path: Path) -> None:
        path.unlink(missing_ok=True)


class PreviewFiles(RoutingFiles):
    """Хранит виртуальные изменения путей и текста поверх хранилища."""

    def __init__(self) -> None:
        self.paths: dict[Path, Path | None] = {}
        self.directories: set[Path] = set()
        self.contents: dict[Path, str] = {}
        self.modified: dict[Path, float] = {}

    def seed(self, path: Path, text: str) -> None:
        self.paths[path] = path
        self.contents[path] = text
        self.modified[path] = time.time()

    def source(self, path: Path) -> Path:
        source = self.paths.get(path, path)
        if source is None:
            raise FileNotFoundError(path)
        return source

    def exists(self, path: Path) -> bool:
        if path in self.directories:
            return True
        if path in self.paths:
            return self.paths[path] is not None
        return super().exists(path)

    def read(self, path: Path) -> str:
        if path in self.contents:
            return self.contents[path]
        return super().read(path)

    def is_file(self, path: Path) -> bool:
        return self.exists(path) and (path in self.contents or self.source(path).is_file()) and path not in self.directories

    def is_dir(self, path: Path) -> bool:
        return path in self.directories or (path not in self.paths and super().is_dir(path))

    def timestamp(self, path: Path, field: str) -> float:
        if field == "st_mtime" and path in self.modified:
            return self.modified[path]
        return super().timestamp(path, field)

    def write(self, path: Path, original: str, updated: str) -> None:
        if updated != original:
            self.contents[path] = updated
            self.modified[path] = time.time()

    def write_template(self, path: Path, updated: str) -> None:
        self.contents[path] = updated.replace("\n", os.linesep)
        self.modified[path] = time.time()

    def move(self, path: Path, destination: Path) -> None:
        missing = []
        for parent in destination.parents:
            if self.exists(parent):
                if not self.is_dir(parent):
                    raise NotADirectoryError(parent)
                break
            missing.append(parent)
        self.directories.update(missing)
        self.rename(path, destination)

    def rename(self, path: Path, destination: Path) -> None:
        self.paths[destination] = self.source(path)
        self.paths[path] = None
        if path in self.contents:
            self.contents[destination] = self.contents.pop(path)
            self.modified[destination] = self.modified.pop(path)

    def delete(self, path: Path) -> None:
        self.paths[path] = None
        self.contents.pop(path, None)
        self.modified.pop(path, None)
