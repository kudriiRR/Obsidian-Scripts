import argparse
import json
import os
import sys
import time
import logging
from pathlib import Path
from watchdog.observers import Observer
from watchdog.observers.polling import PollingObserver

from handler import TagRouterHandler
from archiver import DateNoteArchiver
from preview import build_scenario, print_preview
from routing_graph import configured_profiles, print_routing_graph, read_profile
from routing_journal import RoutingJournal
from routing_validation import validate_rules

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
logger = logging.getLogger("TagRouter")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Obsidian Router")
    parser.add_argument("--config", type=Path, default=os.getenv("CONFIG_FILE", "/config/config.yaml"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--routing-graph", action="store_true", help="Граф правил хранилища в JSON")
    mode.add_argument("--validate-rules", action="store_true", help="Проверка правил в JSON")
    mode.add_argument("--scenario", action="store_true", help="Сценарий из JSON на stdin")
    mode.add_argument("--routing-journal", action="store_true", help="Последние действия роутера в JSON")
    mode.add_argument("--undo-route", metavar="ID", help="Отмена операции из журнала")
    mode.add_argument("--preview", type=Path, metavar="PATH", help="Предпросмотр файла или папки")
    parser.add_argument("--explain", action="store_true", help="Объяснить пропущенные правила в предпросмотре")
    parser.add_argument("--vault", type=Path, help="Ожидаемый путь к хранилищу для предпросмотра")
    args = parser.parse_args(argv)
    if args.explain and args.preview is None:
        parser.error("--explain используется вместе с --preview")
    config_path = args.config.expanduser()
    if not config_path.is_file():
        logger.error("Файл конфигурации не найден: %s", config_path.resolve())
        return 2

    if args.routing_graph or args.preview is not None or any((
        args.validate_rules, args.scenario, args.routing_journal, args.undo_route,
    )):
        try:
            if args.routing_graph:
                print_routing_graph(config_path, args.vault)
            elif args.preview is not None:
                print_preview(config_path, args.preview, args.vault, explain=args.explain)
            elif args.scenario:
                payload = json.load(sys.stdin)
                if isinstance(payload, list):
                    print(json.dumps({"version": 1, "scenarios": [
                        build_scenario(config_path, scenario, args.vault)["files"][0] for scenario in payload
                    ]}))
                else:
                    print(json.dumps(build_scenario(config_path, payload, args.vault)))
            elif args.validate_rules:
                print(json.dumps(validate_rules(config_path, args.vault)))
            else:
                settings = read_profile(config_path)
                root = Path(settings.get("vault_path", "/vault")).resolve()
                if not root.is_dir() or (args.vault is not None and args.vault.resolve() != root):
                    raise ValueError("Хранилище профиля недоступно или не совпадает с открытым")
                result = []
                journals = configured_profiles(config_path, root, settings)
                for base in journals:
                    journal = RoutingJournal(base)
                    history = journal.history()
                    if args.undo_route:
                        if any(record["id"] == args.undo_route for record in history):
                            result = journal.undo(args.undo_route)
                            break
                    else:
                        result.extend({**record, "scope": base.relative_to(root).as_posix()} for record in history)
                if args.undo_route and not result:
                    raise ValueError("Операция в журнале не найдена")
                if not args.undo_route:
                    result = sorted(result, key=lambda entry: entry["time"], reverse=True)[:100]
                print(json.dumps({"version": 1, "journal": result}))
        except (OSError, ValueError) as exc:
            logger.error("%s", exc)
            return 2
        return 0

    try:
        handler = TagRouterHandler(config_path, journal=True)
    except Exception:
        logger.exception("Не удалось загрузить конфигурацию %s", config_path.resolve())
        return 2

    if not handler.vault_root.is_dir():
        logger.error("Папка хранилища не найдена: %s", handler.vault_root)
        return 2

    if os.getenv("OBSIDIAN_ROUTER_POLLING") == "1" or sys.platform == "android" or os.getenv("TERMUX_VERSION"):
        observer = PollingObserver()
    else:
        observer = Observer()
    observer.schedule(handler, str(handler.vault_root), recursive=True)
    observer.start()

    archiver = DateNoteArchiver(handler, interval_seconds=handler.archive_interval)
    handler.archiver = archiver
    archiver.start()

    logger.info(f"Мониторинг запущен для директории: {handler.vault_root}")

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        logger.info("Остановка мониторинга...")
        archiver.stop()
        observer.stop()
        observer.join()
    return 0


if __name__ == "__main__":
    sys.exit(main())
