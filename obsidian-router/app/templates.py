import re
import calendar
import logging
from pathlib import Path
from datetime import datetime, timedelta
import yaml

from frontmatter import FrontmatterError, normalize_tag_list, split_frontmatter
from parsers import CODE_BLOCK_RE
from route_files import RoutingFiles

logger = logging.getLogger("TagRouter")

# Сортируем от длинных токенов к коротким и заменяем за один проход через regex,
# чтобы исключить повторную подстановку внутри уже заменённых фрагментов
MOMENT_MAP = {
    "YYYY": "%Y",
    "YY": "%y",
    "MMMM": "%B",
    "MMM": "%b",
    "MM": "%m",
    "DD": "%d",
    "dddd": "%A",
    "ddd": "%a",
    "HH": "%H",
    "hh": "%I",
    "mm": "%M",
    "ss": "%S",
    "A": "%p",
}
MOMENT_TOKEN_RE = re.compile(
    r"(\[[^\]]*\])|(" + "|".join(sorted(MOMENT_MAP.keys(), key=len, reverse=True)) + r")"
)

# Поддержка как {{date}} / {{title}}, так и {date} / {title} (согласно README)
DOUBLE_VAR_RE = re.compile(r"\{\{\s*(title|date|time)(?::([^}]+))?\s*\}\}")
SINGLE_VAR_RE = re.compile(r"(?<!\{)\{\s*(title|date|time|year|month|day)\s*\}(?!\})")

TEMPLATER_TAG_RE = re.compile(r"<%[-_]?\s*(?!\*)(.*?)\s*[-_]?%>", re.DOTALL)
ISO_OFFSET_RE = re.compile(r"^P([+-]?\d+)([DWMY])$", re.IGNORECASE)
ARG_SPLIT_RE = re.compile(r'(?:"[^"]*"|\x27[^\x27]*\x27|[^,]+)')


def moment_to_strftime(fmt: str) -> str:
    def _repl(m: re.Match) -> str:
        literal = m.group(1)
        if literal is not None:
            # Экранированные в [...] фрагменты Moment.js сохраняем как текст
            return literal[1:-1].replace("%", "%%")
        tok = m.group(2)
        return MOMENT_MAP.get(tok, tok)

    return MOMENT_TOKEN_RE.sub(_repl, fmt)


def format_dt(dt: datetime, fmt: str | None, default_fmt: str = "YYYY-MM-DD") -> str:
    target_fmt = (fmt or default_fmt).strip().strip("\"\x27")
    return dt.strftime(moment_to_strftime(target_fmt))


def _add_months(dt: datetime, months: int) -> datetime:
    month_idx = dt.month - 1 + months
    year = dt.year + month_idx // 12
    month = month_idx % 12 + 1
    max_day = calendar.monthrange(year, month)[1]
    return dt.replace(year=year, month=month, day=min(dt.day, max_day))


def apply_offset(base_dt: datetime, offset_raw: str | None) -> datetime:
    if not offset_raw:
        return base_dt
    off = offset_raw.strip().strip("\"\x27")
    if not off:
        return base_dt

    try:
        days = int(off)
        return base_dt + timedelta(days=days)
    except ValueError:
        pass

    m = ISO_OFFSET_RE.match(off)
    if m:
        val = int(m.group(1))
        unit = m.group(2).upper()
        if unit == "D":
            return base_dt + timedelta(days=val)
        if unit == "W":
            return base_dt + timedelta(weeks=val)
        if unit == "M":
            return _add_months(base_dt, val)
        if unit == "Y":
            return _add_months(base_dt, val * 12)

    return base_dt


def _split_args(args_str: str) -> list[str]:
    if not args_str.strip():
        return []
    parts = ARG_SPLIT_RE.findall(args_str)
    return [p.strip() for p in parts if p.strip()]


def render_templater_expr(
    expr: str, filepath: Path, vault_root: Path, now: datetime, files: RoutingFiles | None = None
) -> str | None:
    files = files or RoutingFiles()
    clean = expr.strip()

    if clean.startswith("tp.file.cursor"):
        return ""

    if clean == "tp.file.title":
        return filepath.stem

    m_folder = re.match(r"^tp\.file\.folder\((.*)\)$", clean)
    if m_folder:
        arg = m_folder.group(1).strip().lower()
        try:
            rel_parent = filepath.parent.relative_to(vault_root)
            if str(rel_parent) == ".":
                return ""
            return str(rel_parent).replace("\\", "/") if arg == "true" else filepath.parent.name
        except ValueError:
            return filepath.parent.name

    m_path = re.match(r"^tp\.file\.path\((.*)\)$", clean)
    if m_path:
        arg = m_path.group(1).strip().lower()
        if arg == "true":
            try:
                return str(filepath.relative_to(vault_root)).replace("\\", "/")
            except ValueError:
                return filepath.name
        return str(filepath)

    m_cdate = re.match(r"^tp\.file\.creation_date\((.*)\)$", clean)
    if m_cdate:
        args = _split_args(m_cdate.group(1))
        fmt = args[0] if args else "YYYY-MM-DD HH:mm"
        try:
            ctime = datetime.fromtimestamp(files.timestamp(filepath, "st_ctime"))
        except Exception:
            ctime = now
        return format_dt(ctime, fmt, "YYYY-MM-DD HH:mm")

    m_mdate = re.match(r"^tp\.file\.last_modified_date\((.*)\)$", clean)
    if m_mdate:
        args = _split_args(m_mdate.group(1))
        fmt = args[0] if args else "YYYY-MM-DD HH:mm"
        try:
            mtime = datetime.fromtimestamp(files.timestamp(filepath, "st_mtime"))
        except Exception:
            mtime = now
        return format_dt(mtime, fmt, "YYYY-MM-DD HH:mm")

    m_now = re.match(r"^tp\.date\.now\((.*)\)$", clean)
    if m_now:
        args = _split_args(m_now.group(1))
        fmt = args[0] if len(args) >= 1 else "YYYY-MM-DD"
        offset = args[1] if len(args) >= 2 else None
        target_dt = apply_offset(now, offset)
        return format_dt(target_dt, fmt, "YYYY-MM-DD")

    m_tom = re.match(r"^tp\.date\.tomorrow\((.*)\)$", clean)
    if m_tom:
        args = _split_args(m_tom.group(1))
        fmt = args[0] if args else "YYYY-MM-DD"
        return format_dt(now + timedelta(days=1), fmt, "YYYY-MM-DD")

    m_yes = re.match(r"^tp\.date\.yesterday\((.*)\)$", clean)
    if m_yes:
        args = _split_args(m_yes.group(1))
        fmt = args[0] if args else "YYYY-MM-DD"
        return format_dt(now - timedelta(days=1), fmt, "YYYY-MM-DD")

    m_wk = re.match(r"^tp\.date\.weekday\((.*)\)$", clean)
    if m_wk:
        args = _split_args(m_wk.group(1))
        fmt = args[0] if len(args) >= 1 else "YYYY-MM-DD"
        weekday_idx = 0
        if len(args) >= 2:
            try:
                weekday_idx = int(args[1].strip("\"\x27"))
            except ValueError:
                weekday_idx = 0
        monday = now - timedelta(days=now.weekday())
        target_dt = monday + timedelta(days=weekday_idx)
        return format_dt(target_dt, fmt, "YYYY-MM-DD")

    return None


def render_template_string(
    text: str, filepath: Path, vault_root: Path, now: datetime | None = None, files: RoutingFiles | None = None
) -> str:
    now = now or datetime.now()
    files = files or RoutingFiles()

    def repl_double(match: re.Match) -> str:
        kind = match.group(1).lower()
        fmt = match.group(2)
        if kind == "title":
            return filepath.stem
        if kind == "date":
            return format_dt(now, fmt, "YYYY-MM-DD")
        if kind == "time":
            return format_dt(now, fmt, "HH:mm")
        return match.group(0)

    def repl_single(match: re.Match) -> str:
        kind = match.group(1).lower()
        if kind == "title":
            return filepath.stem
        if kind == "date":
            return now.strftime("%d.%m.%Y")
        if kind == "time":
            return now.strftime("%H:%M")
        if kind == "year":
            return now.strftime("%Y")
        if kind == "month":
            return now.strftime("%m")
        if kind == "day":
            return now.strftime("%d")
        return match.group(0)

    rendered = DOUBLE_VAR_RE.sub(repl_double, text)
    rendered = SINGLE_VAR_RE.sub(repl_single, rendered)

    def repl_templater(match: re.Match) -> str:
        full_tag = match.group(0)
        expr = match.group(1)
        val = render_templater_expr(expr, filepath, vault_root, now, files)
        if val is None:
            return full_tag
        if full_tag.startswith("<%-") or full_tag.startswith("<%_"):
            val = val.lstrip()
        if full_tag.endswith("-%>") or full_tag.endswith("_%>"):
            val = val.rstrip()
        return val

    return TEMPLATER_TAG_RE.sub(repl_templater, rendered)


def resolve_template_file(
    vault_root: Path, templates_folder: str, template_target: str, files: RoutingFiles | None = None
) -> Path | None:
    files = files or RoutingFiles()
    clean_target = template_target.strip().strip("/")
    if not clean_target:
        return None

    candidates = []
    tpl_dir = (vault_root / templates_folder.strip("/")).resolve()

    for base in (tpl_dir, vault_root):
        p = (base / clean_target).resolve()
        candidates.append(p)
        if not p.suffix:
            candidates.append(p.with_suffix(".md"))

    for cand in candidates:
        if (vault_root in cand.parents or cand == vault_root) and files.is_file(cand):
            return cand

    return None


def apply_template_to_note(
    filepath: Path,
    template_path: Path,
    vault_root: Path,
    files: RoutingFiles | None = None,
) -> bool:
    files = files or RoutingFiles()
    if not files.exists(filepath) or not files.exists(template_path):
        return False

    try:
        note_raw = files.read(filepath).replace("\r\n", "\n").replace("\r", "\n")
        tpl_raw = files.read(template_path).replace("\r\n", "\n").replace("\r", "\n")
    except Exception as e:
        logger.error(f"[TEMPLATE] Ошибка чтения файла/шаблона: {e}")
        return False

    now = datetime.now()
    tpl_rendered = render_template_string(tpl_raw, filepath, vault_root, now, files)

    try:
        template = split_frontmatter(tpl_rendered)
        note = split_frontmatter(note_raw)
    except FrontmatterError as exc:
        logger.warning("[TEMPLATE] Пропускаю %s (шаблон %s): %s", filepath.name, template_path.name, exc)
        return False

    tpl_meta, tpl_body = template.metadata, template.body
    note_meta, note_body = note.metadata, note.body

    marker = f"<!-- tpl:{template_path.stem} -->"
    if marker in note_body:
        logger.debug(f"[TEMPLATE] Шаблон {template_path.name} уже применён к {filepath.name}")
        return False

    merged_meta = dict(tpl_meta)
    for k, v in note_meta.items():
        if k in ("tags", "tag"):
            continue
        merged_meta[k] = v

    tpl_tags = normalize_tag_list(tpl_meta.get("tags")) + normalize_tag_list(tpl_meta.get("tag"))
    note_tags = normalize_tag_list(note_meta.get("tags")) + normalize_tag_list(note_meta.get("tag"))
    merged_meta.pop("tag", None)

    combined_tags: list[str] = []
    seen_lower: set[str] = set()
    for t in tpl_tags + note_tags:
        low = t.lstrip("#").lower()
        if low and low not in seen_lower:
            combined_tags.append(t)
            seen_lower.add(low)

    if combined_tags:
        merged_meta["tags"] = combined_tags

    note_body_clean = note_body.lstrip("\n")
    tpl_body_clean = tpl_body.strip("\n")

    if "{{content}}" in tpl_body_clean:
        final_body = tpl_body_clean.replace("{{content}}", note_body_clean)
    elif note_body_clean.strip():
        final_body = f"{tpl_body_clean}\n\n{note_body_clean}" if tpl_body_clean else note_body_clean
    else:
        final_body = tpl_body_clean

    if final_body:
        final_body = f"\n{final_body}\n{marker}\n"
    else:
        final_body = f"\n{marker}\n"

    if merged_meta or template.source is not None or note.source is not None:
        dumped = yaml.safe_dump(merged_meta, allow_unicode=True, sort_keys=False).strip() if merged_meta else ""
        new_content = f"---\n{dumped}\n---{final_body}" if dumped else final_body.lstrip("\n")
    else:
        new_content = final_body.lstrip("\n")

    try:
        bom = "\ufeff" if note_raw.startswith("\ufeff") else ""
        files.write_template(filepath, bom + new_content)
        return True
    except Exception as e:
        logger.error(f"[TEMPLATE] Ошибка записи {filepath.name}: {e}")
        return False


def strip_tags_from_note(
    filepath: Path, tags_to_remove: set[str] | list[str], files: RoutingFiles | None = None
) -> bool:
    """Удаляет список одноразовых тегов из YAML frontmatter и из тела заметки (вне блоков кода)."""
    files = files or RoutingFiles()
    if not files.exists(filepath) or filepath.suffix.lower() != ".md":
        return False

    targets = {str(tag).strip().lstrip("#").lower() for tag in tags_to_remove}
    targets.discard("")
    if not targets:
        return False

    try:
        content = files.read(filepath)
        note = split_frontmatter(content)
        updates = {}
        for key in ("tags", "tag"):
            tags = normalize_tag_list(note.metadata.get(key))
            filtered = [tag for tag in tags if tag.lstrip("#").lower() not in targets]
            if len(filtered) != len(tags):
                updates[key] = filtered

        alternatives = "|".join(re.escape(tag) for tag in sorted(targets, key=len, reverse=True))
        pattern = re.compile(
            rf"{CODE_BLOCK_RE.pattern}|(?P<tag>(?<!\S)#(?:{alternatives})(?=\s|$|[.,!?;:)]))",
            CODE_BLOCK_RE.flags | re.IGNORECASE,
        )
        body = pattern.sub(lambda match: "" if match.group("tag") else match.group(), note.body)
        if not updates and body == note.body:
            return False

        updated = note.render(body=body, source=note.with_tags(updates))
        files.write(filepath, content, updated)
    except (FrontmatterError, OSError, UnicodeError) as exc:
        logger.warning("[CLEAN_TAG] Пропускаю %s: %s", filepath.name, exc)
        return False

    logger.info("[CLEAN_TAG] Удалены теги %s из %s", sorted(targets), filepath.name)
    return True


def remove_tag_from_note(filepath: Path, tag: str, files: RoutingFiles | None = None) -> bool:
    """Алиас для одиночного удаления тега при вызове из actions.py."""
    return strip_tags_from_note(filepath, {tag}, files)
