import re
import logging
from pathlib import Path
from datetime import date
import yaml

logger = logging.getLogger("TagRouter")

INLINE_TAG_RE = re.compile(r'(?:^|\s)#([a-zA-Zа-яА-ЯёЁ0-9_/-]+)')
CODE_BLOCK_RE = re.compile(r'```.*?```|`[^`]*`', re.DOTALL)
STRICT_DMY_FILENAME_RE = re.compile(r'^(\d{2})[.-](\d{2})[.-](\d{4})$')

CHECKBOX_ENABLED_RE = re.compile(r'^\s*[-*]\s*\[([xX ])\]\s*date_archive_enabled\b', re.MULTILINE)
KEY_VAL_RE = re.compile(
    r'^\s*(date_archive_enabled|date_archive_source|date_archive_folder|templates_folder)\s*:\s*(.+?)\s*$',
    re.MULTILINE
)

# Маркер определения цепочек вне таблиц:
# @chain ИмяЦепочки: #тег1 + #тег2 + #тег3
# или
# chain: ИмяЦепочки = #тег1, #тег2
CHAIN_DEF_RE = re.compile(
    r'^\s*(?:[-*]\s*)?(?:@chain|chain)\s*:?\s*([^:=\n]+?)\s*[:=]\s*(.+?)\s*$',
    re.IGNORECASE | re.MULTILINE
)


def normalize_tag(tag: str) -> str:
    return str(tag).strip().lstrip("#").lower()


def normalize_chain_name(name: str) -> str:
    return str(name).strip().lstrip("@").lower()


def normalize_ext(ext: str) -> str:
    clean = str(ext).strip().lower()
    if not clean:
        return ""
    return clean if clean.startswith(".") else f".{clean}"


def is_valid_int(val: str) -> bool:
    try:
        int(val)
        return True
    except ValueError:
        return False


def _parse_tag_list_expr(expr: str) -> list[str]:
    """Разбирает выражение тегов вида '#SysAdm + #Теория + #Linux' или '#a, #b'."""
    clean_expr = CODE_BLOCK_RE.sub("", expr)
    raw_parts = re.split(r'[+,&]+|\s+', clean_expr.strip())
    result: list[str] = []
    seen: set[str] = set()
    for part in raw_parts:
        norm = normalize_tag(part)
        if norm and norm not in seen:
            result.append(norm)
            seen.add(norm)
    return result


def parse_chain_definitions(content: str) -> dict[str, list[str]]:
    """
    Парсит определения именованных цепочек (комбинаций тегов) вне таблиц.
    Поддерживаемые форматы:
      @chain SysAdmTheory: #SysAdm + #Теория
      - @chain CodeTheory: #Code + #Теория + #Python
      chain: DevOps = #DevOps, #Docker
    """
    clean_content = CODE_BLOCK_RE.sub("", content)
    chains: dict[str, list[str]] = {}
    for match in CHAIN_DEF_RE.finditer(clean_content):
        raw_name = match.group(1).strip()
        raw_tags = match.group(2).strip()
        cname = normalize_chain_name(raw_name)
        tags = _parse_tag_list_expr(raw_tags)
        if cname and tags:
            chains[cname] = tags
    return chains


def extract_all_tags(filepath: Path) -> set[str]:
    """Извлекает теги из YAML frontmatter и #теги из текста заметки."""
    tags: set[str] = set()
    try:
        content = filepath.read_text(encoding="utf-8")
    except Exception as e:
        logger.debug(f"Ошибка чтения {filepath}: {e}")
        return tags

    body = content
    if content.startswith("---"):
        parts = content.split("---", 2)
        if len(parts) >= 3:
            try:
                meta = yaml.safe_load(parts[1]) or {}
                if isinstance(meta, dict):
                    fm_tags = meta.get("tags") or meta.get("tag") or []
                    if isinstance(fm_tags, str):
                        fm_tags = [t for t in re.split(r'[,\s]+', fm_tags) if t]
                    if isinstance(fm_tags, list):
                        for t in fm_tags:
                            if t:
                                tags.add(normalize_tag(str(t)))
            except Exception as e:
                logger.debug(f"Ошибка YAML в {filepath.name}: {e}")
            body = parts[2]

    clean_body = CODE_BLOCK_RE.sub("", body)
    for match in INLINE_TAG_RE.finditer(clean_body):
        tags.add(normalize_tag(match.group(1)))

    return tags


def parse_routing_tables(filepath: Path) -> tuple[list[dict], list[dict], dict[str, list[str]]]:
    """
    Парсит таблицы маршрутизации и определения цепочек в _Routing.md:
    1) Таблицу тегов (заголовок 'Тег' / 'Tag')
    2) Таблицу цепочек (заголовок 'Цепочка' / 'Chain' / 'Chains')
       В первой колонке может быть имя цепочки (описанной через @chain)
       ИЛИ прямая комбинация тегов через '+' (например: #SysAdm + #Теория)
    3) Таблицу расширений (заголовок 'Расширение' / 'Extension' / 'Ext')
    """
    return parse_routing_sources(filepath)[0]


def parse_routing_sources(
    path: Path,
) -> tuple[tuple[list[dict], list[dict], dict[str, list[str]]], dict]:
    """Read each source once, then resolve named chains across all sources."""
    files = sorted(
        (file for file in path.iterdir() if file.is_file() and file.suffix.lower() == ".md"),
        key=lambda file: (file.name.casefold(), file.name),
    ) if path.is_dir() else [path]
    contents = []
    for file in files:
        try:
            contents.append(file.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            continue

    chains: dict[str, list[str]] = {}
    for content in contents:
        chains.update(parse_chain_definitions(content))

    tag_routes: list[dict] = []
    ext_routes: list[dict] = []
    settings = parse_settings("")
    for content in contents:
        tags, extensions = parse_tables(content, chains)
        tag_routes.extend(tags)
        ext_routes.extend(extensions)
        settings.update(parse_settings(content, defaults=False))

    tag_routes.sort(key=lambda route: (route["priority"], len(route.get("tags", []))), reverse=True)
    ext_routes.sort(key=lambda route: route["priority"], reverse=True)
    return (tag_routes, ext_routes, chains), settings


def parse_tables(content: str, chain_defs: dict[str, list[str]]) -> tuple[list[dict], list[dict]]:
    tag_routes: list[dict] = []
    ext_routes: list[dict] = []
    current_mode = "tag"

    for line in content.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|") or not stripped.endswith("|"):
            continue

        raw_cols = stripped.strip("|").split("|")
        if len(raw_cols) < 3:
            continue

        col0 = raw_cols[0].strip()
        col1 = raw_cols[1].strip()

        # Проверяем заголовок таблицы для переключения режима
        if not is_valid_int(col1):
            header_key = col0.lower()
            if header_key in ("расширение", "расширения", "extension", "extensions", "ext"):
                current_mode = "ext"
            elif header_key in ("цепочка", "цепочки", "chain", "chains", "комбинация"):
                current_mode = "chain"
            elif header_key in ("тег", "теги", "tag", "tags"):
                current_mode = "tag"
            continue

        if not col0:
            continue

        prio = int(col1)
        strip_trigger = False

        if len(raw_cols) == 3:
            action_type = "move"
            target = raw_cols[2].strip()
        else:
            action_type = raw_cols[2].strip().lower() or "move"
            target = raw_cols[3]
            if target.startswith(" "):
                target = target[1:]
            if target.endswith(" "):
                target = target[:-1]

            if len(raw_cols) >= 5:
                flag_str = raw_cols[4].strip().lower()
                if flag_str in ("true", "yes", "1", "да", "+", "x", "[x]", "clean", "once"):
                    strip_trigger = True

        # Поддержка суффикса _clean у любого действия (например: move_clean, apply_template_clean)
        if action_type.endswith("_clean") and action_type != "strip_tag":
            action_type = action_type[:-6]
            strip_trigger = True

        if current_mode == "ext":
            ext_val = normalize_ext(col0)
            if ext_val:
                ext_routes.append({
                    "ext": ext_val,
                    "priority": prio,
                    "action": action_type,
                    "target": target
                })
        elif current_mode == "chain":
            # Разрешаем либо ссылку на именованную цепочку (@chain Name: ...),
            # либо прямую запись комбинации через '+' прямо в ячейке
            cname = normalize_chain_name(col0)
            if "+" in col0 or "," in col0 or "&" in col0:
                req_tags = _parse_tag_list_expr(col0)
                display_name = " + ".join(f"#{t}" for t in req_tags)
            elif cname in chain_defs:
                req_tags = chain_defs[cname]
                display_name = col0.strip()
            else:
                logger.warning(f"Цепочка '{col0}' не найдена среди определений @chain и не содержит '+'")
                continue

            if req_tags:
                tag_routes.append({
                    "kind": "chain",
                    "chain_name": display_name,
                    "tags": req_tags,
                    "priority": prio,
                    "action": action_type,
                    "target": target,
                    "strip_tag": strip_trigger
                })
        else:
            # В обычной таблице тегов тоже поддержим '+' на случай быстрой записи
            if "+" in col0:
                req_tags = _parse_tag_list_expr(col0)
                if req_tags:
                    tag_routes.append({
                        "kind": "chain",
                        "chain_name": " + ".join(f"#{t}" for t in req_tags),
                        "tags": req_tags,
                        "priority": prio,
                        "action": action_type,
                        "target": target,
                        "strip_tag": strip_trigger
                    })
            else:
                norm_t = normalize_tag(col0)
                tag_routes.append({
                    "kind": "tag",
                    "tag": norm_t,
                    "tags": [norm_t],
                    "priority": prio,
                    "action": action_type,
                    "target": target,
                    "strip_tag": strip_trigger
                })

    return tag_routes, ext_routes


def parse_global_settings(filepath: Path) -> dict:
    try:
        return parse_settings(filepath.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError):
        return parse_settings("")


def parse_settings(content: str, *, defaults: bool = True) -> dict:
    settings = {
        "enabled": False,
        "source": "*",
        "folder": "Архив/{file_year}/{file_month}",
        "templates_folder": "Templates",
    } if defaults else {}

    cb_match = CHECKBOX_ENABLED_RE.search(content)
    if cb_match:
        settings["enabled"] = cb_match.group(1).lower() == "x"

    for match in KEY_VAL_RE.finditer(content):
        key = match.group(1).strip()
        val = match.group(2).strip().strip("\"'")
        if key == "date_archive_enabled":
            settings["enabled"] = val.lower() in ("true", "yes", "1", "on", "да")
        elif key == "date_archive_source" and val:
            settings["source"] = val
        elif key == "date_archive_folder" and val:
            settings["folder"] = val.strip("/")
        elif key == "templates_folder" and val:
            settings["templates_folder"] = val.strip("/")

    return settings


def parse_strict_note_date(filepath: Path) -> date | None:
    """Возвращает date, только если имя файла строго 11.11.2026.md или 11-11-2026.md."""
    m = STRICT_DMY_FILENAME_RE.match(filepath.stem)
    if not m:
        return None
    day, month, year = map(int, m.groups())
    try:
        return date(year, month, day)
    except ValueError:
        return None
