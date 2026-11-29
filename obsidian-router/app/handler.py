import logging
import threading
from pathlib import Path
from fnmatch import fnmatch
import yaml
from watchdog.events import FileSystemEventHandler

from actions import ACTIONS
from parsers import (
    extract_all_tags,
    parse_routing_tables,
    parse_global_settings,
)
from templates import remove_tag_from_note

logger = logging.getLogger("TagRouter")


class TagRouterHandler(FileSystemEventHandler):
    def __init__(self, config_path: Path):
        with open(config_path, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}

        self.vault_root = Path(cfg.get("vault_path", "/vault")).resolve()
        self.routing_note = (self.vault_root / cfg.get("routing_note", "_Routing.md")).resolve()
        self.debounce = float(cfg.get("debounce_seconds", 3.0))
        self.archive_interval = float(cfg.get("date_archive_interval_seconds", 60.0))
        self.ignore_globs: list[str] = cfg.get("ignore_globs", [])

        self.tag_routes: list[dict] = []
        self.ext_routes: list[dict] = []
        self.global_settings: dict = {}
        self.timers: dict[str, threading.Timer] = {}
        self.ignored_paths: set[str] = set()
        self.lock = threading.Lock()
        self.archiver = None

        self.reload_routes()

    @property
    def archive_settings(self) -> dict:
        return self.global_settings

    def reload_routes(self):
        new_tag_routes, new_ext_routes = parse_routing_tables(self.routing_note)
        new_settings = parse_global_settings(self.routing_note)
        with self.lock:
            self.tag_routes = new_tag_routes
            self.ext_routes = new_ext_routes
            self.global_settings = new_settings

        status = "ВКЛ" if new_settings.get("enabled") else "ВЫКЛ"
        logger.info(
            f"Настройки обновлены: тегов — {len(new_tag_routes)}, "
            f"расширений — {len(new_ext_routes)} | "
            f"шаблоны: '{new_settings.get('templates_folder')}' | "
            f"архивация дат — {status}"
        )
        if new_settings.get("enabled") and self.archiver is not None:
            self.archiver.trigger_now()

    def is_in_nested_vault(self, filepath: Path) -> bool:
        current = filepath.parent
        while current != self.vault_root and self.vault_root in current.parents:
            if (current / ".obsidian").is_dir():
                return True
            current = current.parent
        return False

    def is_in_templates_folder(self, filepath: Path) -> bool:
        """Автоматически защищает папку шаблонов от случайного перемещения самих шаблонов."""
        with self.lock:
            tpl_rel = self.global_settings.get("templates_folder", "Templates")
        if not tpl_rel:
            return False
        tpl_dir = (self.vault_root / tpl_rel.strip("/")).resolve()
        return filepath.parent == tpl_dir or tpl_dir in filepath.parents

    def is_ignored(self, filepath: Path) -> bool:
        path_str = str(filepath)
        for pattern in self.ignore_globs:
            if fnmatch(path_str, pattern):
                return True
        if self.is_in_nested_vault(filepath):
            return True
        if filepath != self.routing_note and self.is_in_templates_folder(filepath):
            return True
        with self.lock:
            return path_str in self.ignored_paths

    def mark_temp_ignored(self, path: Path, duration: float = 4.0):
        path_str = str(path.resolve())
        with self.lock:
            self.ignored_paths.add(path_str)
        threading.Timer(duration, lambda: self._unignore(path_str)).start()

    def _unignore(self, path_str: str):
        with self.lock:
            self.ignored_paths.discard(path_str)

    def schedule(self, filepath: Path):
        resolved = filepath.resolve()
        if resolved != self.routing_note and self.is_ignored(resolved):
            return

        path_str = str(resolved)
        with self.lock:
            if path_str in self.timers:
                self.timers[path_str].cancel()
            timer = threading.Timer(self.debounce, self.process_file, args=(resolved,))
            self.timers[path_str] = timer
            timer.start()

    def on_created(self, event):
        if not event.is_directory:
            self.schedule(Path(event.src_path))

    def on_modified(self, event):
        if not event.is_directory:
            self.schedule(Path(event.src_path))

    def on_moved(self, event):
        if not event.is_directory:
            self.schedule(Path(event.dest_path))

    def process_file(self, resolved: Path):
        with self.lock:
            self.timers.pop(str(resolved), None)

        if not resolved.exists():
            return

        if resolved == self.routing_note:
            self.reload_routes()
            return

        if self.is_ignored(resolved):
            return

        if resolved.suffix.lower() == ".md":
            self._process_markdown(resolved)
        else:
            self._process_extension(resolved)

    def _process_markdown(self, resolved: Path):
        note_tags = extract_all_tags(resolved)
        if not note_tags:
            return

        with self.lock:
            current_routes = list(self.tag_routes)

        current_path: Path | None = resolved
        move_executed = False
        tags_to_strip: list[str] = []

        # 1. Выполняем все совпавшие правила по убыванию приоритета
        # (например: применить шаблон -> переименовать -> переместить)
        for route in current_routes:
            if route["tag"] not in note_tags:
                continue

            action_name = route["action"]
            if action_name == "move":
                if move_executed:
                    continue
                move_executed = True

            # Если действие само является просто очисткой триггер-тега без других операций
            if action_name == "strip_tag" and (not route["target"] or route["target"].strip() == "-"):
                tags_to_strip.append(route["tag"])
                continue

            action_func = ACTIONS.get(action_name)
            if not action_func:
                logger.warning(f"Неизвестное действие '{action_name}' для тега #{route['tag']}")
                continue

            current_path = action_func(current_path, self.vault_root, route["target"], self)
            if current_path is None:
                return  # Файл удален или перемещен в корзину

            if route.get("strip_tag"):
                tags_to_strip.append(route["tag"])

            # После наложения шаблона в заметке могли появиться новые постоянные теги — перечитываем
            if action_name in ("template", "apply_template") and current_path.exists():
                note_tags = extract_all_tags(current_path)

        # 2. В самом конце цепочки стираем все сработавшие одноразовые теги
        # (чтобы один триггер-тег мог запустить сразу и template, и move!)
        if current_path and current_path.exists() and tags_to_strip:
            self.mark_temp_ignored(current_path)
            seen_strip = set()
            for t in tags_to_strip:
                if t not in seen_strip:
                    remove_tag_from_note(current_path, t)
                    seen_strip.add(t)

    def _process_extension(self, resolved: Path):
        ext = resolved.suffix.lower()
        if not ext:
            return

        with self.lock:
            current_ext_routes = list(self.ext_routes)

        current_path: Path | None = resolved
        move_executed = False

        for route in current_ext_routes:
            if route["ext"] != ext:
                continue

            action_name = route["action"]
            if action_name == "move":
                if move_executed:
                    continue
                move_executed = True

            action_func = ACTIONS.get(action_name)
            if not action_func:
                logger.warning(f"Неизвестное действие '{action_name}' для расширения {ext}")
                continue

            current_path = action_func(current_path, self.vault_root, route["target"], self)
            if current_path is None:
                break