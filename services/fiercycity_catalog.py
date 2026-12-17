"""Versioned FiercyCity catalog contract, independent from any hosting provider."""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlparse


class CatalogError(ValueError):
    pass


def validate_catalog(payload: object) -> dict:
    if not isinstance(payload, dict):
        raise CatalogError("Каталог FiercyCity должен быть JSON-объектом.")
    schema = payload.get("schema", 1)
    if not isinstance(schema, int) or schema not in (1, 2):
        raise CatalogError(f"Неподдерживаемая версия схемы каталога: {schema!r}")
    raw_builds = payload.get("builds", [])
    if not isinstance(raw_builds, list):
        raise CatalogError("Поле builds должно быть списком.")
    builds = []
    seen = set()
    for index, raw in enumerate(raw_builds):
        if not isinstance(raw, dict):
            raise CatalogError(f"Элемент каталога #{index + 1} должен быть объектом.")
        build_id = str(raw.get("id", "")).strip().lower()
        if not build_id or any(ch not in "abcdefghijklmnopqrstuvwxyz0123456789-_" for ch in build_id):
            raise CatalogError(f"Некорректный id сборки в элементе #{index + 1}.")
        if build_id in seen:
            raise CatalogError(f"Повторяющийся id сборки: {build_id}")
        seen.add(build_id)
        name = str(raw.get("name", "")).strip()
        if not name:
            raise CatalogError(f"У сборки {build_id} не задано имя.")
        manifest = raw.get("manifest", {})
        if manifest is not None and not isinstance(manifest, dict):
            raise CatalogError(f"Поле manifest у {build_id} должно быть объектом.")
        manifest = dict(manifest or {})
        manifest_url = str(manifest.get("url", "")).strip()
        if manifest_url and urlparse(manifest_url).scheme != "https":
            raise CatalogError(f"Манифест сборки {build_id} должен использовать HTTPS.")
        capabilities = raw.get("capabilities", {})
        if not isinstance(capabilities, dict):
            raise CatalogError(f"Поле capabilities у {build_id} должно быть объектом.")
        operations = raw.get("operations", [])
        if not isinstance(operations, list) or any(not isinstance(item, str) for item in operations):
            raise CatalogError(f"Поле operations у {build_id} должно быть списком строк.")
        item = dict(raw)
        item.update({"id": build_id, "name": name, "manifest": manifest,
                     "capabilities": {str(k): bool(v) for k, v in capabilities.items()},
                     "operations": list(dict.fromkeys(str(v) for v in operations))})
        builds.append(item)
    return {"schema": schema, "catalog_version": int(payload.get("catalog_version", 1) or 1),
            "builds": builds}


def load_catalog(path: str | Path) -> dict:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise CatalogError(f"Не удалось загрузить каталог FiercyCity: {exc}") from exc
    return validate_catalog(payload)
