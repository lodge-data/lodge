"""Admit the tables and mappings behind a caller's summary sources."""

from __future__ import annotations

import uuid
from collections.abc import Collection, Sequence

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.timeseries.cohort import CohortSource
from backend.modules.ontology.timeseries.source_asset_access import source_asset_access


def source_table_denials(
    session: Session,
    *,
    project_id: uuid.UUID,
    sources: Sequence[CohortSource],
    property_names: Collection[str],
) -> tuple[set[uuid.UUID], dict[uuid.UUID, set[str]]]:
    """Return refused source IDs and fields, without reading protected table rows.

    Normalized caches cannot prove row-level table access: refuse those sources
    rather than using a precomputed series that may contain hidden rows.
    """
    ids = [source.source_ref_id for source in sources]
    if not ids:
        return set(), {}
    refs = session.execute(
        text(
            "SELECT id, datatable_id, mapping_id, definition_fingerprint, "
            "ARRAY(SELECT jsonb_object_keys(identity_filter)) AS identity_columns "
            "FROM entity_timeseries_source_refs "
            "WHERE project_id=:project AND id=ANY(CAST(:ids AS uuid[]))"
        ),
        {"project": project_id, "ids": ids},
    ).all()
    access = source_asset_access(
        session,
        project_id=project_id,
        table_ids=[ref.datatable_id for ref in refs],
        mapping_ids=[ref.mapping_id for ref in refs],
        operation="aggregate",
    )
    definitions = session.execute(
        text(
            "SELECT mapping_id, definition_fingerprint, property_name, value_column, "
            "timestamp_column FROM entity_timeseries_property_definitions "
            "WHERE project_id=:project AND mapping_id=ANY(CAST(:mappings AS uuid[])) "
            "AND definition_fingerprint=ANY(CAST(:fingerprints AS text[]))"
        ),
        {
            "project": project_id,
            "mappings": list(access.mappings),
            "fingerprints": list({ref.definition_fingerprint for ref in refs}),
        },
    ).all()
    by_definition: dict[tuple[uuid.UUID, str, str], set[str]] = {}
    for mapping_id, fingerprint, name, value, timestamp in definitions:
        by_definition.setdefault((mapping_id, fingerprint, name), set()).update(
            (value.casefold(), timestamp.casefold())
        )
    refused = set(ids) - {ref.id for ref in refs}
    fields: dict[uuid.UUID, set[str]] = {}
    for ref in refs:
        if ref.datatable_id not in access.tables or ref.mapping_id not in access.mappings:
            refused.add(ref.id)
            continue
        hidden = access.hidden_columns[ref.datatable_id]
        if any(name.casefold() in hidden for name in ref.identity_columns):
            refused.add(ref.id)
            continue
        denied = set()
        for name in property_names:
            columns = by_definition.get((ref.mapping_id, ref.definition_fingerprint, name))
            if not columns:
                denied.add(name)
                continue
            if columns & hidden:
                denied.add(name)
        fields[ref.id] = denied
    return refused, fields
