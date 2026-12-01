import logging
import threading
from pathlib import Path
from fnmatch import fnmatch
import yaml
from watchdog.events import FileSystemEventHandler

from actions import ACTIONS
from frontmatter import WRITE_TEMP_PREFIX
from route_files import RoutingFiles
from parsers import (
    extract_all_tags,
    parse_routing_sources,
    resolve_routing_source,
    parse_settings,
)
from templates import strip_tags_from_note

from routing_journal import JOURNAL_DIR, REVERSIBLE, RoutingJournal, fingerprint

logger = logging.getLogger("TagRouter")


class TagRouterHandler(FileSystemEventHandler):
    def __init__(self, config_path: Path, files: RoutingFiles | None = None, *, journal: bool = False):
        with open(config_path, "r", encoding="utf-8") as f:
            cfg = yaml.safe_load(f) or {}

        self.vault_root = Path(cfg.get("vault_path", "/vault")).resolve()
        self.files = files or RoutingFiles()
        self.journal = RoutingJournal(self.vault_root) if journal else None
        self.explain = False
        self.routing_note, self.routing_folder = resolve_routing_source(self.vault_root, cfg)
        self.debounce = float(cfg.get("debounce_seconds", 3.0))
        self.archive_interval = float(cfg.get("date_archive_interval_seconds", 60.0))
        self.ignore_globs: list[str] = cfg.get("ignore_globs", [])
        self.exclude_paths: list[Path] = []
        for relative_path in cfg.get("exclude_paths", []) or []:
            relative = Path(str(relative_path).replace("\\", "/"))
            if relative.is_absolute():
                logger.warning("Пропускаю абсолютный путь в exclude_paths: %s", relative_path)
                continue
            excluded = (self.vault_root / relative).resolve()
            if excluded == self.vault_root or self.vault_root not in excluded.parents:
                logger.warning("Путь исключения должен находиться внутри vault_path: %s", relative_path)
                continue
            self.exclude_paths.append(excluded)

        self.tag_routes: list[dict] = []
        self.ext_routes: list[dict] = []
        self.chain_defs: dict[str, list[str]] = {}
        self.global_settings = parse_settings("")
        self.reload_lock = threading.Lock()
        self.timers: dict[str, threading.Timer] = {}
        self.ignored_paths: set[str] = set()
        self.lock = threading.Lock()
        self.archiver = None

        self.reload_routes()

    @property
    def archive_settings(self) -> dict:
        return self.global_settings

    def reload_routes(self):
        with self.reload_lock:
            self._reload_routes()

    @property
    def routing_source(self) -> Path:
        if self.routing_folder is not None and self.routing_folder.is_dir():
            return self.routing_folder
        return self.routing_note

    def _reload_routes(self):
        source = self.routing_source
        try:
            (new_tag_routes, new_ext_routes, new_chains), new_settings = parse_routing_sources(source)
        except (OSError, UnicodeError):
            logger.exception("Не удалось прочитать правила из %s", source)
            return
        with self.lock:
            self.tag_routes = new_tag_routes
            self.ext_routes = new_ext_routes
            self.chain_defs = new_chains
            self.global_settings = new_settings

        status = "ВКЛ" if new_settings.get("enabled") else "ВЫКЛ"
        chains_count = len(new_chains)
        single_count = sum(1 for r in new_tag_routes if r.get("kind") == "tag")
        chain_rules_count = sum(1 for r in new_tag_routes if r.get("kind") == "chain")

        logger.info(
            f"Настройки обновлены: тегов — {single_count}, "
            f"правил цепочек — {chain_rules_count} (описаний @chain: {chains_count}), "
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

    def is_routing_path(self, path: Path) -> bool:
        return path == self.routing_note or (
            self.routing_folder is not None
            and (path == self.routing_folder or self.routing_folder in path.parents)
        )

    def exclusion_reason(self, filepath: Path) -> str | None:
        resolved = filepath.resolve()
        if resolved.name.startswith(WRITE_TEMP_PREFIX) and resolved.suffix == ".tmp":
            return "Временный файл записи"
        if resolved == self.vault_root / JOURNAL_DIR or self.vault_root / JOURNAL_DIR in resolved.parents:
            return "Служебный каталог роутера"
        if self.is_routing_path(resolved):
            return "Файл конфигурации маршрутизации"
        path_str = resolved.as_posix()
        for pattern in self.ignore_globs:
            if fnmatch(path_str, str(pattern).replace("\\", "/")):
                return f"Подходит под исключение ignore_globs: {pattern}"
        for excluded in self.exclude_paths:
            if excluded == resolved or excluded in resolved.parents:
                return f"Папка исключена в профиле: {excluded.relative_to(self.vault_root)}"
        if self.is_in_nested_vault(resolved):
            return "Файл находится во вложенном хранилище"
        if self.is_in_templates_folder(resolved):
            return "Файл находится в папке шаблонов"
        with self.lock:
            if path_str in self.ignored_paths:
                return "Изменение только что выполнено роутером"
        return None

    def is_ignored(self, filepath: Path) -> bool:
        return self.exclusion_reason(filepath) is not None

    @staticmethod
    def update_journal_stamp(entries: list, path: Path, before, after) -> None:
        for index, (action, source, destination, rule, stamp) in enumerate(entries):
            if destination == path and stamp and stamp == before:
                entries[index] = (action, source, destination, rule, after)

    def apply_rule(self, action_func, path: Path, route: dict, entries: list) -> Path | None:
        before = fingerprint(path) if self.journal else None
        result = action_func(path, self.vault_root, route["target"], self)
        if self.journal:
            after = fingerprint(result) if result else None
            if result == path and before != after:
                self.update_journal_stamp(entries, path, before, after)
            if path != result or before != after:
                stamp = after if route["action"] in REVERSIBLE else None
                entries.append((route["action"], path, result, route, stamp))
        return result

    def mark_temp_ignored(self, path: Path, duration: float = 4.0):
        path_str = path.resolve().as_posix()
        with self.lock:
            self.ignored_paths.add(path_str)
        threading.Timer(duration, lambda: self._unignore(path_str)).start()

    def _unignore(self, path_str: str):
        with self.lock:
            self.ignored_paths.discard(path_str)

    def schedule(self, filepath: Path):
        resolved = filepath.resolve()
        if self.is_routing_path(resolved):
            if resolved not in (self.routing_folder, self.routing_note):
                if resolved.parent != self.routing_folder or resolved.suffix.lower() != ".md":
                    return
            # One debounce timer handles all routing sources, including renames and deletions.
            resolved = self.routing_folder or self.routing_note
        elif self.is_ignored(resolved):
            return

        path_str = str(resolved)
        with self.lock:
            if path_str in self.timers:
                self.timers[path_str].cancel()
            timer = threading.Timer(self.debounce, self.process_file, args=(resolved,))
            timer.daemon = True
            self.timers[path_str] = timer
            timer.start()

    def on_created(self, event):
        path = Path(event.src_path)
        if not event.is_directory or path == self.routing_folder:
            self.schedule(path)

    on_modified = on_created

    def on_deleted(self, event):
        path = Path(event.src_path)
        if self.is_routing_path(path.resolve()):
            self.schedule(path)

    def on_moved(self, event):
        source = Path(event.src_path).resolve()
        target = Path(event.dest_path).resolve()
        if self.is_routing_path(source):
            self.schedule(source)
            if not self.is_routing_path(target):
                return
        if not event.is_directory or self.is_routing_path(target):
            self.schedule(target)

    def process_file(self, resolved: Path):
        with self.lock:
            self.timers.pop(str(resolved), None)

        if self.is_routing_path(resolved):
            if self.explain:
                logger.debug("Файл пропущен: файл конфигурации маршрутизации")
            else:
                self.reload_routes()
            return resolved

        if not self.files.is_file(resolved):
            logger.debug("Файл отсутствует: %s", resolved)
            return resolved

        if reason := self.exclusion_reason(resolved):
            logger.debug("Файл пропущен: %s", reason)
            return resolved
        if self.journal and self.journal.restored(resolved):
            return resolved

        entries = []
        try:
            if resolved.suffix.lower() == ".md":
                return self._process_markdown(resolved, entries)
            return self._process_extension(resolved, entries)
        finally:
            if self.journal:
                for entry in entries:
                    self.journal.record(*entry)

    @staticmethod
    def _route_matches(route: dict, note_tags: set[str]) -> bool:
        required_tags = route.get("tags") or ([route["tag"]] if "tag" in route else [])
        if not required_tags:
            return False
        return all(t in note_tags for t in required_tags)

    def _process_markdown(self, resolved: Path, entries: list) -> Path | None:
        note_tags = extract_all_tags(resolved, self.files)
        if not note_tags:
            logger.debug("Теги для маршрутизации не найдены")
            if not self.explain:
                return resolved
        logger.debug("Теги заметки: %s", ", ".join(sorted(note_tags)))

        with self.lock:
            current_routes = list(self.tag_routes)

        current_path: Path | None = resolved
        move_executed = False
        tags_to_strip: list[str] = []

        # 1. Выполняем все совпавшие правила по убыванию приоритета
        # (цепочки и одиночные теги отсортированы по priority, а при равном priority — по длине цепочки)
        for route in current_routes:
            if not self._route_matches(route, note_tags):
                if self.explain and route["tags"]:
                    required = " + ".join(f"#{tag}" for tag in route["tags"])
                    missing = ", ".join(f"#{tag}" for tag in route["tags"] if tag not in note_tags)
                    logger.debug("Правило %s (%d) пропущено: отсутствуют %s", required, route["priority"], missing)
                continue

            action_name = route["action"]
            route_tags = route.get("tags") or [route["tag"]]

            if action_name == "move":
                if move_executed:
                    if self.explain:
                        logger.debug("Перемещение в %s (%d) пропущено: выбрано более раннее правило move",
                                     route["target"], route["priority"])
                    continue
                move_executed = True

            logger.debug(
                "Правило %s (%d): %s %s",
                " + ".join(f"#{tag}" for tag in route_tags), route["priority"], action_name, route["target"],
            )
            # Если действие само является просто очисткой триггер-тега (или всей цепочки) без других операций
            if action_name == "strip_tag" and (not route["target"] or route["target"].strip() == "-"):
                tags_to_strip.extend(route_tags)
                continue

            action_func = ACTIONS.get(action_name)
            if not action_func:
                label = route.get("chain_name") or f"#{route.get('tag')}"
                logger.warning(f"Неизвестное действие '{action_name}' для правила '{label}'")
                continue

            current_path = self.apply_rule(action_func, current_path, route, entries)
            if current_path is None:
                return  # Файл удален или перемещен в корзину

            if route.get("strip_tag"):
                tags_to_strip.extend(route_tags)

            # После наложения шаблона в заметке могли появиться новые постоянные теги — перечитываем
            if action_name in ("template", "apply_template") and self.files.exists(current_path):
                new_tags = extract_all_tags(current_path, self.files)
                added = new_tags - note_tags
                if added:
                    logger.debug("Добавлены теги: %s", ", ".join(sorted(added)))
                note_tags = new_tags

        # 2. В самом конце цепочки стираем все сработавшие одноразовые теги
        if current_path and self.files.exists(current_path) and tags_to_strip:
            self.mark_temp_ignored(current_path)
            before = fingerprint(current_path) if self.journal else None
            strip_tags_from_note(current_path, set(tags_to_strip), self.files)
            if self.journal:
                after = fingerprint(current_path)
                if after != before:
                    self.update_journal_stamp(entries, current_path, before, after)
                    entries.append(("strip_tag", current_path, current_path, None, None))

        return current_path

    def _process_extension(self, resolved: Path, entries: list) -> Path | None:
        ext = resolved.suffix.lower()
        if not ext:
            return resolved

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
                    if self.explain:
                        logger.debug("Перемещение в %s (%d) пропущено: выбрано более раннее правило move",
                                     route["target"], route["priority"])
                    continue
                move_executed = True

            logger.debug("Правило %s (%d): %s %s", ext, route["priority"], action_name, route["target"])
            action_func = ACTIONS.get(action_name)
            if not action_func:
                logger.warning(f"Неизвестное действие '{action_name}' для расширения {ext}")
                continue

            current_path = self.apply_rule(action_func, current_path, route, entries)
            if current_path is None:
                break
        return current_path
