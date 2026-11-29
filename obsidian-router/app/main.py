import os
import time
import logging
from pathlib import Path
from watchdog.observers import Observer

from handler import TagRouterHandler
from archiver import DateNoteArchiver

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)
logger = logging.getLogger("TagRouter")


def main():
    config_path = Path(os.getenv("CONFIG_FILE", "/config/config.yaml"))
    if not config_path.exists():
        logger.error(f"Конфигурационный файл не найден: {config_path}")
        return

    handler = TagRouterHandler(config_path)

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


if __name__ == "__main__":
    main()