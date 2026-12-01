"""Read routing sources across a vault without processing any notes."""

import json
import os
from pathlib import Path

import yaml

from parsers import extract_all_tags, parse_routing_sources, resolve_routing_source
from templates import resolve_template_file


def read_profile(config: Path) -> dict:
    try:
        settings = yaml.safe_load(config.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise ValueError(f"Некорректный YAML в профиле {config.name}") from exc
    if not isinstance(settings, dict):
        raise ValueError(f"Профиль {config.name} должен содержать YAML-объект")
    return settings


def configured_profiles(config: Path, root: Path, settings: dict) -> dict[Path, dict]:
    profiles = {root: settings}
    config = config.resolve()
    generated = config.parent.parent
    manifest = generated / "setup.json"
    if config.parent.name != "configs" or generated.name != "generated" or not manifest.is_file():
        return profiles

    data = json.loads(manifest.read_text(encoding="utf-8"))
    project = generated.parent
    for instance in data.get("instances", []):
        path = (project / instance["config"]).resolve()
        if path.parent != config.parent or not path.is_file() or path == config:
            continue
        child = (project / instance["host_path"]).resolve()
        if child == root or not child.is_relative_to(root) or not child.is_dir():
            continue
        profile = read_profile(path)
        if Path(profile.get("vault_path", "/vault")).resolve() == child:
            profiles[child] = profile
    return profiles


def build_routing_graph(config: Path, vault: Path | None = None) -> dict:
    settings = read_profile(config)
    root = Path(settings.get("vault_path", "/vault")).resolve()
    if vault is not None and vault.resolve() != root:
        raise ValueError(f"Путь профиля не совпадает с открытым хранилищем: {root}")
    if not root.is_dir():
        raise ValueError(f"Папка хранилища не найдена: {root}")

    profiles = configured_profiles(config, root, settings)
    sources: dict[Path, tuple[Path, str]] = {}
    warnings = []

    for base, profile in profiles.items():
        note, folder = resolve_routing_source(base, profile)
        active = folder if folder is not None and folder.is_dir() else note
        sources[active] = (base, "active")

    for directory, subdirs, names in os.walk(root):
        base = Path(directory)
        candidates = []
        if "_Routing" in subdirs:
            candidates.append(base / "_Routing")
        if "_Routing.md" in names:
            candidates.append(base / "_Routing.md")
        for candidate in candidates:
            state = "inactive" if base in profiles else "unconfigured"
            resolved = candidate.resolve()
            if resolved.is_relative_to(root):
                sources.setdefault(resolved, (base, state))
        subdirs[:] = sorted(name for name in subdirs if not name.startswith(".") and name != "_Routing")

    files = {}
    active_settings = {}
    template_tags: dict[Path, list[str]] = {}
    for source, (base, state) in sources.items():
        by_file: dict[Path, dict] = {}
        try:
            _, effective = parse_routing_sources(source, by_file=by_file)
        except (OSError, UnicodeError) as exc:
            warnings.append(f"{source.name}: {exc}")
            continue
        if base == root and state == "active":
            active_settings = effective
        for path, data in by_file.items():
            for rule in data["rules"]:
                if rule.get("ext") or rule["action"] not in ("template", "apply_template"):
                    continue
                template = resolve_template_file(base, effective["templates_folder"], rule["target"])
                if template is None or not template.is_relative_to(root):
                    continue
                if template not in template_tags:
                    template_tags[template] = sorted(extract_all_tags(template))
                rule["template_path"] = template.relative_to(root).as_posix()
                rule["template_tags"] = template_tags[template]

            files.setdefault(path, {
                "path": path.relative_to(root).as_posix() if path.is_relative_to(root) else path.as_posix(),
                "scope": base.relative_to(root).as_posix(),
                "source": source.relative_to(root).as_posix() if source.is_relative_to(root) else source.as_posix(),
                "state": state,
                "effective_settings": effective if state == "active" else {},
                **data,
            })

    return {"version": 1, "files": list(files.values()), "settings": active_settings, "warnings": warnings}


def print_routing_graph(config: Path, vault: Path | None = None) -> None:
    print(json.dumps(build_routing_graph(config, vault)))
