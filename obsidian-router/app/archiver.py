import shutil
import logging
import threading
from pathlib import Path
from datetime import datetime, date
from typing import TYPE_CHECKING

from frontmatter import FrontmatterError, normalize_tag_list, split_frontmatter, write_note
from parsers import parse_strict_note_date

if TYPE_CHECKING:
    from handler import TagRouterHandler

logger = logging.getLogger("TagRouter")


def inject_archive_tags(filepath: Path, note_date: date) -> bool:
    """Добавляет 3 сервисных тега Archive_{year}, Archive_{month}, Archive_{day} в YAML frontmatter."""
    service_tags = [
        f"Archive_{note_date.strftime('%Y')}",
        f"Archive_{note_date.strftime('%m')}",
        f"Archive_{note_date.strftime('%d')}"
    ]
    try:
        content = filepath.read_bytes().decode("utf-8")
        note = split_frontmatter(content)
        existing = note.metadata.get("tags")
        if existing is None:
            existing = note.metadata.get("tag")
        tags = normalize_tag_list(existing)
        existing_lower = {tag.lstrip("#").lower() for tag in tags}
        added = [tag for tag in service_tags if tag.lower() not in existing_lower]
        if added or note.metadata.get("tags") is None:
            source = note.with_tags({"tags": tags + added})
            write_note(filepath, content, note.render(body=note.body, source=source))
        return True
    except (FrontmatterError, OSError, UnicodeError) as exc:
        logger.warning("[ARCHIVE] Пропускаю %s: %s", filepath.name, exc)
        return False


class DateNoteArchiver(threading.Thread):
    """Фоновый планировщик переноса вчерашних и более старых ежедневных заметок."""

    def __init__(self, handler: "TagRouterHandler", interval_seconds: float = 60.0):
        super().__init__(daemon=True, name="DateNoteArchiver")
        self.handler = handler
        self.interval = interval_seconds
        self.stop_event = threading.Event()
        self.trigger_event = threading.Event()

    def stop(self):
        self.stop_event.set()
        self.trigger_event.set()

    def trigger_now(self):
        self.trigger_event.set()

    def run(self):
        logger.info(f"Планировщик ежедневных заметок запущен (проверка каждые {int(self.interval)} сек)")
        while not self.stop_event.is_set():
            try:
                self.run_pass()
            except Exception as e:
                logger.error(f"Ошибка в цикле архивации дат: {e}")
            self.trigger_event.wait(self.interval)
            self.trigger_event.clear()

    def _matches_source(self, filepath: Path, source: str) -> bool:
        vault_root = self.handler.vault_root
        src = source.strip()

        if src == "*":
            return filepath.parent == vault_root
        if src == "**":
            return True

        target_dir = (vault_root / src.strip("/")).resolve()
        return filepath.parent == target_dir or target_dir in filepath.parents

    def run_pass(self):
        with self.handler.lock:
            cfg = dict(self.handler.archive_settings)

        if not cfg.get("enabled"):
            return

        today = date.today()
        now = datetime.now()
        vault_root = self.handler.vault_root
        source = cfg.get("source", "*")
        folder_tpl = cfg.get("folder", "Архив/{file_year}/{file_month}")

        candidates = vault_root.glob("*.md") if source.strip() == "*" else vault_root.rglob("*.md")

        for md_file in candidates:
            resolved = md_file.resolve()

            if not resolved.exists():
                continue
            if self.handler.is_ignored(resolved) or (self.handler.journal and self.handler.journal.restored(resolved)):
                continue
            if not self._matches_source(resolved, source):
                continue

            note_date = parse_strict_note_date(resolved)
            if not note_date:
                continue

            if today <= note_date:
                continue

            try:
                dest_rel = folder_tpl.format(
                    year=now.strftime("%Y"),
                    month=now.strftime("%m"),
                    day=now.strftime("%d"),
                    file_year=note_date.strftime("%Y"),
                    file_month=note_date.strftime("%m"),
                    file_day=note_date.strftime("%d")
                ).strip("/")
            except KeyError as e:
                logger.warning(f"[ARCHIVE] Неизвестный плейсхолдер {e} в date_archive_folder")
                return

            dest_dir = (vault_root / dest_rel).resolve()

            if vault_root not in dest_dir.parents and dest_dir != vault_root:
                continue
            if (dest_dir / ".obsidian").is_dir() or self.handler.is_in_nested_vault(dest_dir / "dummy.md"):
                continue
            if resolved.parent == dest_dir or dest_dir in resolved.parents:
                continue

            self.handler.mark_temp_ignored(resolved)

            if not inject_archive_tags(resolved, note_date):
                continue

            dest_dir.mkdir(parents=True, exist_ok=True)
            new_path = dest_dir / resolved.name

            counter = 1
            while new_path.exists():
                new_path = dest_dir / f"{resolved.stem}_{counter}{resolved.suffix}"
                counter += 1

            rel_old = resolved.relative_to(vault_root)
            self.handler.mark_temp_ignored(new_path)
            shutil.move(str(resolved), str(new_path))
            if self.handler.journal:
                self.handler.journal.record("archive", resolved, new_path)
            logger.info(
                f"[ARCHIVE {note_date.strftime('%d.%m.%Y')} -> +tags] "
                f"{rel_old} -> {new_path.relative_to(vault_root)}"
            )
