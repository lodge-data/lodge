"""Operation-specific requirements share the ordinary tuple and grant evaluator.

Read requirements remain on content rows and protected-value storage. Other
operations use a bounded target probe, so an export-only rule never hides a
record from an ordinary read.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Mapping, Sequence

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.rules import AccessOperation
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements
from backend.modules.permissions.data_access.work import rule_applying_sql

# Preserve PostgreSQL's column-key semantics in the same query as admission.
# Python lower/casefold differ for quoted Unicode names such as İ and Straße.
_SELECTED_PROPERTIES_SQL = (
    "CASE WHEN :kind='datatable' AND CAST(:properties AS text[]) IS NOT NULL "
    "THEN ARRAY(SELECT pg_catalog.lower(name) "
    "FROM unnest(CAST(:properties AS text[])) name) "
    "ELSE CAST(:properties AS text[]) END"
)


class PendingOperationRequirements(ValueError):
    """Input classification has changed and has not finished applying."""


def assert_complete_operations(
    session: Session,
    project_id: uuid.UUID,
    kind: AssetKind,
    asset_id: uuid.UUID,
    *,
    properties: Collection[str] | None = None,
) -> None:
    """Require resolved selected read/non-read effects without requiring their grants."""
    names = None if properties is None else list(properties)
    session.execute(
        text(
            "SELECT lodge_assert_complete_access_operations(:project,:kind,:asset,"
            f"{_SELECTED_PROPERTIES_SQL})"
        ),
        {"project": project_id, "kind": kind.value, "asset": asset_id, "properties": names},
    )


def admitted_document_payload_evidence(
    session: Session,
    project_id: uuid.UUID,
    document_id: uuid.UUID,
    operation: AccessOperation,
) -> frozenset[uuid.UUID]:
    """Require every document child before disclosing its complete original bytes.

    The caller still reads the document through its governed reader. This probe
    returns opaque requirements only and refuses independently hidden children.
    """
    return frozenset(
        session.scalars(
            text("SELECT lodge_admitted_document_payload_evidence(:project,:document,:operation)"),
            {"project": project_id, "document": document_id, "operation": operation},
        )
    )


def admitted_tuple_evidence(
    session: Session,
    project_id: uuid.UUID,
    kind: AssetKind,
    asset_id: uuid.UUID,
    operation: AccessOperation,
    *,
    properties: Collection[str] | None = None,
) -> frozenset[uuid.UUID]:
    """Capture read and operation tuple IDs after an ordinary governed content read.

    An explicit field selection must match the content actually disclosed. None
    requires access to every metadata field. Raw table rows and child payloads
    have additional requirements their governed readers must also capture.
    """
    names = None if properties is None else list(properties)
    return frozenset(
        session.scalars(
            text(
                "SELECT lodge_admitted_tuple_evidence(:project,:kind,:asset,:operation,"
                f"{_SELECTED_PROPERTIES_SQL})"
            ),
            {
                "project": project_id,
                "kind": kind.value,
                "asset": asset_id,
                "operation": operation,
                "properties": names,
            },
        )
    )


def set_rule_operations(
    session: Session,
    project_id: uuid.UUID,
    kind: AssetKind,
    target_id: uuid.UUID,
    rule_id: uuid.UUID,
    operations: frozenset[AccessOperation],
    record: AccessRequirements,
    properties: Mapping[str, AccessRequirements],
) -> None:
    """Replace one rule's requirements without withdrawing any other source."""
    logical_id = session.scalar(
        text("SELECT lodge_private.logical_access_target(:project, :kind, :target)"),
        {"project": project_id, "kind": kind.value, "target": target_id},
    )
    params = {"project": project_id, "kind": kind.value, "target": logical_id, "rule": rule_id}
    session.execute(
        text(
            "DELETE FROM lodge_private.operation_rule_contributions WHERE project_id=:project "
            "AND target_kind=:kind AND target_id=:target AND source_kind='rule' AND source_id=:rule"
        ),
        params,
    )
    # Every disclosure starts with the governed reader, so its read requirement
    # already covers the other operations. Store only additional restrictions.
    if "read" in operations:
        return
    required = {"": record, **properties}
    for name, requirement in required.items():
        if requirement.is_open:
            continue
        tuple_id = intern_requirements(session, project_id, requirement)
        session.execute(
            text(
                "INSERT INTO lodge_private.operation_rule_contributions(project_id,target_kind,"
                "target_id,operation,property_name,source_id,tuple_id,original_property_names) "
                "SELECT :project,:kind,:target,operation,"
                "CASE WHEN :kind='datatable' THEN pg_catalog.lower(:property) ELSE :property END,"
                ":rule,:tuple,CASE WHEN :kind='datatable' AND :property<>'' THEN "
                "ARRAY[CAST(:property AS text)] END "
                "FROM unnest(CAST(:operations AS text[])) operation "
                "ON CONFLICT(project_id,target_kind,target_id,operation,property_name,"
                "source_kind,source_id) "
                "DO UPDATE SET tuple_id=public.lodge_combine_access_tuples(EXCLUDED.project_id,"
                "ARRAY[operation_rule_contributions.tuple_id,EXCLUDED.tuple_id]),"
                "original_property_names=lodge_private.merge_column_originals(jsonb_build_array("
                "to_jsonb(operation_rule_contributions.original_property_names),"
                "to_jsonb(EXCLUDED.original_property_names)))"
            ),
            {
                **params,
                "property": name,
                "tuple": tuple_id,
                "operations": sorted(operations - {"read"}),
            },
        )


def denied_operations(
    session: Session,
    project_id: uuid.UUID,
    kind: AssetKind,
    target_ids: Sequence[uuid.UUID],
    operation: AccessOperation,
) -> dict[uuid.UUID, frozenset[str]]:
    """Denied targets/fields; the empty field name means the entire target.

    This is an additional disclosure gate. Callers still obtain the target and
    values through their ordinary governed reader.
    """
    if not target_ids:
        return {}
    result: dict[uuid.UUID, set[str]] = {}
    rows = session.execute(
        text(
            "SELECT target_id,property_name FROM lodge_denied_access_operations("
            ":project,:kind,CAST(:ids AS uuid[]),:operation)"
        ),
        {
            "project": project_id,
            "kind": kind.value,
            "ids": list(target_ids),
            "operation": operation,
        },
    )
    for target_id, property_name in rows:
        result.setdefault(target_id, set()).add(property_name)
    return {target: frozenset(names) for target, names in result.items()}


def required_tuple_ids(
    session: Session,
    project_id: uuid.UUID,
    kind: AssetKind,
    target_ids: Sequence[uuid.UUID],
    operation: AccessOperation,
    *,
    properties: Collection[str] | None = None,
) -> frozenset[uuid.UUID]:
    """Owner-worker evidence for the complete selected operation restrictions.

    Evidence is captured once and kept, so it is refused while the targets'
    classification is in flight: held, reached by a write and queued for a re-check, or selected by
    a rule that is still being applied. Live reads serve the committed
    requirement instead (migration 0888).

    Private table ACLs refuse this query on a request connection. ``None``
    selects every property; an empty collection selects only the whole target.
    Approval must also capture the governed reader's row and property tuples.
    """
    if not target_ids:
        return frozenset()
    names = None if properties is None else list(properties)
    tuples: set[uuid.UUID] = set()
    for start in range(0, len(target_ids), 5000):
        params = {
            "project": project_id,
            "kind": kind.value,
            "ids": list(target_ids[start : start + 5000]),
            "operation": operation,
            "properties": names,
        }
        if session.scalar(
            text(
                "SELECT EXISTS(SELECT 1 FROM access_rules r WHERE r.project_id=:project "
                f"AND r.enabled AND r.kind='classification' AND {rule_applying_sql('r')} "
                "AND coalesce(r.definition->>'target','record')='record' "
                "AND (r.definition #> '{selector,asset_kinds}') ? :kind AND "
                "(NOT r.definition ? 'operations' OR (r.definition->'operations') ? :operation)) "
                "OR EXISTS(SELECT 1 FROM access_work w LEFT JOIN "
                "lodge_private.asset_access_instances i ON i.project_id=w.project_id "
                "AND i.asset_kind=w.asset_kind AND CAST(i.logical_asset_id AS text)=w.target_id "
                "WHERE w.project_id=:project AND w.kind='record' AND w.asset_kind=:kind "
                "AND w.status IN ('queued','running') AND w.payload ? 'reached' "
                "AND (w.target_id=ANY(CAST(:ids AS text[])) OR i.asset_id=ANY(:ids))) "
                "OR EXISTS(SELECT 1 FROM lodge_private.access_record_holds h "
                "LEFT JOIN lodge_private.asset_access_instances i ON i.project_id=h.project_id "
                "AND i.asset_kind=h.target_kind AND i.logical_asset_id=h.target_id "
                "WHERE h.project_id=:project AND h.target_kind=:kind AND "
                ":operation=ANY(h.operations) AND "
                "(h.target_id=ANY(:ids) OR i.asset_id=ANY(:ids)))"
            ),
            params,
        ):
            raise PendingOperationRequirements("Input access classification is still applying")
        tuples.update(
            session.execute(
                text(
                    "SELECT DISTINCT r.tuple_id FROM lodge_private.operation_rule_contributions r "
                    "LEFT JOIN lodge_private.asset_access_instances i ON i.project_id=r.project_id "
                    "AND i.asset_kind=r.target_kind AND i.logical_asset_id=r.target_id "
                    "WHERE r.project_id=:project AND r.target_kind=:kind "
                    "AND r.operation=:operation "
                    "AND (r.target_id=ANY(:ids) OR i.asset_id=ANY(:ids)) "
                    "AND (r.property_name='' OR CAST(:properties AS text[]) IS NULL "
                    f"OR r.property_name=ANY({_SELECTED_PROPERTIES_SQL}))"
                ),
                params,
            ).scalars()
        )
    return frozenset(tuples)
