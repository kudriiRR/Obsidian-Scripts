import argparse
import os
import sys
import time
import logging
from pathlib import Path
from watchdog.observers import Observer
from watchdog.observers.polling import PollingObserver

from handler import TagRouterHandler
from archiver import DateNoteArchiver
from preview import print_preview
from routing_graph import print_routing_graph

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
    mode.add_argument("--preview", type=Path, metavar="PATH", help="Предпросмотр файла или папки")
    parser.add_argument("--vault", type=Path, help="Ожидаемый путь к хранилищу для предпросмотра")
    args = parser.parse_args(argv)
    config_path = args.config.expanduser()
    if not config_path.is_file():
        logger.error("Файл конфигурации не найден: %s", config_path.resolve())
        return 2

    if args.routing_graph:
        try:
            print_routing_graph(config_path, args.vault)
        except (OSError, ValueError) as exc:
            logger.error("Не удалось прочитать правила для графа: %s", exc)
            return 2
        return 0

    if args.preview is not None:
        try:
            print_preview(config_path, args.preview, args.vault)
        except Exception as exc:
            logger.error("Не удалось выполнить предпросмотр: %s", exc)
            return 2
        return 0

    try:
        handler = TagRouterHandler(config_path)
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
