import os
import sys
import time
import logging
from pathlib import Path
from watchdog.observers import Observer
from watchdog.observers.polling import PollingObserver

from handler import TagRouterHandler
from archiver import DateNoteArchiver

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
logger = logging.getLogger("TagRouter")


def main():
    config_path = Path(os.getenv("CONFIG_FILE", "/config/config.yaml")).expanduser()
    if not config_path.is_file():
        logger.error("Файл конфигурации не найден: %s", config_path.resolve())
        return 2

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
