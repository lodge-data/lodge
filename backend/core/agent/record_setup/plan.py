"""Read a ``load_records`` plan and find everything wrong with its shape at once.

Nothing here touches the ontology. A plan that passes still goes through the
same type and mapping validators every other author uses; this step exists so
one answer lists every mistake instead of the first.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from difflib import get_close_matches
from typing import Any

from backend.core.agent.record_setup.schema import (
    FIELD_KEYS,
    LINK_KEYS,
    RECORD_TYPE_KEYS,
    TYPE_SETTINGS,
)
from backend.core.tables.ingestion.column_schema import sanitize_column_name
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.tabular_mapping.common import (
    _NAME_RE,
    _NAME_TEMPLATE_TOKEN_RE,
    _column_names,
    _is_lodge_metadata_column,
)
from backend.modules.ontology.tabular_mapping.profile_columns import property_type


@dataclass
class PlannedLink:
    """One link from a planned type, before its target is resolved."""

    to: str
    columns: list[str]
    name: str
    display_name: str
    cardinality: str
    distinct: bool
    options: dict[str, Any]


@dataclass
class PlannedType:
    """One type loaded from one table."""

    label: str
    name: str
    display_name: str
    icon: str
    table: DataTable
    key: list[str]
    title: str
    fields: list[dict[str, Any]]
    links: list[PlannedLink]
    properties: list[dict[str, Any]]
    settings: dict[str, Any]
    same_across_tables: bool
    options: dict[str, Any]


@dataclass
class Problems:
    """Everything wrong with a plan, each entry naming where."""

    items: list[str] = field(default_factory=list)

    def add(self, where: str, message: str) -> None:
        entry = f"{where}: {message}"
        if entry not in self.items:
            self.items.append(entry)


def field_name(column: str) -> str:
    """The snake_case field a column becomes when the plan does not name one."""
    name = re.sub(r"[^a-z0-9]+", "_", column.strip().lower()).strip("_")[:64]
    return name if name[:1].isalpha() else f"field_{name}"[:64].rstrip("_")


def data_columns(table: DataTable) -> list[str]:
    return [name for name in _column_names(table) if not _is_lodge_metadata_column(name)]


def read_plan(
    raw: Any, *, find_table: Callable[[str], DataTable], problems: Problems
) -> list[PlannedType]:
    """Every entry that reads cleanly; the rest is described in ``problems``."""
    if not isinstance(raw, list) or not raw:
        problems.add("record_types", "list at least one record type")
        return []
    planned: list[PlannedType] = []
    for index, entry in enumerate(raw):
        where = f"record_types[{index}]"
        if not isinstance(entry, dict):
            problems.add(where, "must be an object")
            continue
        if entry.get("name"):
            where = f"{where} ({entry['name']})"
        before = len(problems.items)
        item = _read_type(entry, where=where, find_table=find_table, problems=problems)
        if item is not None and len(problems.items) == before:
            planned.append(item)
    return planned


def _with_stored_columns(entry: dict[str, Any], columns: list[str]) -> dict[str, Any]:
    """The entry with each heading as its file spells it, such as "Order #", made
    the column Lodge stores it as.

    A heading that two columns could have come from is left as written, so it is
    reported instead of guessed.
    """

    def stored(name: Any) -> Any:
        if not isinstance(name, str) or name in columns:
            return name
        column = sanitize_column_name(name)
        return column if column in columns and f"{column}_1" not in columns else name

    def renamed(item: Any, *keys: str) -> Any:
        if not isinstance(item, dict):
            return stored(item)
        return {
            key: value
            if key not in keys
            else [stored(name) for name in value]
            if isinstance(value, list)
            else stored(value)
            for key, value in item.items()
        }

    changed = renamed(entry, "key")
    title = entry.get("title")
    if isinstance(title, str):
        changed["title"] = (
            re.sub(r"\{([^{}]+)\}", lambda found: f"{{{stored(found.group(1))}}}", title)
            if "{" in title
            else stored(title)
        )
    for key, names in (("fields", ("column", "history_by")), ("links", ("columns",))):
        if isinstance(entry.get(key), list):
            changed[key] = [renamed(item, *names) for item in entry[key]]
    return changed


def _read_type(
    entry: dict[str, Any],
    *,
    where: str,
    find_table: Callable[[str], DataTable],
    problems: Problems,
) -> PlannedType | None:
    _unknown_keys(entry, RECORD_TYPE_KEYS, where, problems)
    name = _name(entry.get("name"), f"{where}.name", problems)
    display_name = _text(entry, "display_name", where, problems)
    icon = _text(entry, "icon", where, problems)
    source = _text(entry, "from", where, problems)
    title = _text(entry, "title", where, problems)
    if not source:
        return None
    try:
        table = find_table(source)
    except ValueError as exc:
        problems.add(f"{where}.from", str(exc))
        return None
    columns = data_columns(table)
    entry = _with_stored_columns(entry, columns)
    title = str(entry.get("title") or "").strip()
    key = _columns(entry.get("key"), columns, f"{where}.key", problems)
    if title:
        tokens = _NAME_TEMPLATE_TOKEN_RE.findall(title) if "{" in title else [title]
        if not tokens:
            problems.add(f"{where}.title", f"{title!r} names no column")
        _known(tokens, columns, f"{where}.title", problems)
    fields = _read_fields(entry.get("fields"), table, columns, where, problems)
    links = _read_links(entry.get("links"), name, display_name, columns, where, problems)
    more = entry.get("more_properties") or []
    if not isinstance(more, list) or not all(isinstance(item, dict) for item in more):
        problems.add(f"{where}.more_properties", "must be a list of {name, type, temporal}")
        more = []
    options = entry.get("mapping_options") or {}
    if not isinstance(options, dict):
        problems.add(f"{where}.mapping_options", "must be an object")
        options = {}
    return PlannedType(
        label=where,
        name=name,
        display_name=display_name,
        icon=icon,
        table=table,
        key=key,
        title=title,
        fields=fields,
        links=links,
        properties=[*(_definition(item) for item in fields), *more],
        settings={key: entry[key] for key in TYPE_SETTINGS if entry.get(key) not in (None, "")},
        same_across_tables=entry.get("same_across_tables") is True,
        options=options,
    )


def _read_fields(
    raw: Any, table: DataTable, columns: list[str], where: str, problems: Problems
) -> list[dict[str, Any]]:
    if raw is None:
        raw = [{"column": column} for column in columns]
    if not isinstance(raw, list):
        problems.add(f"{where}.fields", "must be a list of {column, name?, type?}")
        return []
    stored = {str(c.get("name")): c.get("type") for c in table.columns or []}
    fields: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        spot = f"{where}.fields[{index}]"
        if isinstance(item, str):
            item = {"column": item}
        if not isinstance(item, dict):
            problems.add(spot, "must be {column, name?, type?}")
            continue
        _unknown_keys(item, FIELD_KEYS, spot, problems)
        column = str(item.get("column") or "")
        _known([column], columns, f"{spot}.column", problems)
        name = _name(item.get("name") or field_name(column), f"{spot}.name", problems)
        if name in seen:
            problems.add(spot, f"field {name!r} is listed twice")
        seen.add(name)
        dated_by = item.get("history_by")
        if dated_by:
            _known([str(dated_by)], columns, f"{spot}.history_by", problems)
        fields.append(
            {
                **item,
                "column": column,
                "name": name,
                "type": str(item.get("type") or property_type(stored.get(column))),
            }
        )
    return fields


def _definition(item: dict[str, Any]) -> dict[str, Any]:
    """The type property a mapped field declares."""
    definition: dict[str, Any] = {
        "name": item["name"],
        "type": item["type"],
        "temporal": bool(item.get("history_by")),
    }
    for key in ("description", "enum_values"):
        if item.get(key):
            definition[key] = item[key]
    if definition["type"] in {"geometry", "json"}:
        definition.pop("temporal")
    return definition


def _read_links(
    raw: Any,
    type_name: str,
    display_name: str,
    columns: list[str],
    where: str,
    problems: Problems,
) -> list[PlannedLink]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        problems.add(f"{where}.links", "must be a list of {to, columns}")
        return []
    links: list[PlannedLink] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        spot = f"{where}.links[{index}]"
        if not isinstance(item, dict):
            problems.add(spot, "must be {to, columns}")
            continue
        _unknown_keys(item, LINK_KEYS, spot, problems)
        to = _name(item.get("to"), f"{spot}.to", problems)
        name = _name(
            item.get("name") or f"{type_name}_{to}"[:64].rstrip("_"), f"{spot}.name", problems
        )
        if name in seen:
            problems.add(spot, f"two links are both named {name!r}; give each its own name")
        seen.add(name)
        options = item.get("mapping_options") or {}
        if not isinstance(options, dict):
            problems.add(f"{spot}.mapping_options", "must be an object")
            options = {}
        links.append(
            PlannedLink(
                to=to,
                columns=_columns(item.get("columns"), columns, f"{spot}.columns", problems),
                name=name,
                display_name=str(
                    item.get("display_name") or name.replace("_", " ").strip().capitalize()
                )[:128],
                cardinality=str(item.get("cardinality") or "many_to_one"),
                distinct=item.get("distinct") is True,
                options=options,
            )
        )
    return links


def _text(entry: dict[str, Any], key: str, where: str, problems: Problems) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or not value.strip():
        problems.add(f"{where}.{key}", "is required")
        return ""
    return value.strip()


def _name(value: Any, where: str, problems: Problems) -> str:
    name = str(value or "").strip()
    if not _NAME_RE.match(name):
        problems.add(where, f"{name!r} must be snake_case: lowercase letters, digits and _")
    return name


def _columns(raw: Any, columns: list[str], where: str, problems: Problems) -> list[str]:
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list) or not raw:
        problems.add(where, "name at least one column")
        return []
    names = [str(item) for item in raw]
    _known(names, columns, where, problems)
    return names


def _known(names: list[str], columns: list[str], where: str, problems: Problems) -> None:
    for name in names:
        if name in columns:
            continue
        near = get_close_matches(name, columns, n=1)
        hint = f" Did you mean {near[0]!r}?" if near else ""
        problems.add(where, f"no column {name!r}.{hint} Columns: {', '.join(columns)}")


def _unknown_keys(
    entry: dict[str, Any], allowed: frozenset[str], where: str, problems: Problems
) -> None:
    unknown = sorted(set(entry) - allowed)
    if unknown:
        problems.add(where, f"unknown key(s) {unknown}. Keys: {', '.join(sorted(allowed))}")
