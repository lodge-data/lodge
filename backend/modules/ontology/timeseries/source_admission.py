"""Apply a caller's record and field permissions to each summary source."""

from __future__ import annotations

import uuid
from collections.abc import Collection, Sequence

from sqlmodel import Session

from backend.modules.ontology.timeseries.cohort import CohortSource
from backend.modules.ontology.timeseries.direct_access import admitted_direct_fields
from backend.modules.ontology.timeseries.source_tables import source_table_denials
from backend.modules.permissions.data_access.record_admission import assert_governed


def admitted_summary_sources(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    sources: Sequence[CohortSource],
    property_names: Collection[str],
    required: Collection[str],
) -> tuple[list[CohortSource], list[str]]:
    """Return visible sources and source/property pairs refused for aggregation.

    Required anchor and group properties determine cohort membership. A source
    missing one cannot contribute; other protected properties are withheld
    individually so unrelated visible values remain available.
    """
    assert_governed(session)
    allowed = admitted_direct_fields(
        session,
        source_ids={source.source_entity_id for source in sources},
        property_names=property_names,
        operation="aggregate",
        scope=(project_id, tenant_id),
    )
    names, needed = set(property_names), set(required)
    refused, table_fields = source_table_denials(
        session, project_id=project_id, sources=sources, property_names=names
    )
    admitted: list[CohortSource] = []
    denied: list[str] = []
    for source in sources:
        if source.source_ref_id in refused:
            continue
        fields = allowed.get(source.source_entity_id, set()) - table_fields.get(
            source.source_ref_id, set()
        )
        if not needed.issubset(fields):
            continue
        admitted.append(source)
        denied.extend(f"{source.source_ref_id}/{name}" for name in sorted(names - fields))
    return admitted, denied
