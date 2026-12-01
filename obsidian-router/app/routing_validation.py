"""Lint saved routing tables without running any actions."""

import re
from collections import defaultdict
from pathlib import Path

from actions import ACTIONS
from routing_graph import build_routing_graph


def validate_rules(config: Path, vault: Path | None = None) -> dict:
    report = build_routing_graph(config, vault)
    issues = []
    moves = defaultdict(list)

    def add(file: str, line: int, message: str, level: str = "error") -> None:
        issues.append({"file": file, "line": line, "message": message, "level": level})

    for file in report["files"]:
        path = file["path"]
        for diagnostic in file["diagnostics"]:
            add(path, diagnostic["line"], diagnostic["message"])
        for rule in file["rules"]:
            action, line, target = rule["action"], rule["line"], rule["target"].strip()
            if action not in ACTIONS:
                add(path, line, f"Неизвестное действие: {action}")
            elif action in {"template", "apply_template"}:
                if rule.get("ext"):
                    add(path, line, "Шаблон применяется только к Markdown-заметкам по тегам")
                elif not rule.get("template_path"):
                    add(path, line, f"Шаблон не найден: {target or 'имя не указано'}")
            elif action == "rename_regex":
                pattern, separator, replacement = target.partition("=>")
                if not separator or not pattern.strip():
                    add(path, line, "Для переименования задайте паттерн=>замена")
                else:
                    try:
                        re.sub(pattern.strip(), replacement.strip(), "")
                    except (re.error, IndexError) as exc:
                        add(path, line, f"Некорректное регулярное выражение: {exc}")
            elif action == "move":
                try:
                    target.format(year="2000", month="01", day="01")
                except (KeyError, ValueError, IndexError, AttributeError) as exc:
                    add(path, line, f"Некорректная папка назначения: {exc}")
                condition = rule.get("ext") or frozenset(rule.get("tags", []))
                moves[file["source"]].append((path, line, rule["priority"], target, condition))

    for same_source in moves.values():
        ordered = sorted(same_source, key=lambda rule: (
            rule[2], len(rule[4]) if isinstance(rule[4], frozenset) else 0,
        ), reverse=True)
        for index, (path, line, _, target, condition) in enumerate(ordered):
            for winner in ordered[:index]:
                earlier = winner[4]
                masks = (bool(earlier) and earlier.issubset(condition)
                         if isinstance(condition, frozenset) and isinstance(earlier, frozenset)
                         else condition == earlier)
                if masks:
                    if target != winner[3]:
                        add(path, line, f"Перемещение перекрыто правилом {winner[0]}:{winner[1]} → {winner[3]}", "warning")
                    break

    return {"version": 1, "issues": issues, "warnings": report["warnings"]}
