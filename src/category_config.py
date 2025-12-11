"""Helper utilities for working with classification categories."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List

CATEGORY_FILE = Path(__file__).with_name("categories.json")


@dataclass(frozen=True)
class CategoryDefinition:
    tag: str
    description: str
    folder: str | None = None


def _normalize_tag(tag: str) -> str:
    return str(tag or "").strip().upper()


def _normalize_folder(folder: str | None) -> str | None:
    if not folder:
        return None
    value = str(folder).strip()
    return value or None


def load_category_definitions(path: Path | str | None = None) -> List[CategoryDefinition]:
    """Load category definitions from the JSON configuration file."""
    config_path = Path(path) if path else CATEGORY_FILE
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise RuntimeError(f"Categoriebestand ontbreekt: {config_path}") from exc

    categories: list[CategoryDefinition] = []
    for entry in data:
        tag = _normalize_tag(entry.get("tag"))
        description = str(entry.get("description", "")).strip()
        if not tag:
            continue
        folder = _normalize_folder(entry.get("folder"))
        categories.append(CategoryDefinition(tag=tag, description=description, folder=folder))

    if not categories:
        raise RuntimeError(f"Geen geldige categorieën gevonden in {config_path}")

    return categories


# Cache zodat we bij runtime niet telkens het bestand hoeven te lezen.
_CACHED_CATEGORIES: list[CategoryDefinition] | None = None


def get_category_definitions() -> list[CategoryDefinition]:
    global _CACHED_CATEGORIES
    if _CACHED_CATEGORIES is None:
        _CACHED_CATEGORIES = load_category_definitions()
    return _CACHED_CATEGORIES


def get_category_tags() -> list[str]:
    return [cat.tag for cat in get_category_definitions()]


def format_categories_for_prompt(definitions: Iterable[CategoryDefinition] | None = None) -> str:
    defs = list(definitions) if definitions is not None else get_category_definitions()
    lines: list[str] = []
    for cat in defs:
        if cat.description:
            lines.append(f"- {cat.tag} ({cat.description})")
        else:
            lines.append(f"- {cat.tag}")
    return "\n".join(lines)
