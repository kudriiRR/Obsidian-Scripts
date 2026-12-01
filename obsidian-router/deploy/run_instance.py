#!/usr/bin/env python3
"""Run one router instance with an explicit config file."""

from __future__ import annotations

import argparse
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import runpy
import sys


PROJECT_DIR = Path(__file__).resolve().parents[1]
MAIN_SCRIPT = PROJECT_DIR / "app" / "main.py"


def main() -> int:
    parser = argparse.ArgumentParser(description="Start one Obsidian Router instance")
    parser.add_argument("--config", required=True, type=Path, help="Path to the instance YAML config")
    parser.add_argument("--log-dir", type=Path, help="Optional directory for rotating log files")
    args = parser.parse_args()

    config_path = args.config.expanduser().resolve()
    if not config_path.is_file():
        print(f"Config file not found: {config_path}", file=sys.stderr)
        return 2

    os.environ["CONFIG_FILE"] = str(config_path)
    os.environ.setdefault("PYTHONUNBUFFERED", "1")

    if args.log_dir:
        args.log_dir.mkdir(parents=True, exist_ok=True)
        log_path = args.log_dir / f"{config_path.stem}.log"
        handler = RotatingFileHandler(
            log_path, maxBytes=5_000_000, backupCount=3, encoding="utf-8"
        )
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s [%(levelname)s] %(message)s",
            handlers=[handler],
        )

    sys.path.insert(0, str(MAIN_SCRIPT.parent))
    runpy.run_path(str(MAIN_SCRIPT), run_name="__main__")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
