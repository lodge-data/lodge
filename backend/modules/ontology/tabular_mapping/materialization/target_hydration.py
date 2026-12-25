"""Set-based hydration for spill-backed relationship target cursors."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from time import perf_counter, process_time
from typing import Any

from sqlmodel import Session

from backend.core.ontology.owner_scope import owner_main_scope
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.common import _EntityEndpointRef
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    ProgressCallback,
    record_stage_timing,
    report_progress,
)
from backend.modules.ontology.tabular_mapping.materialization.target_cursor import JoinTargetCursor
from backend.modules.ontology.tabular_mapping.materialization.target_entities import (
    _load_relationship_target_entities,
    _mapping_entity_type,
)
from backend.modules.ontology.tabular_mapping.materialization.target_errors import (
    RelationshipTargetResolutionError,
)
from backend.modules.ontology.tabular_mapping.materialization.target_identity_types import (
    coerce_target_identity,
    target_column_types,
)
from backend.modules.ontology.tabular_mapping.materialization.target_mapping_lookup import (
    target_mapping_version_ids,
)
from backend.modules.ontology.tabular_mapping.materialization.target_query import (
    call_with_cancellation,
    execute_with_cancellation,
    relationship_target_endpoint_query,
    target_access_params,
    target_query_params,
)


def hydrate_relationship_target_cursors(
    session: Session,
    *,
    cursors: Sequence[tuple[JoinTargetCursor, TabularOntologyMapping]],
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    progress_callback: ProgressCallback | None = None,
    stage_timings_sec: dict[str, float] | None = None,
    source_identity_types: Sequence[dict[str, str]] | None = None,
    target_identity_types_by_mapping: Mapping[uuid.UUID, dict[str, str]] | None = None,
    readable_tuples_by_project: Mapping[uuid.UUID, frozenset[uuid.UUID]] | None = None,
) -> None:
    """Resolve spill-backed target identities without retaining them in Python.

    The cursor identities stay in DuckDB. PostgreSQL receives one bounded
    identity batch at a time, selects the latest valid contribution for each
    identity, and writes endpoint references back to the DuckDB scratch store.
    A target of another project matches only entities the run may read there:
    ``readable_tuples_by_project`` holds those projects' tuple restrictions.
    """

    if not cursors:
        return
    if session.get_bind().dialect.name != "postgresql":
        _hydrate_relationship_target_cursors_portable(
            session,
            cursors=cursors,
            tenant_id=tenant_id,
            project_id=project_id,
            progress_callback=progress_callback,
            stage_timings_sec=stage_timings_sec,
            source_identity_types=source_identity_types,
            target_identity_types_by_mapping=target_identity_types_by_mapping,
            readable_tuples_by_project=readable_tuples_by_project,
        )
        return

    stage_started = perf_counter()
    cpu_started = process_time()
    staged = resolved = 0
    report_progress(progress_callback, "staging_relationship_target_identities", 0, None)
    for _cursor_key, (cursor, mapping) in enumerate(cursors):
        with owner_main_scope(mapping.project_id, session):
            mapping_ids = target_mapping_version_ids(session, mapping)
            column_types = (target_identity_types_by_mapping or {}).get(mapping.id)
            if column_types is None:
                column_types = target_column_types(
                    session,
                    mapping,
                    check=lambda: report_progress(
                        progress_callback, "resolving_relationship_target_entities", staged, None
                    ),
                )
            for identity_batch in cursor.identity_batches():
                staged += len(identity_batch)
                report_progress(
                    progress_callback,
                    "staging_relationship_target_identities",
                    staged,
                    None,
                )
                resolved_now = _resolve_postgres_identity_batch(
                    session,
                    cursor=cursor,
                    mapping=mapping,
                    mapping_ids=mapping_ids,
                    identity_batch=identity_batch,
                    column_types=column_types,
                    source_column_types=(
                        source_identity_types[_cursor_key] if source_identity_types else None
                    ),
                    tenant_id=tenant_id,
                    project_id=mapping.project_id,
                    readable_tuple_ids=_readable(readable_tuples_by_project, mapping, project_id),
                    cancellation_probe=(
                        lambda: report_progress(
                            progress_callback,
                            "resolving_relationship_target_entities",
                            resolved,
                            staged,
                        )
                    )
                    if progress_callback is not None
                    else None,
                )
                resolved += resolved_now
                report_progress(
                    progress_callback,
                    "resolving_relationship_target_entities",
                    resolved,
                    staged,
                )
    if stage_timings_sec is not None:
        record_stage_timing(
            stage_timings_sec,
            "relationship_target_identity_stage",
            stage_started,
            cpu_started_at=cpu_started,
            items=staged,
        )
        record_stage_timing(
            stage_timings_sec,
            "relationship_target_entity_lookup",
            stage_started,
            cpu_started_at=cpu_started,
            items=resolved,
        )


def _resolve_postgres_identity_batch(
    session: Session,
    *,
    cursor: JoinTargetCursor,
    mapping: TabularOntologyMapping,
    identity_batch: list[tuple[str, str]],
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    cancellation_probe: Any,
    column_types: dict[str, str] | None = None,
    source_column_types: dict[str, str] | None = None,
    mapping_ids: list[uuid.UUID] | None = None,
    readable_tuple_ids: frozenset[uuid.UUID] | None = None,
) -> int:
    """Hydrate one bounded identity batch without a run-sized temp table.

    ``mapping_ids`` defaults to ``target_mapping_version_ids``; the cursor
    loop passes it so every batch reuses one lookup.
    """

    if not identity_batch:
        return 0
    if mapping_ids is None:
        mapping_ids = target_mapping_version_ids(session, mapping)
    if column_types is None:
        column_types = target_column_types(session, mapping, check=cancellation_probe)
    row_key_by_hash = {
        identity_hash: row_key
        for identity_hash, identity_json in identity_batch
        if (
            row_key := _row_key_from_identity_json(
                mapping.datatable_id, identity_json, column_types, source_column_types
            )
        )
        is not None
    }
    requested_row_keys = list(dict.fromkeys(row_key_by_hash.values()))
    statement = relationship_target_endpoint_query(
        tenant_id=tenant_id, readable_tuple_ids=readable_tuple_ids
    )
    result = execute_with_cancellation(
        session,
        statement,
        {
            "datatable_id": mapping.datatable_id,
            "mapping_ids": [str(mapping_id) for mapping_id in mapping_ids],
            "row_keys": requested_row_keys,
            "project_id": project_id,
            "tenant_id": tenant_id,
            "entity_type": _mapping_entity_type(mapping),
            **target_query_params(session, project_id=project_id),
            **target_access_params(readable_tuple_ids),
        },
        cancellation_probe=cancellation_probe,
    )
    endpoints_by_key = {
        row_key: _EntityEndpointRef(
            id=entity_id,
            project_id=row_project_id,
            tenant_id=row_tenant_id,
        )
        for row_key, entity_id, row_project_id, row_tenant_id in call_with_cancellation(
            session, result.fetchall, cancellation_probe=cancellation_probe
        )
    }
    cursor.add_target_entities(
        [
            (identity_hash, endpoint)
            for identity_hash, row_key in row_key_by_hash.items()
            if (endpoint := endpoints_by_key.get(row_key)) is not None
        ]
    )
    return len(endpoints_by_key)


def _hydrate_relationship_target_cursors_portable(
    session: Session,
    *,
    cursors: Sequence[tuple[JoinTargetCursor, TabularOntologyMapping]],
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    progress_callback: ProgressCallback | None = None,
    stage_timings_sec: dict[str, float] | None = None,
    source_identity_types: Sequence[dict[str, str]] | None = None,
    target_identity_types_by_mapping: Mapping[uuid.UUID, dict[str, str]] | None = None,
    readable_tuples_by_project: Mapping[uuid.UUID, frozenset[uuid.UUID]] | None = None,
) -> None:
    stage_started = perf_counter()
    cpu_started = process_time()
    staged = 0
    report_progress(progress_callback, "resolving_relationship_target_entities", 0, None)
    for cursor_index, (cursor, mapping) in enumerate(cursors):
        with owner_main_scope(mapping.project_id, session):
            mapping_ids = target_mapping_version_ids(session, mapping)
            source_column_types = (
                source_identity_types[cursor_index] if source_identity_types else None
            )
            column_types = (target_identity_types_by_mapping or {}).get(mapping.id)
            if column_types is None:
                column_types = target_column_types(
                    session,
                    mapping,
                    check=lambda: report_progress(
                        progress_callback, "resolving_relationship_target_entities", staged, None
                    ),
                )
            for identity_batch in cursor.identity_batches():
                staged += len(identity_batch)
                row_key_by_hash = {
                    identity_hash: row_key
                    for identity_hash, identity_json in identity_batch
                    if (
                        row_key := _row_key_from_identity_json(
                            mapping.datatable_id, identity_json, column_types, source_column_types
                        )
                    )
                    is not None
                }
                endpoints = _load_relationship_target_entities(
                    session,
                    target_mapping=mapping,
                    target_row_keys=set(row_key_by_hash.values()),
                    tenant_id=tenant_id,
                    project_id=mapping.project_id,
                    target_mapping_ids=mapping_ids,
                    readable_tuple_ids=_readable(readable_tuples_by_project, mapping, project_id),
                )
                cursor.add_target_entities(
                    [
                        (identity_hash, endpoint)
                        for identity_hash, row_key in row_key_by_hash.items()
                        if (endpoint := endpoints.get(row_key)) is not None
                    ]
                )
                report_progress(
                    progress_callback,
                    "resolving_relationship_target_entities",
                    staged,
                    None,
                )
    if stage_timings_sec is not None:
        record_stage_timing(
            stage_timings_sec,
            "relationship_target_entity_lookup",
            stage_started,
            cpu_started_at=cpu_started,
            items=staged,
        )


def _readable(
    readable_tuples_by_project: Mapping[uuid.UUID, frozenset[uuid.UUID]] | None,
    mapping: TabularOntologyMapping,
    project_id: uuid.UUID,
) -> frozenset[uuid.UUID] | None:
    """``None`` for the run's own project; the readable tuples of any other one.

    Another project the caller did not check is refused rather than read.
    """

    if mapping.project_id == project_id:
        return None
    readable = (readable_tuples_by_project or {}).get(mapping.project_id)
    if readable is None:
        raise RelationshipTargetResolutionError(
            f"target project {mapping.project_id} was not checked for this run"
        )
    return readable


def _row_key_from_identity_json(
    datatable_id: uuid.UUID,
    identity_json: str,
    column_types: dict[str, str] | None = None,
    source_column_types: dict[str, str] | None = None,
) -> str | None:
    import json

    from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key

    identity = json.loads(identity_json)
    if not isinstance(identity, dict):
        raise ValueError("relationship target identity must be a JSON object")
    if column_types is not None:
        identity = coerce_target_identity(identity, column_types, source_column_types)
        if identity is None:
            return None
    return _row_key(datatable_id, identity)


__all__ = ["hydrate_relationship_target_cursors"]
