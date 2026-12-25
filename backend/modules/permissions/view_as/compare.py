"""Side-by-side counts: how many records of each kind each persona can open, and
on those records, how many carry each protected field and how many it may read.

Runs on the governance worker over the same records the live "who sees what"
view counts. A real person or guest is counted from the rows row security
enforces; a hypothetical persona, or a guest who has not signed in yet (see
``invited``), from the grants its facts would earn, tested against each
record's requirement the way the database tests a tuple. A
persona that could not open the project at all counts nothing.
"""

from __future__ import annotations

import uuid
from collections import Counter, defaultdict
from collections.abc import Callable, Collection
from typing import Any

from sqlmodel import Session, col, select

from backend.core.authz.resolver import resolve_project_authz
from backend.models.access.users import User
from backend.models.access.view_as import AccessPersona
from backend.models.base import utcnow
from backend.modules.permissions.access_changes.language import load_names
from backend.modules.permissions.access_changes.live import (
    Visibility,
    classified_groups,
    database_visible,
)
from backend.modules.permissions.access_changes.model import AccessModel
from backend.modules.permissions.access_changes.simulate import Scope, build_records
from backend.modules.permissions.data_access.field_visibility import (
    ProtectedField,
    protected_fields,
    visible_tuples,
)
from backend.modules.permissions.data_access.governance_rules import Progress
from backend.modules.permissions.data_access.rule_store import list_rules
from backend.modules.permissions.data_access.tuples import PrincipalGrants
from backend.modules.permissions.data_access.work import WorkItem
from backend.modules.permissions.view_as.subjects import Subject
from backend.modules.permissions.view_as.visibility import GrantRules, subject_facts

RESULT_KIND = "persona_compare"
MAX_COMPARED = 8


def _opens_by_rules(model: AccessModel, grants: PrincipalGrants) -> set[str]:
    """The records a reader holding ``grants`` would open."""
    return {
        rid
        for rid, (_, _, index) in model.records.items()
        if index is None or grants.permits(model.requirements[index])
    }


def _opens_project(session: Session, project_id: uuid.UUID, subject: Subject) -> bool:
    """Whether the persona could open the project at all."""
    if subject.kind != "user":
        # A guest reads through the app the persona names, checked when it was
        # saved; a hypothetical member holds the project role it is given.
        return True
    user = session.get(User, uuid.UUID(str(subject.subject_id)))
    return (
        user is not None
        and user.is_active
        and resolve_project_authz(session, project_id, user) is not None
    )


FieldReader = Callable[[ProtectedField], bool]


def persona_reads(
    session: Session,
    project_id: uuid.UUID,
    model: AccessModel,
    visible: Visibility,
    rules: GrantRules,
    row: AccessPersona,
    field_tuples: Collection[uuid.UUID] = frozenset(),
) -> tuple[bool, set[str], FieldReader]:
    """Whether the persona opens the project, every record of ``model`` it opens, and
    which protected fields it would see on them (``field_tuples``: every tuple
    those fields require, so a real person's visible set is read once).

    A hypothetical persona is judged by the grants its facts earn; a real person
    by their enforced visible tuples, the same set row security reads.
    """
    subject = Subject.of(row)
    if not _opens_project(session, project_id, subject):
        return False, set(), lambda _field: False
    facts = subject_facts(session, project_id, subject, str(row.id))
    if facts is not None:
        grants = rules.held(facts)
        opens = _opens_by_rules(model, grants) - visible.held
        return True, opens, lambda field: field.readable_with(grants)
    seen = visible_tuples(session, project_id, subject.kind, str(subject.subject_id), field_tuples)
    opens = visible.of(f"{subject.kind}:{subject.subject_id}")
    return True, opens, lambda field: field.readable_through(seen)


def _protected_by_record(
    session: Session, project_id: uuid.UUID, model: AccessModel
) -> dict[str, list[ProtectedField]]:
    """Every protected field on the compared records, keyed by record id."""
    by_kind: dict[str, list[str]] = defaultdict(list)
    for rid, (_, group, _) in model.records.items():
        by_kind[model.groups[group].asset_kind].append(rid)
    found: dict[str, list[ProtectedField]] = {}
    for kind, ids in by_kind.items():
        found.update(protected_fields(session, project_id, kind, ids))
    return found


Column = tuple[str, str]  # (group key, field name)


def _field_columns(
    model: AccessModel, protected: dict[str, list[ProtectedField]]
) -> list[tuple[Column, int]]:
    """Each (group, field name) with how many records carry it, in display order.

    Every persona's ``fields`` list is aligned with this order by position.
    """
    order = {key: index for index, key in enumerate(model.groups)}
    carried = Counter(
        (model.records[rid][1], field.name) for rid, fields in protected.items() for field in fields
    )
    return sorted(carried.items(), key=lambda item: (order.get(item[0][0], len(order)), item[0][1]))


def _field_counts(
    model: AccessModel,
    protected: dict[str, list[ProtectedField]],
    columns: list[tuple[Column, int]],
    opens: set[str],
    readable: FieldReader,
) -> list[dict[str, int]]:
    """Per column: records the persona opens that carry the field, and how many it reads."""
    opened: Counter[Column] = Counter()
    read: Counter[Column] = Counter()
    for rid in opens:
        for field in protected.get(rid, []):
            column = (model.records[rid][1], field.name)
            opened[column] += 1
            read[column] += readable(field)
    return [{"opened": opened[column], "readable": read[column]} for column, _ in columns]


def compare_personas(session: Session, item: WorkItem, progress: Progress) -> dict[str, Any]:
    assert item.project_id is not None
    project_id = item.project_id
    wanted = [uuid.UUID(str(value)) for value in item.payload["persona_ids"]]
    rows = {
        row.id: row
        for row in session.exec(
            select(AccessPersona).where(
                AccessPersona.project_id == project_id, col(AccessPersona.id).in_(wanted)
            )
        ).all()
    }
    groups = classified_groups(list_rules(session, project_id), load_names(session, project_id))
    built = build_records(session, project_id, Scope(groups), None, None, progress)
    if built is None:
        return {"cancelled": True}
    model = built[0]
    visible = database_visible(session, project_id, model)
    totals = model.totals()
    rules = GrantRules(session, project_id)
    protected = _protected_by_record(session, project_id, model)
    field_tuples = frozenset(
        tuple_id
        for fields in protected.values()
        for field in fields
        for tuple_id in field.tuple_ids
    )
    columns = _field_columns(model, protected)
    personas = []
    for persona_id in wanted:
        row = rows.get(persona_id)
        if row is None:
            continue
        opens_project, opens, readable = persona_reads(
            session, project_id, model, visible, rules, row, field_tuples
        )
        by_group = Counter(model.records[rid][1] for rid in opens)
        personas.append(
            {
                "id": str(row.id),
                "name": row.name,
                "opens_project": opens_project,
                "groups": {
                    key: {"count": by_group[key], "total": totals.get(key, 0)}
                    for key in model.groups
                },
                "fields": _field_counts(model, protected, columns, opens, readable),
            }
        )
    return {
        "kind": RESULT_KIND,
        "computed_at": utcnow().isoformat(),
        "groups": [{**group.as_json(), "total": totals.get(group.key, 0)} for group in groups],
        "records_on_hold": len(visible.held),
        "fields": [
            {"group": group, "name": name, "records": records} for (group, name), records in columns
        ],
        "personas": personas,
    }


__all__ = ["MAX_COMPARED", "RESULT_KIND", "compare_personas", "persona_reads"]
