#!/usr/bin/env python3
"""Interactive, dependency-free deployment setup for Obsidian Router."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path
from typing import Any


PROJECT_DIR = Path(__file__).resolve().parents[1]
GENERATED_DIR = PROJECT_DIR / "generated"
CONFIGS_DIR = GENERATED_DIR / "configs"
MANIFEST_PATH = GENERATED_DIR / "setup.json"
BASE_IGNORE_GLOBS = [
    "*/.obsidian/*",
    "*/.trash/*",
    "*/.git/*",
    "*.tmp",
    "*/_Routing-*",
    "*/Templates/*",
]


def prompt(text: str, default: str | None = None) -> str:
    suffix = f" [{default}]" if default else ""
    while True:
        answer = input(f"{text}{suffix}: ").strip()
        if answer:
            return answer
        if default is not None:
            return default


def choose_deployment() -> str:
    print("\nКак запускать роутер на этой машине?")
    if sys.platform == "android" or os.getenv("TERMUX_VERSION"):
        print("  Android (Termux) — запуск в терминале")
        return "android"

    options = [("terminal", "Запуск в терминале")]
    if os.name == "nt":
        options.append(("windows", "Фоновый запуск через Планировщик заданий"))
    elif sys.platform == "linux":
        options.append(("linux", "Фоновый запуск через systemd --user"))
    options.append(("docker", "Docker Compose"))
    return options[choose_option([label for _, label in options])][0]


def choose_option(labels: list[str], default: int = 1) -> int:
    for number, label in enumerate(labels, start=1):
        print(f"  {number}. {label}")
    while True:
        answer = input(f"Выберите вариант [{default}]: ").strip() or str(default)
        if answer.isascii() and answer.isdecimal() and len(answer) <= len(str(len(labels))):
            number = int(answer)
            if 1 <= number <= len(labels):
                return number - 1
        print(f"Введите число от 1 до {len(labels)}.")


def ask_directory(prompt_text: str) -> Path:
    while True:
        raw_path = prompt(prompt_text)
        path = Path(raw_path.strip('"')).expanduser()
        try:
            resolved = path.resolve(strict=True)
        except OSError:
            print(f"Папка не найдена: {path}")
            continue
        if not resolved.is_dir():
            print(f"Это не папка: {resolved}")
            continue
        return resolved


def make_slug(value: str, fallback: str) -> str:
    normalized = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", normalized).strip("-").lower()
    return slug or fallback


def collect_nested_bases(master: Path) -> list[dict[str, str]]:
    print("\nДобавьте вложенные Obsidian-базы, если они находятся внутри основной базы.")
    print("Для завершения оставьте название пустым.")
    nested: list[dict[str, str]] = []
    used_slugs = {"master"}

    while True:
        name = input("Название вложенной базы (Enter — закончить): ").strip()
        if not name:
            break
        path = ask_directory("Полный путь к папке вложенной базы")
        if path == master or not path.is_relative_to(master):
            print("Вложенная база должна находиться внутри основной базы.")
            continue
        if any(path == Path(item["path"]) or path in Path(item["path"]).parents
               or Path(item["path"]) in path.parents for item in nested):
            print("Пути вложенных баз не должны пересекаться.")
            continue

        slug = make_slug(name, f"nested-{len(nested) + 1}")
        original_slug = slug
        suffix = 2
        while slug in used_slugs:
            slug = f"{original_slug}-{suffix}"
            suffix += 1
        used_slugs.add(slug)
        nested.append({"name": name, "slug": slug, "path": str(path)})

    return nested


def yaml_quote(value: str) -> str:
    # JSON double-quoted strings are valid YAML scalars and escape Windows paths safely.
    return json.dumps(value, ensure_ascii=False)


def config_text(vault_path: str, excluded_paths: list[str] | None = None) -> str:
    excluded_paths = excluded_paths or []
    lines = [
        f"vault_path: {yaml_quote(vault_path)}",
        "debounce_seconds: 2.0",
        "date_archive_interval_seconds: 60.0",
        "ignore_globs:",
        *[f"  - {yaml_quote(pattern)}" for pattern in BASE_IGNORE_GLOBS],
    ]
    if excluded_paths:
        lines.append("exclude_paths:")
        lines.extend(f"  - {yaml_quote(path)}" for path in excluded_paths)
    return "\n".join(lines) + "\n"


def write_configs(deployment: str, master: Path, nested: list[dict[str, str]]) -> list[dict[str, Any]]:
    CONFIGS_DIR.mkdir(parents=True, exist_ok=True)
    docker_mode = deployment == "docker"
    master_exclusions = [Path(item["path"]).relative_to(master).as_posix() for item in nested]
    instances: list[dict[str, Any]] = [
        {"name": "master", "config": "generated/configs/master.yaml", "host_path": str(master)}
    ]
    (CONFIGS_DIR / "master.yaml").write_text(
        config_text("/vault" if docker_mode else master.as_posix(), master_exclusions),
        encoding="utf-8",
    )

    for item in nested:
        config_name = f"{item['slug']}.yaml"
        item["config"] = f"generated/configs/{config_name}"
        (CONFIGS_DIR / config_name).write_text(
            config_text("/vault" if docker_mode else Path(item["path"]).as_posix()),
            encoding="utf-8",
        )
        instances.append({
            "name": item["slug"],
            "config": item["config"],
            "host_path": item["path"],
        })
    return instances


def docker_compose_text(instances: list[dict[str, Any]], timezone: str) -> str:
    lines = ["services:"]
    for index, instance in enumerate(instances):
        service = f"router-{instance['name']}"
        lines.append(f"  {service}:")
        if index == 0:
            lines.extend(["    build:", "      context: .."])
        else:
            lines.extend(["    depends_on:", "      - router-master"])
        lines.extend([
            "    image: obsidian-router:local",
            "    restart: unless-stopped",
            "    environment:",
            f"      TZ: {yaml_quote(timezone)}",
            '      CONFIG_FILE: "/config/config.yaml"',
        ])
        if os.name != "nt" and hasattr(os, "getuid"):
            lines.append(f'    user: "{os.getuid()}:{os.getgid()}"')
        lines.extend([
            "    volumes:",
            "      - type: bind",
            f"        source: {yaml_quote(Path(instance['host_path']).as_posix())}",
            "        target: /vault",
            "        bind:",
            "          create_host_path: false",
            "      - type: bind",
            f"        source: {yaml_quote('./' + instance['config'].split('/', 1)[1])}",
            "        target: /config/config.yaml",
            "        read_only: true",
        ])
    return "\n".join(lines) + "\n"


def create_starter_rules(vault: Path) -> None:
    folder = vault / "_Routing"
    if (vault / "_Routing.md").exists() or folder.exists():
        return
    if choose_option([
        "Создать заготовку _Routing/Правила.md",
        "Оставить хранилище без изменений",
    ]):
        return
    try:
        folder.mkdir()
        with (folder / "Правила.md").open("x", encoding="utf-8") as file:
            file.write(
                "# Правила Obsidian Router\n\n"
                "| Тег | Приоритет | Действие | Параметр |\n"
                "| --- | ---: | --- | --- |\n"
            )
    except OSError as error:
        print(f"Не удалось создать заготовку правил: {error}")


def configure() -> int:
    print("=== Настройка Obsidian Router ===")
    deployment = choose_deployment()
    master = ask_directory("Полный путь к основной базе")
    nested = collect_nested_bases(master)

    timezone = "Europe/Moscow"
    if deployment == "docker":
        timezone = prompt("Часовой пояс контейнера (IANA, например Europe/Moscow)", timezone)

    instances = write_configs(deployment, master, nested)
    manifest = {
        "deployment": deployment,
        "master_path": str(master),
        "nested_bases": nested,
        "instances": instances,
        "timezone": timezone,
    }
    GENERATED_DIR.mkdir(parents=True, exist_ok=True)
    MANIFEST_PATH.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    if deployment == "docker":
        (GENERATED_DIR / "docker-compose.yaml").write_text(
            docker_compose_text(instances, timezone), encoding="utf-8"
        )

    create_starter_rules(master)

    print("\nКонфигурация сохранена:")
    print(f"  Основная база: {master}")
    for item in nested:
        relative = Path(item["path"]).relative_to(master).as_posix()
        print(f"  Вложенная база: {item['name']} -> {item['path']} (исключение: {relative})")
    print(f"  Профили: {CONFIGS_DIR}")
    if deployment == "windows":
        print("\nСледующий шаг: powershell -ExecutionPolicy Bypass -File .\\deploy\\install_windows.ps1")
    elif deployment == "linux":
        print("\nСледующий шаг: bash deploy/install_linux.sh")
    elif deployment == "docker":
        print("\nСледующий шаг: docker compose -f generated/docker-compose.yaml up -d --build")
    else:
        print("\nЗапустите профиль из терминального меню (deploy/setup.py --menu).")
    return 0


def run_profile(manifest: dict) -> None:
    instances = manifest["instances"]
    index = choose_option([item["host_path"] for item in instances] + ["Назад"])
    if index == len(instances):
        return
    config_path = PROJECT_DIR / instances[index]["config"]
    python = profile_python()
    if python is None:
        return

    env = os.environ.copy()
    if manifest["deployment"] == "android":
        env["OBSIDIAN_ROUTER_POLLING"] = "1"
    print("Для остановки нажмите Ctrl+C.", flush=True)
    with subprocess.Popen(
        [python, str(PROJECT_DIR / "deploy/run_instance.py"), "--config", str(config_path)],
        env=env,
    ) as process:
        try:
            exit_code = process.wait()
        except KeyboardInterrupt:
            exit_code = process.wait()
    if exit_code not in (0, 130, -2):
        print(f"Роутер завершился с кодом {exit_code}.")


def profile_python() -> str | None:
    venv = PROJECT_DIR / ".venv"
    venv_python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    python = str(venv_python) if venv_python.is_file() else sys.executable
    dependencies = subprocess.run(
        [python, "-c", "import watchdog, yaml"], capture_output=True
    )
    if dependencies.returncode == 0:
        return python

    print("Для запуска требуются watchdog и PyYAML.")
    if choose_option(["Установить зависимости в .venv", "Назад"]):
        return None
    if not venv_python.is_file() and not run_deployment([sys.executable, "-m", "venv", str(venv)]):
        return None
    if run_deployment([str(venv_python), "-m", "pip", "install", "-r", "requirements.txt"]):
        return str(venv_python)
    return None


def menu() -> int:
    while True:
        print("\n=== Obsidian Router ===")
        manifest = None
        if MANIFEST_PATH.is_file():
            try:
                manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
            except (OSError, ValueError) as error:
                print(f"Не удалось прочитать сохранённую настройку: {error}")

        labels = ["Настроить хранилища"]
        actions = [configure]
        if manifest and manifest.get("instances") and manifest.get("deployment") != "docker":
            labels.append("Запустить профиль в терминале")
            actions.append(lambda: run_profile(manifest))
            if manifest["deployment"] == "linux" and sys.platform == "linux":
                labels.append("Установить или обновить службы systemd")
                actions.append(lambda: run_deployment([sys.executable, "deploy/install_linux.py"]))
            elif manifest["deployment"] == "windows" and os.name == "nt":
                labels.append("Установить или обновить фоновые задачи Windows")
                actions.append(lambda: run_deployment([
                    "powershell", "-ExecutionPolicy", "Bypass", "-File", "deploy/install_windows.ps1",
                ]))
        choice = choose_option(labels + ["Выход"], default=2 if len(actions) > 1 else 1)
        if choice == len(actions):
            return 0
        actions[choice]()


def run_deployment(command: list[str]) -> bool:
    try:
        result = subprocess.run(command, cwd=PROJECT_DIR)
    except OSError as error:
        print(f"Не удалось запустить команду: {error}")
        return False
    if result.returncode:
        print(f"Команда завершилась с кодом {result.returncode}.")
    return result.returncode == 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Настройка Obsidian Router")
    parser.add_argument("--menu", action="store_true", help="Открыть терминальное меню")
    args = parser.parse_args()
    return menu() if args.menu else configure()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (KeyboardInterrupt, EOFError):
        print("\nНастройка отменена.", file=sys.stderr)
        raise SystemExit(130)
