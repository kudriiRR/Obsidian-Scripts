#!/usr/bin/env python3
"""Install one systemd --user service per configured vault."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parents[1]
GENERATED_MANIFEST = PROJECT_DIR / "generated" / "setup.json"
MANAGED_SERVICES = PROJECT_DIR / "generated" / "linux-services.json"
VENV_DIR = PROJECT_DIR / ".venv"
PYTHON = VENV_DIR / "bin" / "python"
MAIN_SCRIPT = PROJECT_DIR / "app" / "main.py"


def run(command: list[str]) -> None:
    subprocess.run(command, check=True)


def unit_quote(value: str) -> str:
    """Quote a systemd value only when it needs quoting."""
    escaped = value.replace("%", "%%")
    if not any(char.isspace() or char in '\\"' for char in escaped):
        return escaped
    escaped = escaped.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def configured_files(explicit: list[Path]) -> list[Path]:
    if explicit:
        files = explicit
    elif GENERATED_MANIFEST.is_file():
        manifest = json.loads(GENERATED_MANIFEST.read_text(encoding="utf-8"))
        if manifest.get("deployment") != "linux":
            raise RuntimeError("Сначала запустите deploy/setup.py и выберите Linux systemd.")
        files = [PROJECT_DIR / item["config"] for item in manifest.get("instances", [])]
    elif (PROJECT_DIR / "config.yaml").is_file():
        files = [PROJECT_DIR / "config.yaml"]
    else:
        raise FileNotFoundError(
            "Конфигурации не найдены. Сначала выполните: python3 deploy/setup.py"
        )

    resolved = [Path(path).expanduser().resolve() for path in files]
    missing = [path for path in resolved if not path.is_file()]
    if missing:
        raise FileNotFoundError("Не найдены конфиги:\n" + "\n".join(map(str, missing)))
    return resolved


def service_slug(config: Path, used: set[str]) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_.-]+", "-", config.stem).strip("-.").lower() or "vault"
    base = f"obsidian-router-{slug}"
    candidate = base
    suffix = 2
    while candidate in used:
        candidate = f"{base}-{suffix}"
        suffix += 1
    used.add(candidate)
    return candidate


def write_service(config: Path, service_name: str) -> str:
    unit_dir = Path.home() / ".config" / "systemd" / "user"
    unit_dir.mkdir(parents=True, exist_ok=True)
    unit_path = unit_dir / f"{service_name}.service"
    unit = "\n".join([
        "[Unit]",
        f"Description=Obsidian Router ({service_name})",
        "After=network-online.target",
        "",
        "[Service]",
        "Type=simple",
        f"WorkingDirectory={unit_quote(str(PROJECT_DIR))}",
        f"Environment={unit_quote('CONFIG_FILE=' + str(config))}",
        "Environment=PYTHONUNBUFFERED=1",
        f"ExecStart={unit_quote(str(PYTHON))} {unit_quote(str(MAIN_SCRIPT))}",
        "Restart=on-failure",
        "RestartSec=5s",
        "",
        "[Install]",
        "WantedBy=default.target",
        "",
    ])
    unit_path.write_text(unit, encoding="utf-8")
    return unit_path.name


def main() -> int:
    if sys.version_info < (3, 10):
        raise RuntimeError("Для установки требуется Python 3.10 или новее.")
    if sys.platform != "linux":
        raise RuntimeError("Этот установщик предназначен для Linux с systemd.")

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("configs", nargs="*", type=Path, help="YAML-конфиги (по умолчанию профили мастера настройки)")
    args = parser.parse_args()
    configs = configured_files(args.configs)

    run([sys.executable, "-m", "venv", str(VENV_DIR)])
    run([str(PYTHON), "-m", "pip", "install", "--upgrade", "pip"])
    run([str(PYTHON), "-m", "pip", "install", "-r", str(PROJECT_DIR / "requirements.txt")])
    used: set[str] = set()
    services: list[tuple[str, Path]] = []
    for config in configs:
        service_name = service_slug(config, used)
        unit_name = write_service(config, service_name)
        services.append((unit_name, config))
    run(["systemctl", "--user", "daemon-reload"])
    for unit_name, config in services:
        try:
            run(["systemctl", "--user", "enable", "--now", unit_name])
        except subprocess.CalledProcessError:
            unit_path = Path.home() / ".config" / "systemd" / "user" / unit_name
            print(f"Не удалось запустить {unit_name}. Созданный unit-файл:\n{unit_path.read_text(encoding='utf-8')}", file=sys.stderr)
            print(f"Проверьте подробности: systemctl --user status {unit_name} и journalctl --user -u {unit_name} -n 50", file=sys.stderr)
            raise
        print(f"Установлен {unit_name[:-8]}: {config}")

    current_units = {unit_name for unit_name, _ in services}
    if MANAGED_SERVICES.is_file():
        previous_units = set(json.loads(MANAGED_SERVICES.read_text(encoding="utf-8")))
        for old_unit in previous_units - current_units:
            subprocess.run(["systemctl", "--user", "disable", "--now", old_unit], check=False)
            old_unit_path = Path.home() / ".config" / "systemd" / "user" / old_unit
            old_unit_path.unlink(missing_ok=True)
            print(f"Удалена устаревшая служба {old_unit}")
        if previous_units - current_units:
            run(["systemctl", "--user", "daemon-reload"])
    MANAGED_SERVICES.parent.mkdir(parents=True, exist_ok=True)
    MANAGED_SERVICES.write_text(json.dumps(sorted(current_units), indent=2) + "\n", encoding="utf-8")
    legacy_unit = "obsidian-router.service"
    legacy_unit_path = Path.home() / ".config" / "systemd" / "user" / legacy_unit
    if legacy_unit_path.is_file():
        subprocess.run(["systemctl", "--user", "disable", "--now", legacy_unit], check=False)
        legacy_unit_path.unlink(missing_ok=True)
        run(["systemctl", "--user", "daemon-reload"])
        print("Удалена прежняя одиночная служба obsidian-router.service")
    print("\nУстановка завершена. Логи: journalctl --user -f")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (FileNotFoundError, RuntimeError, subprocess.CalledProcessError, json.JSONDecodeError) as exc:
        print(f"Ошибка установки: {exc}", file=sys.stderr)
        raise SystemExit(1)
