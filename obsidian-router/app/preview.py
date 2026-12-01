import json
import logging
import re

import yaml
from contextlib import contextmanager
from pathlib import Path

from handler import TagRouterHandler
from route_files import PreviewFiles


class PreviewRouter(TagRouterHandler):
    def mark_temp_ignored(self, path: Path, duration: float = 4.0):
        pass


class PreviewLog(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.messages: list[dict[str, str]] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append({"level": record.levelname, "text": record.getMessage()})

    def take(self) -> list[dict[str, str]]:
        messages, self.messages = self.messages, []
        return messages


@contextmanager
def preview_session(config: Path, vault: Path | None, explain: bool):
    files = PreviewFiles()
    trace = PreviewLog()
    logger = logging.getLogger("TagRouter")
    previous_level, previous_propagate = logger.level, logger.propagate
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    logger.addHandler(trace)
    try:
        handler = PreviewRouter(config, files)
        handler.explain = explain
        warnings = [message for message in trace.take() if message["level"] in ("WARNING", "ERROR")]
        root = handler.vault_root
        if not root.is_dir():
            raise ValueError(f"Папка хранилища не найдена: {root}")
        if vault is not None and vault.resolve() != root:
            raise ValueError("Хранилище в профиле роутера отличается от открытого в Obsidian")
        yield handler, files, trace, warnings
    finally:
        logger.removeHandler(trace)
        logger.setLevel(previous_level)
        logger.propagate = previous_propagate


def preview_path(handler, trace, path: Path, original: str | None = None) -> dict:
    try:
        final = handler.process_file(path)
        if final is None:
            status = "removed"
        elif final != path or (final in handler.files.contents and handler.files.contents[final] != original):
            status = "changed"
        else:
            status = "unchanged"
        if not trace.messages:
            logger.debug("Подходящие правила не найдены")
    except (OSError, ValueError, RuntimeError, re.error) as exc:
        final, status = None, "error"
        logger.error("Ошибка расчёта: %s", exc)
    root = handler.vault_root
    return {
        "path": path.relative_to(root).as_posix(),
        "final_path": final.relative_to(root).as_posix() if final is not None else None,
        "status": status,
        "messages": trace.take(),
    }


def build_preview(config: Path, target: Path, vault: Path | None = None, *, explain: bool = False) -> dict:
    with preview_session(config, vault, explain) as (handler, _, trace, warnings):
        root = handler.vault_root
        requested = (root / target).resolve()
        if root != requested and root not in requested.parents:
            raise ValueError("Укажите файл или папку внутри хранилища из профиля")
        if requested.is_dir():
            paths = set()
            for entry in requested.rglob("*"):
                if not entry.is_file():
                    continue
                path = entry.resolve()
                if root in path.parents and not handler.is_ignored(path):
                    paths.add(path)
        elif requested.is_file():
            paths = {requested}
        else:
            raise ValueError("Файл или папка не найдены: " + str(requested))

        results = [preview_path(handler, trace, path) for path in sorted(paths, key=lambda entry: entry.as_posix())]
        return {"version": 1, "files": results, "warnings": warnings}


def build_scenario(config: Path, scenario: dict, vault: Path | None = None) -> dict:
    if not isinstance(scenario, dict):
        raise ValueError("Ожидается объект сценария")
    filename = scenario.get("path")
    tags = scenario.get("tags", [])
    if not isinstance(filename, str) or not filename.strip():
        raise ValueError("Укажите относительное имя файла")
    relative = Path(filename)
    if relative.is_absolute() or ".." in relative.parts or not relative.suffix:
        raise ValueError("Укажите имя с расширением и путь внутри хранилища")
    if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
        raise ValueError("Теги должны быть списком строк")

    with preview_session(config, vault, False) as (handler, files, trace, warnings):
        root = handler.vault_root
        path = (root / relative).resolve()
        if not path.is_relative_to(root) or path.is_dir():
            raise ValueError("Укажите имя файла внутри хранилища")
        if handler.is_routing_path(path):
            raise ValueError("Файл сценария не может совпадать с файлом правил")

        body = "---\n" + yaml.safe_dump({"tags": tags}, allow_unicode=True) + "---\n" if tags else ""
        files.seed(path, body)
        result = preview_path(handler, trace, path, body)
        return {"version": 1, "files": [result], "warnings": warnings}


def print_preview(config: Path, target: Path, vault: Path | None = None, *, explain: bool = False) -> None:
    print(json.dumps(build_preview(config, target, vault, explain=explain)))
