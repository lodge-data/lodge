"""The one rule for carrying an approved mapping across a source schema change.

A sync can change a table's schema on its own: the upstream source adds a
column, or Lodge adds an internal one such as the sheet-position column. A
mapping approved against the old schema stays valid when every column it reads
is still present with a usable type. That drift is compatible: the mapping is
re-pinned to the current schema and materializes as approved. A drift that
breaks the mapping (a column it reads was removed or changed type) stays stale
and blocks, because approving the mapping against the new schema is a
person's decision.

The ontology contract asks :func:`schema_drift_is_compatible`, which never
writes, so every reader of a contract (sensors, projections, pipelines and
the admin views) gives the same answer. The executors write the pin: every
materialization re-pins in :func:`repin_for_materialization` just before it
validates, and a pipeline re-pins with :func:`repin_compatible_mappings`
before it freezes the fingerprint its request certifies.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.common import (
    STALE_SCHEMA_ERRORS,
    _tenant_filter,
    schema_fingerprint,
)
from backend.modules.ontology.tabular_mapping.validation.core import (
    MappingValidationError,
    validate_tabular_ontology_mapping,
)


def run_failed_for_stale_schema(run: TabularOntologyMaterializationRun) -> bool:
    """Whether the run died because the table's schema is not the certified one.

    Both spellings count. Until the second was recognised, a table whose
    ingestion merely stopped listing the internal row-id column stranded its
    mapping for good: every refresh failed the pin check with the second
    message, the repair only looked for the first, and nothing re-pinned.
    """

    texts = [
        str(failure.get("error") or "")
        for failure in run.failures or []
        if isinstance(failure, dict)
    ]
    if run.error:
        texts.append(str(run.error))
    return any(marker in text for text in texts for marker in STALE_SCHEMA_ERRORS)


def mapping_pinned_to(mapping: TabularOntologyMapping, fingerprint: str) -> bool:
    """Whether both copies of the mapping's schema pin name ``fingerprint``."""

    return (
        mapping.schema_fingerprint == fingerprint
        and (mapping.mapping_config or {}).get("schema_fingerprint") == fingerprint
    )


def schema_drift_is_compatible(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
) -> bool:
    """Whether the mapping still validates against the table's current schema.

    Structural only: the columns and types the mapping reads, its entity type
    and its targets. The duplicate-identity profile scans the rows, which is a
    data question the run's own validation answers with its own message.
    Read-only: validation runs on a copy of the mapping config.
    """

    try:
        validate_tabular_ontology_mapping(
            session,
            datatable=datatable,
            tenant_id=tenant_id,
            mapping_config=dict(mapping.mapping_config or {}),
            allow_stale_schema=True,
            check_identity_quality=False,
        )
    except MappingValidationError:
        return False
    return True


def refresh_compatible_schema_fingerprint(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
) -> dict[str, Any] | None:
    """Re-pin ``mapping`` to the table's current schema when the drift is compatible."""

    previous_fingerprint = mapping.schema_fingerprint
    current_fingerprint = schema_fingerprint(datatable)
    if mapping_pinned_to(mapping, current_fingerprint):
        return None
    if not schema_drift_is_compatible(
        session, mapping=mapping, datatable=datatable, tenant_id=tenant_id
    ):
        return None

    mapping.schema_fingerprint = current_fingerprint
    mapping.mapping_config = {
        **(mapping.mapping_config or {}),
        "schema_fingerprint": current_fingerprint,
    }
    session.add(mapping)
    session.flush()
    return {
        "previous_schema_fingerprint": previous_fingerprint,
        "schema_fingerprint": current_fingerprint,
        "mode": "compatible_columns",
    }


def repin_for_materialization(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    source_snapshot: DataTable,
    tenant_id: uuid.UUID | None,
) -> dict[str, Any] | None:
    """Re-pin before a run validates, when the run reads the current schema.

    A run pinned to an older transaction reads that transaction's schema.
    Re-pinning the mapping to the live schema for it would move the pin
    away from what the run reads, so only a run on the current schema
    re-pins.
    """

    live = schema_fingerprint(datatable)
    if mapping_pinned_to(mapping, live) or schema_fingerprint(source_snapshot) != live:
        return None
    return refresh_compatible_schema_fingerprint(
        session, mapping=mapping, datatable=datatable, tenant_id=tenant_id
    )


def repin_compatible_mappings(
    session: Session,
    *,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> dict[uuid.UUID, dict[str, Any]]:
    """Re-pin every active, unpaused mapping on the table whose drift is compatible.

    A paused mapping is left as the operator left it.
    """

    statement = (
        select(TabularOntologyMapping)
        .where(
            TabularOntologyMapping.datatable_id == datatable.id,
            TabularOntologyMapping.project_id == project_id,
            TabularOntologyMapping.status == "active",
            col(TabularOntologyMapping.automatic_refresh_paused_at).is_(None),
        )
        .order_by(col(TabularOntologyMapping.version), col(TabularOntologyMapping.id))
    )
    repins: dict[uuid.UUID, dict[str, Any]] = {}
    for mapping in session.exec(_tenant_filter(statement, TabularOntologyMapping, tenant_id)):
        repin = refresh_compatible_schema_fingerprint(
            session, mapping=mapping, datatable=datatable, tenant_id=tenant_id
        )
        if repin is not None:
            repins[mapping.id] = repin
    return repins


__all__ = [
    "mapping_pinned_to",
    "refresh_compatible_schema_fingerprint",
    "repin_compatible_mappings",
    "repin_for_materialization",
    "run_failed_for_stale_schema",
    "schema_drift_is_compatible",
]
