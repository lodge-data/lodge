"""Who sees what right now, read from the tables the database policies enforce.

Whether a person can open a record comes from ``principal_visible_tuples``,
the same rows row security checks, so this view cannot claim access the
database would refuse. The reason sentence comes from the person's grants and
the record's requirement. After a change is approved, the same view compares
each person's records with the approved preview.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.access.change_sets import AccessChangeSet
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.access_changes.input_sources import idle_grant_warnings
from backend.modules.permissions.access_changes.language import Names, load_names
from backend.modules.permissions.access_changes.model import AccessModel, Group, visible_digest
from backend.modules.permissions.access_changes.people import project_people
from backend.modules.permissions.access_changes.simulate import (
    Scope,
    attach_live_grants,
    build_records,
    live_grants,
    record_groups,
)
from backend.modules.permissions.data_access.governance_rules import Progress
from backend.modules.permissions.data_access.record_source import table_of
from backend.modules.permissions.data_access.rule_store import StoredRule, list_rules
from backend.modules.permissions.data_access.rules import ClassificationRule
from backend.modules.permissions.data_access.work import WorkItem, rule_applying_sql

RESULT_KIND = "who_sees_what"


def classified_groups(rules: list[StoredRule], names: Names) -> list[Group]:
    """Every kind of record an enabled rule restricts, most specific first."""
    return record_groups(
        (
            stored.rule
            for stored in rules
            if stored.enabled and isinstance(stored.rule, ClassificationRule)
        ),
        names,
    )


@dataclass(frozen=True)
class Visibility:
    """What the enforced tables let each person open: restricted grants plus open records."""

    granted: dict[str, set[str]]
    open_records: set[str]
    held: set[str]

    def of(self, ref: str) -> set[str]:
        return (self.granted.get(ref, set()) | self.open_records) - self.held


def database_visible(session: Session, project_id: uuid.UUID, model: AccessModel) -> Visibility:
    """Each person's openable records per the enforced tables, and records still on hold."""
    granted: dict[str, set[str]] = defaultdict(set)
    open_records: set[str] = set()
    held: set[str] = set()
    by_kind: dict[str, list[str]] = defaultdict(list)
    for rid, (_, group, _) in model.records.items():
        by_kind[model.groups[group].asset_kind].append(rid)
    for kind, ids in by_kind.items():
        table = table_of(AssetKind(kind))
        params = {"project": project_id, "kind": kind, "ids": ids}
        held.update(
            session.execute(
                text(
                    f"SELECT r.id::text FROM {table} r "
                    "LEFT JOIN lodge_private.asset_access_instances i ON "
                    "i.project_id = :project AND i.asset_kind = :kind AND i.asset_id = r.id "
                    "JOIN lodge_private.access_record_holds h ON h.project_id = :project "
                    "AND 'read' = ANY(h.operations) AND h.target_kind = :kind "
                    "AND h.target_id = coalesce(i.logical_asset_id, r.id) "
                    "WHERE r.id = ANY(CAST(:ids AS uuid[]))"
                ),
                params,
            ).scalars()
        )
        open_records.update(
            session.execute(
                text(
                    f"SELECT id::text FROM {table} "
                    "WHERE id = ANY(CAST(:ids AS uuid[])) AND access_tuple_id IS NULL"
                ),
                params,
            ).scalars()
        )
        for ref, rid in session.execute(
            text(
                "SELECT v.principal_kind || ':' || v.principal_id, r.id::text "
                f"FROM {table} r JOIN principal_visible_tuples v ON v.project_id = :project "
                "AND v.tuple_id = r.access_tuple_id WHERE r.id = ANY(CAST(:ids AS uuid[]))"
            ),
            params,
        ).all():
            granted[ref].add(rid)
    return Visibility(dict(granted), open_records, held)


def _applying(session: Session, project_id: uuid.UUID) -> int:
    """Rules saved but not yet applied to every record and person, or still
    finding the records a data change reached."""
    return int(
        session.execute(
            text(
                "SELECT count(*) FROM access_rules r WHERE r.project_id = :project AND r.enabled "
                f"AND {rule_applying_sql('r')}"
            ),
            {"project": project_id},
        ).scalar_one()
    )


def who_sees_what(session: Session, item: WorkItem, progress: Progress) -> dict[str, Any]:
    assert item.project_id is not None
    project_id = item.project_id
    payload = item.payload
    rules = list_rules(session, project_id)
    names = load_names(session, project_id)
    groups = classified_groups(rules, names)
    if payload.get("group"):
        groups = [group for group in groups if group.key == payload["group"]]
    built = build_records(session, project_id, Scope(groups), None, None, progress)
    if built is None:
        return {"cancelled": True}
    model = built[0]
    grants = live_grants(session, project_id)
    attach_live_grants(
        model, project_people(session, project_id), grants, {rule.id: rule for rule in rules}, names
    )
    model.marking_names = {str(key): value for key, value in names.vocabulary.items()}
    visible = database_visible(session, project_id, model)
    totals = model.totals()
    view = payload.get("view", "summary")
    base = {
        "kind": RESULT_KIND,
        "view": view,
        "groups": [{**group.as_json(), "total": totals.get(group.key, 0)} for group in groups],
        "rules_applying": _applying(session, project_id),
        "records_on_hold": len(visible.held),
    }
    if view == "person":
        return {**base, **_person(model, visible, payload)}
    if view == "record":
        return {**base, **_record(model, visible, payload)}
    return {
        **base,
        **_summary(session, project_id, model, visible, payload),
        "warnings": idle_grant_warnings(session, project_id, rules, grants),
    }


def _summary(
    session: Session,
    project_id: uuid.UUID,
    model: AccessModel,
    visible: Visibility,
    payload: dict[str, Any],
) -> dict[str, Any]:
    expected = _approved_preview(session, project_id, payload.get("change_set_id"))
    totals = model.totals()
    people = []
    mismatches = 0
    for ref, person in sorted(model.people.items(), key=lambda pair: pair[1].name.casefold()):
        by_group: dict[str, set[str]] = defaultdict(set)
        for rid in visible.of(ref):
            by_group[model.records[rid][1]].add(rid)
        groups = {}
        for key in model.groups:
            in_group = by_group.get(key, set())
            entry: dict[str, Any] = {"total": totals.get(key, 0), "count": len(in_group)}
            if expected is not None:
                wanted = expected.get(ref, {}).get(key)
                entry["matches_preview"] = wanted is None or wanted[
                    "after_digest"
                ] == visible_digest(in_group)
                entry["preview_count"] = wanted["after"] if wanted else None
                mismatches += 0 if entry["matches_preview"] else 1
            groups[key] = entry
        people.append(
            {
                "ref": ref,
                "kind": person.kind,
                "principal_id": person.principal_id,
                "name": person.name,
                "email": person.email,
                "role": person.role,
                "administrator": person.administrator,
                "groups": groups,
            }
        )
    result: dict[str, Any] = {"people": people}
    if expected is not None:
        result["preview_comparison"] = {
            "change_set_id": payload["change_set_id"],
            "mismatches": mismatches,
        }
    return result


def _approved_preview(
    session: Session, project_id: uuid.UUID, change_set_id: str | None
) -> dict[str, dict[str, dict[str, Any]]] | None:
    if not change_set_id:
        return None
    change = session.get(AccessChangeSet, uuid.UUID(change_set_id))
    if change is None or change.project_id != project_id or change.preview_job_id is None:
        return None
    people = session.execute(
        text(
            "SELECT result -> 'people' FROM access_work "
            "WHERE id = :id AND project_id = :project AND status = 'succeeded'"
        ),
        {"id": change.preview_job_id, "project": project_id},
    ).scalar_one_or_none()
    return {person["ref"]: person["groups"] for person in people or []}


def _person(model: AccessModel, visible: Visibility, payload: dict[str, Any]) -> dict[str, Any]:
    ref = f"{payload['principal_kind']}:{payload['principal_id']}"
    if ref not in model.people:
        return {"person": None, "records": []}
    mine = visible.of(ref)
    records = []
    for rid, (name, group, _) in model.records.items():
        can_open = rid in mine
        records.append(
            {
                "id": rid,
                "name": name,
                "group": group,
                "can_open": can_open,
                "reason": access_reason(model, ref, rid, can_open, visible.held),
            }
        )
    records.sort(key=lambda item: (not item["can_open"], str(item["name"]).casefold()))
    return {
        "person": {"name": model.people[ref].name, "role": model.people[ref].role},
        "records": records,
    }


def _record(model: AccessModel, visible: Visibility, payload: dict[str, Any]) -> dict[str, Any]:
    rid = str(payload["record_id"])
    if rid not in model.records:
        return {"record": None, "people": []}
    name, group, _ = model.records[rid]
    people = []
    for ref, person in model.people.items():
        can_open = rid in visible.of(ref)
        people.append(
            {
                "ref": ref,
                "name": person.name,
                "role": person.role,
                "can_open": can_open,
                "reason": access_reason(model, ref, rid, can_open, visible.held),
            }
        )
    people.sort(key=lambda item: (not item["can_open"], str(item["name"]).casefold()))
    return {"record": {"id": rid, "name": name, "group": group}, "people": people}


def access_reason(model: AccessModel, ref: str, rid: str, can_open: bool, held: set[str]) -> str:
    """The one-line reason, never contradicting what the database enforces."""
    if rid in held:
        return "access to it is still being worked out"
    explained, reason = model.explain(ref, rid)
    if explained == can_open:
        return reason
    return "access is still being updated after a recent change"
