#!/usr/bin/env python3
"""Interactive, dependency-free deployment setup for Obsidian Router."""

from __future__ import annotations

import json
import os
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any


PROJECT_DIR = Path(__file__).resolve().parents[1]
GENERATED_DIR = PROJECT_DIR / "generated"
CONFIGS_DIR = GENERATED_DIR / "configs"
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
    if os.name == "nt":
        options = {
            "1": "windows",
            "2": "docker",
        }
        print("  1. Windows — нативный фоновой процесс и Планировщик заданий")
        print("  2. Docker Compose — контейнеры для основной и вложенных баз")
        choices = "1–2"
    elif sys.platform == "linux":
        options = {
            "1": "linux",
            "2": "docker",
        }
        print("  1. Linux — нативный процесс под systemd --user")
        print("  2. Docker Compose — контейнеры для основной и вложенных баз")
        choices = "1–2"
    else:
        options = {"1": "docker"}
        print("  1. Docker Compose")
        print("Нативный установщик доступен только для Windows и Linux.")
        choices = "1"
    while True:
        answer = input(f"Выберите вариант ({choices}) [1]: ").strip() or "1"
        if answer in options:
            return options[answer]
        print(f"Введите {choices}.")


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
        'routing_note: "_Routing.md"',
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


def main() -> int:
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
    (GENERATED_DIR / "setup.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    if deployment == "docker":
        (GENERATED_DIR / "docker-compose.yaml").write_text(
            docker_compose_text(instances, timezone), encoding="utf-8"
        )

    print("\nКонфигурация сохранена:")
    print(f"  Основная база: {master}")
    for item in nested:
        relative = Path(item["path"]).relative_to(master).as_posix()
        print(f"  Вложенная база: {item['name']} -> {item['path']} (исключение: {relative})")
    print(f"  Профили: {CONFIGS_DIR}")
    if deployment == "windows":
        print("\nСледующий шаг: powershell -ExecutionPolicy Bypass -File .\\deploy\\install_windows.ps1")
    elif deployment == "linux":
        print("\nСледующий шаг: ./deploy/install_linux.sh")
    else:
        print("\nСледующий шаг: docker compose -f generated/docker-compose.yaml up -d --build")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nНастройка отменена.", file=sys.stderr)
        raise SystemExit(130)
