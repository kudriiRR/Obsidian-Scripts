import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

import yaml
from yaml.events import (
    CollectionEndEvent,
    CollectionStartEvent,
    MappingEndEvent,
    MappingStartEvent,
    ScalarEvent,
)
from yaml.tokens import KeyToken, ValueToken


LINE_END = re.compile(r"\r\n|\n|\r")
OPENING = re.compile(r"---[ \t]*(?:\r\n|\n|\r|\Z)")
CLOSING = re.compile(r"(?:(?<=\r)|(?<=\n))---[ \t]*(?:\r\n|\n|\r|\Z)")
WRITE_TEMP_PREFIX = ".obsidian-router-write-"


class FrontmatterError(ValueError):
    pass


def _load_mapping(source: str) -> dict:
    try:
        value = yaml.safe_load(source)
        if value is None and yaml.compose(source) is None:
            return {}
    except (yaml.YAMLError, ValueError, KeyError, OverflowError, RecursionError) as exc:
        raise FrontmatterError(str(exc)) from exc
    if not isinstance(value, dict):
        raise FrontmatterError("блок свойств YAML должен содержать словарь")
    return value


def _node_end(first, events) -> int:
    """Возвращает конец значения без следующего ключа или комментария."""
    end = first.end_mark.index
    if not isinstance(first, CollectionStartEvent):
        return end

    depth = 1
    for event in events:
        if isinstance(event, CollectionStartEvent):
            depth += 1
        elif isinstance(event, CollectionEndEvent):
            depth -= 1
        if isinstance(event, ScalarEvent) or event.start_mark.index < event.end_mark.index:
            end = event.end_mark.index
        if depth == 0:
            return end
    return end


def _format_tags(tags: list[str]) -> str:
    return yaml.safe_dump(tags, allow_unicode=True, default_flow_style=True, width=float("inf")).strip()


@dataclass(frozen=True)
class Frontmatter:
    prefix: str
    source: str | None
    closing: str
    body: str
    metadata: dict
    newline: str

    def render(self, *, body: str, source: str | None = None) -> str:
        if self.source is not None:
            return self.prefix + (self.source if source is None else source) + self.closing + body
        if source is None:
            return self.prefix + body
        return f"{self.prefix}---{self.newline}{source}---{self.newline}{body}"

    def with_tags(self, updates: dict[str, list[str]]) -> str | None:
        if not updates:
            return self.source
        if self.source is None:
            return "".join(f"{key}: {_format_tags(tags)}{self.newline}" for key, tags in updates.items())

        source = self.source
        events = iter(yaml.parse(source))
        root = next((event for event in events if isinstance(event, MappingStartEvent)), None)
        if root is None:
            return source + "".join(f"{key}: {_format_tags(tags)}{self.newline}" for key, tags in updates.items())

        tokens = list(yaml.scan(source))
        values = [token for token in tokens if isinstance(token, ValueToken)]
        edits = {}
        last_value_end = root.end_mark.index

        key_event = next(events)
        while not isinstance(key_event, MappingEndEvent):
            key_end = _node_end(key_event, events)
            value_event = next(events)
            last_value_end = _node_end(value_event, events)
            if isinstance(key_event, ScalarEvent) and key_event.value in updates:
                key = key_event.value
                colon = next((token for token in values
                              if key_end <= token.start_mark.index <= value_event.start_mark.index), None)
                start = colon.end_mark.index if colon else key_end
                # Скаляр с | или > включает перевод строки перед следующим ключом.
                line_breaks = re.search(r"(?:\r\n|\n|\r)+\Z", source[start:last_value_end])
                replacement = " " if colon else ": "
                replacement += _format_tags(updates[key])
                if line_breaks:
                    replacement += line_breaks.group()
                edits[key] = (start, last_value_end, replacement)
            key_event = next(events)

        changes = list(edits.values())
        missing = {key: tags for key, tags in updates.items() if key not in edits}
        if missing:
            if root.flow_style:
                separator = ", " if last_value_end != root.end_mark.index else ""
                fields = ", ".join(f"{key}: {_format_tags(tags)}" for key, tags in missing.items())
                changes.append((last_value_end, last_value_end, separator + fields))
            else:
                indent = next(token.start_mark.column for token in tokens if isinstance(token, KeyToken))
                fields = "".join(f"{' ' * indent}{key}: {_format_tags(tags)}{self.newline}"
                                 for key, tags in missing.items())
                end = key_event.start_mark.index
                if end and source[end - 1] not in "\r\n":
                    fields = self.newline + fields
                changes.append((end, end, fields))

        for start, end, replacement in sorted(changes, reverse=True):
            source = source[:start] + replacement + source[end:]

        # При ссылке на изменённый YAML-якорь другие свойства должны сохранить значения.
        try:
            if _load_mapping(source) == (self.metadata | updates):
                return source
        except (FrontmatterError, RecursionError) as exc:
            raise FrontmatterError("не удалось изменить теги без изменения других свойств") from exc
        raise FrontmatterError("не удалось изменить теги без изменения других свойств")


def split_frontmatter(content: str) -> Frontmatter:
    bom = "\ufeff" if content.startswith("\ufeff") else ""
    start = len(bom)
    opening = OPENING.match(content, start)
    line_end = LINE_END.search(content, start)
    newline = line_end.group() if line_end else "\n"
    if opening is None:
        return Frontmatter(bom, None, "", content[start:], {}, newline)

    closing = CLOSING.search(content, opening.end())
    if closing is None:
        raise FrontmatterError("нет закрывающего разделителя YAML")
    source = content[opening.end():closing.start()]
    metadata = _load_mapping(source)
    return Frontmatter(content[:opening.end()], source, closing.group(), content[closing.end():], metadata, newline)


def normalize_tag_list(raw) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(tag).strip() for tag in raw if str(tag).strip()]
    if isinstance(raw, str):
        return [tag for tag in re.split(r"[,\s]+", raw.strip()) if tag]
    return [str(raw).strip()]


def write_note(filepath: Path, original: str, updated: str) -> None:
    """Публикует готовую версию целиком и пропускает заметку после внешней правки."""
    if updated == original:
        return
    temp_path = None
    try:
        with NamedTemporaryFile(
            dir=filepath.parent, prefix=WRITE_TEMP_PREFIX, suffix=".tmp", delete=False
        ) as output:
            temp_path = Path(output.name)
            output.write(updated.encode("utf-8"))
        if os.name != "nt":
            shutil.copymode(filepath, temp_path)
        if filepath.read_bytes() != original.encode("utf-8"):
            raise OSError("заметка изменилась во время обработки")
        temp_path.replace(filepath)
        temp_path = None
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
