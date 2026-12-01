import re
import logging
from pathlib import Path
from datetime import datetime
from typing import TYPE_CHECKING

from templates import (
    apply_template_to_note,
    remove_tag_from_note,
    resolve_template_file,
)

if TYPE_CHECKING:
    from handler import TagRouterHandler

logger = logging.getLogger("TagRouter.Actions")

ACTIONS = {}


def register_action(name: str):
    def wrapper(func):
        ACTIONS[name.lower()] = func
        return func
    return wrapper


@register_action("move")
def action_move(filepath: Path, vault_root: Path, target: str, handler: "TagRouterHandler") -> Path | None:
    now = datetime.now()
    try:
        dest_rel = target.strip().strip("/").format(
            year=now.strftime("%Y"),
            month=now.strftime("%m"),
            day=now.strftime("%d")
        )
    except KeyError as e:
        logger.warning(f"Неизвестный плейсхолдер {e} в пути '{target}'")
        return filepath

    dest_dir = (vault_root / dest_rel).resolve()

    if vault_root not in dest_dir.parents and dest_dir != vault_root:
        logger.warning(f"Попытка переместить файл за пределы хранилища: {dest_dir}")
        return filepath

    if (dest_dir / ".obsidian").is_dir() or handler.is_in_nested_vault(dest_dir / "dummy.md"):
        logger.warning(f"Отмена перемещения во вложенный воркспейс: {dest_dir}")
        return filepath

    if filepath.parent == dest_dir:
        return filepath

    new_path = dest_dir / filepath.name

    counter = 1
    while handler.files.exists(new_path):
        new_path = dest_dir / f"{filepath.stem}_{counter}{filepath.suffix}"
        counter += 1

    handler.mark_temp_ignored(filepath)
    handler.mark_temp_ignored(new_path)
    handler.files.move(filepath, new_path)
    logger.info(f"[MOVE] {filepath.relative_to(vault_root)} -> {new_path.relative_to(vault_root)}")
    return new_path


@register_action("template")
@register_action("apply_template")
def action_apply_template(filepath: Path, vault_root: Path, target: str, handler: "TagRouterHandler") -> Path | None:
    if filepath.suffix.lower() != ".md":
        return filepath

    tpl_name = target.strip()
    if not tpl_name:
        return filepath

    tpl_folder_rel = "Templates"
    if hasattr(handler, "templates_folder"):
        tpl_folder_rel = handler.templates_folder
    elif hasattr(handler, "global_settings") and isinstance(handler.global_settings, dict):
        tpl_folder_rel = handler.global_settings.get("templates_folder", "Templates")

    tpl_path = resolve_template_file(vault_root, tpl_folder_rel, tpl_name, handler.files)
    if not tpl_path:
        logger.warning(f"[TEMPLATE] Шаблон не найден или вне хранилища: '{tpl_name}'")
        return filepath

    handler.mark_temp_ignored(filepath)
    ok = apply_template_to_note(filepath, tpl_path, vault_root, handler.files)
    if ok:
        logger.info(f"[TEMPLATE] Применён шаблон '{tpl_path.name}' к {filepath.relative_to(vault_root)}")
    return filepath


@register_action("strip_tag")
def action_strip_tag(filepath: Path, vault_root: Path, target: str, handler: "TagRouterHandler") -> Path | None:
    if filepath.suffix.lower() != ".md":
        return filepath

    tag_to_remove = target.strip()
    if not tag_to_remove:
        return filepath

    handler.mark_temp_ignored(filepath)
    if remove_tag_from_note(filepath, tag_to_remove, handler.files):
        logger.info(f"[STRIP_TAG] Удалён тег '{tag_to_remove}' из {filepath.name}")
    return filepath


@register_action("rename_prefix")
def action_rename_prefix(filepath: Path, vault_root: Path, target: str, handler: "TagRouterHandler") -> Path | None:
    prefix = target.lstrip()
    if not prefix or filepath.name.startswith(prefix):
        return filepath

    new_name = f"{prefix}{filepath.name}"
    new_path = filepath.with_name(new_name)

    counter = 1
    while handler.files.exists(new_path):
        new_path = filepath.with_name(f"{prefix}{filepath.stem}_{counter}{filepath.suffix}")
        counter += 1

    handler.mark_temp_ignored(filepath)
    handler.mark_temp_ignored(new_path)
    handler.files.rename(filepath, new_path)
    logger.info(f"[RENAME] {filepath.name} -> {new_path.name}")
    return new_path


@register_action("rename_regex")
def action_rename_regex(filepath: Path, vault_root: Path, target: str, handler: "TagRouterHandler") -> Path | None:
    if "=>" not in target:
        logger.warning("Для rename_regex укажите параметр в формате: паттерн=>замена")
        return filepath

    pattern, repl = target.split("=>", 1)
    new_stem = re.sub(pattern.strip(), repl.strip(), filepath.stem)
    if not new_stem or new_stem == filepath.stem:
        return filepath

    new_path = filepath.with_name(f"{new_stem}{filepath.suffix}")
    counter = 1
    while handler.files.exists(new_path):
        new_path = filepath.with_name(f"{new_stem}_{counter}{filepath.suffix}")
        counter += 1

    handler.mark_temp_ignored(filepath)
    handler.mark_temp_ignored(new_path)
    handler.files.rename(filepath, new_path)
    logger.info(f"[RENAME_REGEX] {filepath.name} -> {new_path.name}")
    return new_path


@register_action("trash")
def action_trash(filepath: Path, vault_root: Path, target: str, handler: "TagRouterHandler") -> Path | None:
    trash_dir = vault_root / ".trash"
    new_path = trash_dir / filepath.name

    counter = 1
    while handler.files.exists(new_path):
        new_path = trash_dir / f"{filepath.stem}_{counter}{filepath.suffix}"
        counter += 1

    rel = filepath.relative_to(vault_root)
    handler.mark_temp_ignored(filepath)
    handler.mark_temp_ignored(new_path)
    handler.files.move(filepath, new_path)
    logger.info(f"[TRASH] {rel} -> .trash/{new_path.name}")
    return None


@register_action("delete")
def action_delete(filepath: Path, vault_root: Path, target: str, handler: "TagRouterHandler") -> Path | None:
    handler.mark_temp_ignored(filepath)
    rel = filepath.relative_to(vault_root)
    handler.files.delete(filepath)
    logger.info(f"[DELETE] {rel}")
    return None
