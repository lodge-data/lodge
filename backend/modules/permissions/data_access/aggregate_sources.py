"""Scan exact structured source revisions and collect complete cohort evidence."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.core.tables.access.scope import ACCESS_TUPLE_COLUMN
from backend.models.tables.data_tables import DataTable
from backend.modules.permissions.data_access.aggregate_privacy import (
    Contribution,
    DisclosureRefused,
    canonical,
    unit_commitment,
)
from backend.modules.permissions.data_access.evaluation import predicate_matches

_SOURCE_TABLES = {
    "datatable": "data_tables",
    "entity": "entities",
    "relationship": "entity_relationships",
}


@dataclass(frozen=True)
class CollectedSources:
    manifest: tuple[dict[str, Any], ...]
    evidence: tuple[dict[str, Any], ...]
    contributions: tuple[Contribution, ...]


def _manifest(session: Session, project: UUID, source: Any, *, lock: bool) -> dict[str, Any]:
    table = _SOURCE_TABLES[source.kind.value]
    branch = " AND " + main_owned_sql("t", table=table)
    observations = None
    row: Any
    if source.kind.value == "relationship":
        from backend.modules.permissions.data_access.aggregate_relationship_source import (
            relationship_source,
        )

        record, observations = relationship_source(session, project, source.id, lock=lock)
        row = SimpleNamespace(record=record, names=list(source.properties))
    else:
        row = session.execute(
            text(
                "SELECT to_jsonb(t) AS record, CASE WHEN :kind='datatable' THEN "
                "ARRAY(SELECT lower(name) FROM unnest(CAST(:properties AS text[])) name) "
                "ELSE CAST(:properties AS text[]) END AS names "
                f"FROM {table} t WHERE t.id=:id AND t.project_id=:p"
                + branch
                + (" FOR SHARE OF t NOWAIT" if lock else "")
            ),
            {
                "id": source.id,
                "p": project,
                "kind": source.kind.value,
                "properties": list(source.properties),
            },
        ).one_or_none()
    if row is None or row.record.get("archived_at") is not None:
        raise DisclosureRefused("A benchmark source is no longer available")
    manifest: dict[str, Any] = {
        "kind": source.kind.value,
        "id": str(source.id),
        "properties": list(source.properties),
        "operation_properties": list(row.names),
        "record": row.record,
    }
    if observations is not None:
        manifest["bundle_observations"] = observations
    manifest["field_requirements"] = session.execute(
        text(
            "SELECT coalesce(jsonb_agg(requirement ORDER BY requirement::text),'[]'::jsonb) FROM ("
            "SELECT jsonb_build_object('field',column_name,'tuple',access_tuple_id) AS requirement "
            "FROM access_column_requirements WHERE :kind='datatable' AND project_id=:p "
            "AND datatable_id=:id AND column_name=ANY(:columns) UNION ALL "
            "SELECT jsonb_build_object('field',property_name,'tuple',tuple_id) "
            "FROM lodge_private.access_field_sources "
            "WHERE project_id=:p AND target_kind=:kind "
            "AND target_id=coalesce((SELECT logical_asset_id "
            "FROM lodge_private.asset_access_instances "
            "WHERE project_id=:p AND asset_kind=:kind AND asset_id=:id),:id) "
            "AND property_name=ANY(:properties)) requirements"
        ),
        {
            "p": project,
            "id": source.id,
            "kind": source.kind.value,
            "columns": list(row.names),
            "properties": list(row.names),
        },
    ).scalar_one()
    from backend.modules.permissions.data_access.operation_requirements import required_tuple_ids

    manifest["aggregate_requirements"] = sorted(
        str(identifier)
        for identifier in required_tuple_ids(
            session,
            project,
            source.kind,
            [source.id],
            "aggregate",
            properties=source.properties,
        )
    )
    manifest["protected_values"] = session.scalar(
        text("SELECT lodge_private.aggregate_protected_values_snapshot(:p,:kind,:id,:properties)"),
        {
            "p": project,
            "kind": source.kind.value,
            "id": source.id,
            "properties": list(source.properties),
        },
    )
    if source.kind.value == "datatable":
        manifest["row_rules"] = session.scalar(
            text("SELECT lodge_private.aggregate_table_row_rule_state(:p,:id)"),
            {"p": project, "id": source.id},
        )
        if any(state["ready"] is not True for state in manifest["row_rules"]):
            raise DisclosureRefused("Benchmark row classification is not complete")
        manifest["files"] = session.execute(
            text(
                "SELECT coalesce(jsonb_agg(to_jsonb(f) ORDER BY f.id),'[]'::jsonb) "
                "FROM data_table_files f WHERE f.datatable_id=:id AND f.end_transaction_id IS NULL"
            ),
            {"id": source.id},
        ).scalar_one()
        manifest["transaction"] = session.execute(
            text("SELECT to_jsonb(t) FROM data_table_transactions t WHERE t.id=:id"),
            {"id": row.record["live_transaction_id"]},
        ).scalar_one_or_none()
    return manifest


def validate_source_revisions(
    session: Session, project: UUID, definition: Any, manifests: tuple[dict[str, Any], ...]
) -> None:
    """Call after the project/configuration lock, retaining source locks to commit."""
    expected = {(item["kind"], item["id"]): item for item in manifests}
    for source in sorted(definition.sources, key=lambda item: (item.kind.value, str(item.id))):
        try:
            current = _manifest(session, project, source, lock=True)
        except DBAPIError as error:
            if getattr(error.orig, "pgcode", None) == "55P03":
                raise DisclosureRefused(
                    "A benchmark source is busy; retry after its update"
                ) from None
            raise
        if current != expected[(source.kind.value, str(source.id))]:
            raise DisclosureRefused(
                "Source data changed during the scan; retry with its current revision"
            )


def _records(
    session: Session, source: Any, manifest: Mapping[str, Any], checkpoint: Callable[[], None]
):
    if source.kind.value != "datatable":
        record = manifest["record"]
        values, tuples = _protected_values(session, source, manifest)
        if record.get("access_tuple_id") is not None:
            tuples.add(str(record["access_tuple_id"]))
        yield {**record, **(record.get("properties") or {}), **values}, tuples
        return
    from backend.core.tables.access.row_provenance import (
        ROW_PROVENANCE_COLUMN,
        InvalidRowProvenance,
        RowProvenance,
    )
    from backend.core.tables.duckdb.arrow_stream import open_datatable_arrow_stream

    table = session.get(DataTable, source.id)
    if table is None:
        raise DisclosureRefused("A benchmark source is no longer available")
    secret = session.scalar(
        text("SELECT secret FROM lodge_private.table_row_signing_keys WHERE project_id=:p"),
        {"p": table.project_id},
    )
    logical = session.scalar(
        text(
            "SELECT coalesce((SELECT logical_asset_id FROM lodge_private.asset_access_instances "
            "WHERE project_id=:p AND asset_kind='datatable' AND asset_id=:id),CAST(:id AS uuid))"
        ),
        {"p": table.project_id, "id": table.id},
    )
    signer = RowProvenance(table.project_id, logical, bytes(secret)) if secret is not None else None
    with open_datatable_arrow_stream(session, table) as stream:
        available = set(stream.physical_names)
        if any(name not in available for name in source.properties):
            raise DisclosureRefused("An approved source field is no longer available")
        for batch in stream.iter_batches(max_batch_rows=1024, target_batch_bytes=4 * 1024 * 1024):
            checkpoint()
            for record in batch.to_pylist():
                tuples = set()
                if record.get(ROW_PROVENANCE_COLUMN) is not None:
                    if signer is None:
                        raise DisclosureRefused("A benchmark source has unavailable row evidence")
                    try:
                        sources = signer.sources(record)
                    except InvalidRowProvenance as error:
                        raise DisclosureRefused("A benchmark source row changed") from error
                    tuples.update(sources.get("read", {}).values())
                    tuples.update(sources.get("aggregate", {}).values())
                if record.get(ACCESS_TUPLE_COLUMN) is not None:
                    tuples.add(str(record[ACCESS_TUPLE_COLUMN]))
                yield record, tuples


def _protected_values(session: Session, source: Any, manifest: Mapping[str, Any]):
    rows = session.execute(
        text(
            "SELECT property_name,value,access_tuple_id,"
            "encode(digest(convert_to(value::text,'UTF8'),'sha256'),'hex') AS value_sha256 "
            "FROM entity_restricted_properties WHERE project_id=:p "
            "AND ((:kind='entity' AND entity_id=:id AND relationship_id IS NULL) "
            "OR (:kind='relationship' AND entity_id IS NULL AND relationship_id=:id)) "
            "AND (property_name=ANY(:properties) OR (property_name='__lodge_context_summary__' "
            "AND 'context_summary'=ANY(:properties))) ORDER BY property_name COLLATE \"C\""
        ),
        {
            "p": manifest["record"]["project_id"],
            "kind": source.kind.value,
            "id": source.id,
            "properties": list(source.properties),
        },
    ).all()
    values, tuples, snapshot = {}, set(), []
    for row in rows:
        name = (
            "context_summary"
            if row.property_name == "__lodge_context_summary__"
            else row.property_name
        )
        if name in values:
            raise DisclosureRefused("A benchmark source field is ambiguous")
        required = str(row.access_tuple_id) if row.access_tuple_id is not None else None
        snapshot.append(
            {
                "property": row.property_name,
                "field": name,
                "tuple": required,
                "value_sha256": row.value_sha256,
            }
        )
        values[name] = row.value
        if required is not None:
            tuples.add(required)
    if snapshot != manifest["protected_values"]:
        raise DisclosureRefused("A benchmark source field changed during the scan")
    return values, tuples


def collect_sources(
    session: Session,
    project: UUID,
    definition: Any,
    secret: bytes,
    checkpoint: Callable[[int, int], None],
) -> CollectedSources:
    from backend.modules.permissions.data_access.aggregate_authority import (
        benchmark_selection_fingerprint,
    )
    from backend.workers.access_context import require_system_access

    require_system_access()
    selection = benchmark_selection_fingerprint(definition)
    allowed_units = {canonical(value) for value in definition.cohort.unit_ids}
    manifests, evidence, contributions = [], [], []
    for index, source in enumerate(definition.sources):
        checkpoint(index, len(definition.sources))
        manifest = _manifest(session, project, source, lock=False)
        tuples: set[str] = set(manifest["aggregate_requirements"])
        rows = _records(
            session, source, manifest, lambda: checkpoint(index, len(definition.sources))
        )
        for record, row_tuples in rows:
            if definition.protectedunit.property not in record:
                raise DisclosureRefused("An approved source field is no longer available")
            unit = record[definition.protectedunit.property]
            if canonical(unit) not in allowed_units:
                continue
            if not all(
                predicate_matches(record, condition) for condition in definition.cohort.conditions
            ):
                continue
            for tuple_id in row_tuples:
                try:
                    tuples.add(str(UUID(str(tuple_id))))
                except (ValueError, TypeError) as exc:
                    raise DisclosureRefused("A source contains an invalid row restriction") from exc
            required = {*definition.group_by}
            if definition.metric.property is not None:
                required.add(definition.metric.property)
            if not required <= record.keys():
                raise DisclosureRefused("An approved source field is no longer available")
            contributions.append(
                Contribution(
                    unit_commitment(secret, unit),
                    tuple(record[name] for name in definition.group_by),
                    record.get(definition.metric.property),
                )
            )
        manifests.append(manifest)
        evidence.append(
            {
                "kind": source.kind.value,
                "id": str(source.id),
                "source_revision": hashlib.sha256(canonical(manifest).encode()).hexdigest(),
                "selection_fingerprint": selection,
                "tuple_ids": sorted(tuples),
            }
        )
        checkpoint(index + 1, len(definition.sources))
    return CollectedSources(tuple(manifests), tuple(evidence), tuple(contributions))
