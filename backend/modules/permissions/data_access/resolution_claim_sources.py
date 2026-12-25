"""Pin the concrete source records behind an immutable identifier proposal."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.data_access.rule_store import RuleConflict

TABLES = {
    "entity": "entities",
    "claim": "entity_identifier_claims",
    "namespace": "identity_namespaces",
    "document": "documents",
    "datatable": "data_tables",
    "mapping": "tabular_ontology_mappings",
    "tabular_contribution": "entity_tabular_contributions",
    "ontology_contribution": "ontology_entity_contributions",
    "materialization": "asset_materializations",
    "projection": "ontology_projection_runs",
    "materialization_run": "tabular_ontology_materialization_runs",
}
REFERENCES = {
    "entity_id": "entity",
    "canonical_entity_id": "entity",
    "document_id": "document",
    "namespace_id": "namespace",
    "mapping_id": "mapping",
    "fact_mapping_id": "mapping",
    "fact_contribution_id": "tabular_contribution",
    "entity_tabular_contribution_id": "tabular_contribution",
    "ontology_entity_contribution_id": "ontology_contribution",
    "authority_entity_id": "entity",
    "authority_claim_id": "claim",
    "datatable_id": "datatable",
    "materialization_run_id": "materialization_run",
    "source_materialization_id": "materialization",
    "projection_run_id": "projection",
}
IGNORED = ["updated_at", "access_tuple_id", "own_access_tuple_id"]


def _table(kind: str) -> str:
    if kind in TABLES:
        return TABLES[kind]
    from backend.modules.assets.registry import get_kind
    from backend.modules.assets.types import AssetKind

    try:
        return get_kind(AssetKind(kind)).table_name
    except (ValueError, KeyError) as exc:
        raise RuleConflict("This identifier source cannot be pinned for review") from exc


def references(row: dict[str, Any]) -> Iterable[tuple[str, uuid.UUID]]:
    for values in (row, row.get("metadata_json") or {}, row.get("source_locator") or {}):
        for field, kind in REFERENCES.items():
            if values.get(field):
                yield kind, uuid.UUID(str(values[field]))
    asset_kind = row.get("source_asset_kind")
    if asset_kind and row.get("source_asset_id"):
        _table(asset_kind)
        yield asset_kind, uuid.UUID(str(row["source_asset_id"]))


def facts(session: Session, kind: str, identifiers: list[uuid.UUID], *, lock: bool = False):
    table = _table(kind)
    expression = (
        "lodge_private.grant_input_semantic('entity',to_jsonb(r))"
        if kind == "entity"
        else "to_jsonb(r)"
    )
    return {
        identifier: value
        for identifier, value in session.execute(
            text(
                f"SELECT r.id,{expression}-CAST(:ignored AS text[]) "
                f"FROM public.{table} r WHERE r.id=ANY(:ids) ORDER BY r.id"
                + (" FOR UPDATE OF r" if lock else "")
            ),
            {"ids": identifiers, "ignored": IGNORED},
        ).all()
    }


def capture(
    session: Session,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    rows: list[dict[str, Any]],
    *,
    store: Callable[[str, list[dict[str, Any]]], None],
) -> None:
    """Follow only concrete provenance; references are server-derived, never caller SQL."""
    pending = {
        reference
        for row in rows
        for value in (row["before"], row["after"])
        if value
        for reference in references(value)
    }
    seen = set()
    while pending:
        kind = min(item[0] for item in pending)
        batch = {item for item in pending if item[0] == kind}
        pending -= batch
        identifiers = [identifier for _, identifier in batch if (kind, identifier) not in seen]
        seen.update(batch)
        if not identifiers:
            continue
        if kind in ("claim", "namespace"):
            baseline = (
                "lodge_claim_preview_before"
                if kind == "claim"
                else "lodge_namespace_preview_before"
            )
            values = {
                identifier: value
                for identifier, value in session.execute(
                    text(
                        f"SELECT id,payload-CAST(:ignored AS text[]) FROM pg_temp.{baseline} "
                        "WHERE id=ANY(:ids)"
                    ),
                    {"ids": identifiers, "ignored": IGNORED},
                ).all()
            }
        else:
            values = facts(session, kind, identifiers)
        if len(values) != len(identifiers) and kind not in ("claim", "namespace"):
            raise RuleConflict("An identifier source is no longer available")
        for value in values.values():
            if value.get("project_id") not in (None, str(project_id)) or value.get(
                "tenant_id"
            ) not in (None, str(tenant_id) if tenant_id else None):
                raise RuleConflict(
                    "An identifier source belongs to another project or organization"
                )
            pending.update(references(value))
        store(kind, [{"id": identifier, "facts": value} for identifier, value in values.items()])


def verify(session: Session, review: uuid.UUID, checkpoint: Callable[[], None]) -> int:
    after = None
    count = 0
    while rows := session.execute(
        text(
            "SELECT target_kind,target_id,facts FROM "
            "lodge_private.resolution_review_inputs WHERE review_id=:review AND "
            "(CAST(:after AS text) IS NULL OR target_kind||':'||target_id::text>:after) "
            "ORDER BY target_kind,target_id LIMIT 500"
        ),
        {"review": review, "after": after},
    ).all():
        for kind in sorted({row[0] for row in rows}):
            expected = {
                identifier: value for row_kind, identifier, value in rows if row_kind == kind
            }
            if facts(session, kind, list(expected), lock=True) != expected:
                raise RuleConflict("An identifier source changed. Preview the current run.")
        count += len(rows)
        after = f"{rows[-1][0]}:{rows[-1][1]}"
        checkpoint()
    return count
