"""Refuse rule field paths that name nothing a record has.

A rule reads a record as the JSON its loader builds (``record_source``): the
row's columns, with an entity's or relationship's own values nested under
``properties``. A path whose first step is not one of those fields reads no
value on any record. For a classification rule that means a scope with no
acceptable key, which nobody can hold, so every record the rule selects closes
to everyone. That is never what the author meant, so the rule is refused with
the path it most likely meant.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator

from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.record_source import (
    nests_properties,
    record_fields,
)
from backend.modules.permissions.data_access.rules import (
    ClassificationRule,
    FieldValues,
    GrantRule,
    RelatedValues,
)


def rule_field_reads(
    rule: ClassificationRule | GrantRule,
) -> Iterator[tuple[tuple[str, ...], frozenset[AssetKind]]]:
    """Each field path the rule reads, with the record kinds it is read on.

    A classification rule reads its own fields on the records it selects. Any
    rule reads a related value on the entities its relationship steps reach.
    Table-row rules read sheet columns, not records, so they are not checked.
    """
    # rule_store imports this module to validate rules.
    from backend.modules.permissions.data_access.rule_store import _expressions

    selected: frozenset[AssetKind] = frozenset()
    if isinstance(rule, ClassificationRule):
        if rule.target != "record":
            return
        selected = frozenset(rule.selector.asset_kinds)
        for condition in rule.selector.conditions:
            yield condition.path, selected
    for expression in _expressions(rule):
        if isinstance(expression, FieldValues) and selected:
            yield expression.path, selected
        elif (
            isinstance(expression, RelatedValues)
            and isinstance(expression.value, FieldValues)
            and all(step.domain == "entity" for step in expression.path)
        ):
            yield expression.value.path, frozenset({AssetKind.ENTITY})


def field_path_problem(session: Session, rule: ClassificationRule | GrantRule) -> str | None:
    """Why a path reads nothing: its first step is a field of none of the kinds it reads."""
    known: dict[AssetKind, frozenset[str]] = {}
    for path, kinds in rule_field_reads(rule):
        for kind in kinds - known.keys():
            known[kind] = record_fields(session, kind)
        if not any(path[0] in known[kind] for kind in kinds):
            return _message(path, kinds)
    return None


def _message(path: tuple[str, ...], kinds: Iterable[AssetKind]) -> str:
    named = " or ".join(sorted(kind.value for kind in kinds))
    message = f"{list(path)} names no field of {named} records, so it would read no value."
    if path[0] != "properties" and any(nests_properties(kind) for kind in kinds):
        suggested = ", ".join(f'"{step}"' for step in ("properties", *path))
        message += f" A record's own values are read under properties: use [{suggested}]."
    return message
