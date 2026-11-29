import re
import calendar
import logging
from pathlib import Path
from datetime import datetime, timedelta
import yaml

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


def render_templater_expr(expr: str, filepath: Path, vault_root: Path, now: datetime) -> str | None:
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
            ctime = datetime.fromtimestamp(filepath.stat().st_ctime)
        except Exception:
            ctime = now
        return format_dt(ctime, fmt, "YYYY-MM-DD HH:mm")

    m_mdate = re.match(r"^tp\.file\.last_modified_date\((.*)\)$", clean)
    if m_mdate:
        args = _split_args(m_mdate.group(1))
        fmt = args[0] if args else "YYYY-MM-DD HH:mm"
        try:
            mtime = datetime.fromtimestamp(filepath.stat().st_mtime)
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


def render_template_string(text: str, filepath: Path, vault_root: Path, now: datetime | None = None) -> str:
    now = now or datetime.now()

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
        val = render_templater_expr(expr, filepath, vault_root, now)
        if val is None:
            return full_tag
        if full_tag.startswith("<%-") or full_tag.startswith("<%_"):
            val = val.lstrip()
        if full_tag.endswith("-%>") or full_tag.endswith("_%>"):
            val = val.rstrip()
        return val

    return TEMPLATER_TAG_RE.sub(repl_templater, rendered)


def resolve_template_file(vault_root: Path, templates_folder: str, template_target: str) -> Path | None:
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
        if (vault_root in cand.parents or cand == vault_root) and cand.is_file():
            return cand

    return None


def _split_frontmatter(content: str) -> tuple[dict, str, bool]:
    if not content.startswith("---"):
        return {}, content, False
    parts = content.split("---", 2)
    if len(parts) < 3:
        return {}, content, False
    try:
        loaded = yaml.safe_load(parts[1])
        meta = loaded if isinstance(loaded, dict) else {}
    except Exception:
        meta = {}
    return meta, parts[2], True


def _normalize_tag_list(raw) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, list):
        return [str(t).strip() for t in raw if str(t).strip()]
    if isinstance(raw, str):
        return [t.strip() for t in re.split(r"[,\s]+", raw) if t.strip()]
    return [str(raw).strip()]


def apply_template_to_note(
    filepath: Path,
    template_path: Path,
    vault_root: Path,
) -> bool:
    if not filepath.exists() or not template_path.exists():
        return False

    try:
        note_raw = filepath.read_text(encoding="utf-8")
        tpl_raw = template_path.read_text(encoding="utf-8")
    except Exception as e:
        logger.error(f"[TEMPLATE] Ошибка чтения файла/шаблона: {e}")
        return False

    now = datetime.now()
    tpl_rendered = render_template_string(tpl_raw, filepath, vault_root, now)

    tpl_meta, tpl_body, tpl_has_fm = _split_frontmatter(tpl_rendered)
    note_meta, note_body, note_has_fm = _split_frontmatter(note_raw)

    marker = f"<!-- tpl:{template_path.stem} -->"
    if marker in note_body:
        logger.debug(f"[TEMPLATE] Шаблон {template_path.name} уже применён к {filepath.name}")
        return False

    merged_meta = dict(tpl_meta)
    for k, v in note_meta.items():
        if k in ("tags", "tag"):
            continue
        merged_meta[k] = v

    tpl_tags = _normalize_tag_list(tpl_meta.get("tags")) + _normalize_tag_list(tpl_meta.get("tag"))
    note_tags = _normalize_tag_list(note_meta.get("tags")) + _normalize_tag_list(note_meta.get("tag"))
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

    if merged_meta or tpl_has_fm or note_has_fm:
        dumped = yaml.safe_dump(merged_meta, allow_unicode=True, sort_keys=False).strip() if merged_meta else ""
        new_content = f"---\n{dumped}\n---{final_body}" if dumped else final_body.lstrip("\n")
    else:
        new_content = final_body.lstrip("\n")

    try:
        filepath.write_text(new_content, encoding="utf-8")
        return True
    except Exception as e:
        logger.error(f"[TEMPLATE] Ошибка записи {filepath.name}: {e}")
        return False


def strip_tags_from_note(filepath: Path, tags_to_remove: set[str] | list[str]) -> bool:
    """Удаляет список одноразовых тегов из YAML frontmatter и из тела заметки (вне блоков кода)."""
    if not filepath.exists() or filepath.suffix.lower() != ".md":
        return False

    targets = {str(t).strip().lstrip("#").lower() for t in tags_to_remove if str(t).strip()}
    if not targets:
        return False

    try:
        content = filepath.read_text(encoding="utf-8")
    except Exception as e:
        logger.error(f"[CLEAN_TAG] Не удалось прочитать {filepath.name}: {e}")
        return False

    meta, body, has_fm = _split_frontmatter(content)
    changed = False

    if has_fm and meta:
        for key in ("tags", "tag"):
            if key in meta:
                orig_list = _normalize_tag_list(meta[key])
                filtered = [t for t in orig_list if t.lstrip("#").lower() not in targets]
                if len(filtered) != len(orig_list):
                    changed = True
                    if filtered:
                        meta[key] = filtered
                    else:
                        meta.pop(key, None)

    code_blocks: list[str] = []

    def mask_code(m: re.Match) -> str:
        code_blocks.append(m.group(0))
        return f"__CODE_BLOCK_{len(code_blocks) - 1}__"

    masked_body = re.sub(r"```.*?```|`[^`]*`", mask_code, body, flags=re.DOTALL)

    new_body = masked_body
    for target in targets:
        escaped = re.escape(target)
        pattern = re.compile(rf"(^|\s)#{escaped}(?=\s|$|[.,!?;:)])", re.IGNORECASE | re.MULTILINE)
        updated, count = pattern.subn(lambda m: "" if m.group(1) == " " else m.group(1), new_body)
        if count > 0:
            changed = True
            new_body = updated

    if not changed:
        return False

    new_body = re.sub(r"[ \t]{2,}", " ", new_body)
    new_body = re.sub(r"^[ \t]+$", "", new_body, flags=re.MULTILINE)

    for idx, block in enumerate(code_blocks):
        new_body = new_body.replace(f"__CODE_BLOCK_{idx}__", block)

    if has_fm:
        if meta:
            dumped = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False).strip()
            final_text = f"---\n{dumped}\n---{new_body}"
        else:
            final_text = new_body.lstrip("\n")
    else:
        final_text = new_body

    try:
        filepath.write_text(final_text, encoding="utf-8")
        logger.info(f"[CLEAN_TAG] Удалены одноразовые теги {sorted(targets)} из {filepath.name}")
        return True
    except Exception as e:
        logger.error(f"[CLEAN_TAG] Ошибка записи {filepath.name}: {e}")
        return False


def remove_tag_from_note(filepath: Path, tag: str) -> bool:
    """Алиас для одиночного удаления тега при вызове из actions.py."""
    return strip_tags_from_note(filepath, {tag})
