"""Per-vault routing history and conflict-checked reversal of moves."""

import json
import logging
import os
from collections import deque
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

logger = logging.getLogger("TagRouter")
REVERSIBLE = {"move", "rename_prefix", "rename_regex"}
JOURNAL_DIR = ".obsidian-router"


def fingerprint(path: Path) -> list[int] | None:
    try:
        info = path.stat()
        return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]
    except OSError:
        return None


class RoutingJournal:
    def __init__(self, root: Path):
        self.root = root
        self.directory = root / JOURNAL_DIR
        self.path = self.directory / "history.jsonl"

    def append(self, entry: dict) -> None:
        self.directory.mkdir(exist_ok=True)
        record = {"id": uuid4().hex, "time": datetime.now(timezone.utc).isoformat(), **entry}
        data = (json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8")
        with self.path.open("ab", buffering=0) as stream:
            stream.write(data)

    def history(self, limit: int = 100) -> list[dict]:
        records: deque[dict] = deque(maxlen=limit)
        undone = set()
        try:
            stream = self.path.open("r", encoding="utf-8", errors="replace")
        except FileNotFoundError:
            return []
        with stream:
            for line in stream:
                try:
                    record = json.loads(line)
                    if not isinstance(record, dict) or not all(isinstance(record.get(key), str) for key in ("id", "time", "action", "source")):
                        continue
                    if isinstance(record.get("undo_id"), str):
                        undone.add(record["undo_id"])
                    records.append(record)
                except json.JSONDecodeError:
                    continue
        return [{**record, "can_undo": (
            record["action"] in REVERSIBLE and record["id"] not in undone
            and isinstance(record.get("destination"), str) and bool(record.get("fingerprint"))
        )} for record in reversed(records)]

    def record(
        self, action: str, source: Path, destination: Path | None, rule: dict | None = None,
        previous_stamp: list[int] | None = None,
    ) -> None:
        try:
            entry = {
                "action": action,
                "source": source.relative_to(self.root).as_posix(),
                "destination": destination.relative_to(self.root).as_posix() if destination else None,
            }
            if rule:
                entry["rule"] = rule.get("ext") or " + ".join(f"#{tag}" for tag in rule.get("tags", []))
                entry["priority"] = rule["priority"]
            if action in REVERSIBLE and destination and source != destination:
                entry["fingerprint"] = previous_stamp
            self.append(entry)
        except (OSError, ValueError) as exc:
            logger.warning("Не удалось записать действие в журнал: %s", exc)

    def marker(self, path: Path) -> Path:
        name = sha256(path.relative_to(self.root).as_posix().encode()).hexdigest()
        return self.directory / f"undo-{name}.json"

    def restored(self, path: Path) -> bool:
        try:
            marker = self.marker(path)
            stamp = json.loads(marker.read_text(encoding="utf-8"))
            if stamp is not None and stamp == fingerprint(path):
                return True
            marker.unlink(missing_ok=True)
        except (OSError, ValueError):
            pass
        return False

    def checked_path(self, relative: str) -> Path:
        path = self.root / relative
        if not path.is_relative_to(self.root) or path.resolve() != path or path == self.root:
            raise ValueError("Путь из журнала выходит за пределы хранилища или содержит ссылку")
        if self.directory in path.parents:
            raise ValueError("Нельзя перемещать файлы журнала")
        return path

    def undo(self, entry_id: str) -> dict:
        record = next((entry for entry in self.history() if entry["id"] == entry_id and entry["can_undo"]), None)
        if record is None:
            raise ValueError("Эта запись недоступна для отмены")
        original = self.checked_path(record["source"])
        current = self.checked_path(record["destination"])
        stamp = record["fingerprint"]
        if not current.is_file() or fingerprint(current) != stamp:
            raise ValueError("Файл перемещён или изменился после операции")
        original.parent.mkdir(parents=True, exist_ok=True)
        if original.exists() or original.is_symlink():
            raise ValueError("Исходный путь занят")
        marker = self.marker(original)
        # Write the marker before the restored file becomes visible to the watcher.
        with marker.open("x", encoding="utf-8") as file:
            json.dump(stamp, file)
        try:
            os.link(current, original, follow_symlinks=False)
        except OSError:
            marker.unlink(missing_ok=True)
            raise
        try:
            if fingerprint(original) != stamp or fingerprint(current) != stamp:
                raise ValueError("Файл изменился во время отмены")
            current.unlink()
        except (OSError, ValueError):
            if fingerprint(original) == stamp:
                original.unlink(missing_ok=True)
            marker.unlink(missing_ok=True)
            raise
        entry = {
            "action": "undo", "undo_id": entry_id,
            "source": record["destination"], "destination": record["source"],
        }
        try:
            self.append(entry)
        except OSError as exc:
            logger.warning("Файл восстановлен, но запись об отмене недоступна: %s", exc)
        return entry
