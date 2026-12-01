import json
import logging
import re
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


def build_preview(config: Path, target: Path, vault: Path | None = None) -> dict:
    files = PreviewFiles()
    trace = PreviewLog()
    logger = logging.getLogger("TagRouter")
    previous_level, previous_propagate = logger.level, logger.propagate
    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    logger.addHandler(trace)
    try:
        handler = PreviewRouter(config, files)
        warnings = [message for message in trace.take() if message["level"] in ("WARNING", "ERROR")]
        root = handler.vault_root
        if not root.is_dir():
            raise ValueError(f"Папка хранилища не найдена: {root}")
        if vault is not None and vault.resolve() != root:
            raise ValueError("Хранилище в профиле роутера отличается от открытого в Obsidian")
        requested = (root / target).resolve()
        if root != requested and root not in requested.parents:
            raise ValueError("Укажите файл или папку внутри хранилища из профиля")
        if requested.is_dir():
            paths = set()
            for entry in requested.rglob("*"):
                if not entry.is_file():
                    continue
                path = entry.resolve()
                if root in path.parents and path != handler.routing_note and not handler.is_ignored(path):
                    paths.add(path)
        elif requested.is_file():
            paths = {requested}
        else:
            raise ValueError(f"Файл или папка не найдены: {requested}")

        results = []
        for path in sorted(paths, key=lambda entry: entry.as_posix()):
            try:
                final = handler.process_file(path)
                if final is None:
                    status = "removed"
                elif final != path or final in files.contents:
                    status = "changed"
                else:
                    status = "unchanged"
                if not trace.messages:
                    logger.debug("Подходящие правила не найдены")
            except (OSError, ValueError, RuntimeError, re.error) as exc:
                final, status = None, "error"
                logger.error("Ошибка расчёта: %s", exc)

            results.append({
                "path": path.relative_to(root).as_posix(),
                "final_path": final.relative_to(root).as_posix() if final is not None else None,
                "status": status,
                "messages": trace.take(),
            })
        return {"version": 1, "files": results, "warnings": warnings}
    finally:
        logger.removeHandler(trace)
        logger.setLevel(previous_level)
        logger.propagate = previous_propagate


def print_preview(config: Path, target: Path, vault: Path | None = None) -> None:
    print(json.dumps(build_preview(config, target, vault)))
