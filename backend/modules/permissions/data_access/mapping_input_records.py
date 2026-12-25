"""Read every record one mapping wrote, for an access-input approval of it.

A mapping approval confirms the sheet as mapped, not one sync of it: later
syncs are admitted under it as they run (``source_input_authority``), so the
records earlier syncs wrote are attested with it too. Otherwise a rule change
would leave every record from an earlier sync held, with no way to confirm it.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.assets.types import AssetKind
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    tabular_relationship_projector_id,
)
from backend.modules.permissions.data_access.bundled_relationships import bundled_record_positions
from backend.modules.permissions.data_access.evaluation import Record
from backend.modules.permissions.data_access.record_source import (
    ScanPosition,
    _has_column,
    _row_json,
    table_of,
)

# A relationship row records no mapping. The mapping's join projector writes a
# contribution for each relationship it asserts now, so those name the rows. A
# reviewed fact may carry any projector id, so the contribution's projection
# run must also be one the sheet itself started: only materialization and the
# sheet's fact-lift sync stamp a mapping id into a run's metadata. Starting
# from the contributions keeps a small sheet's review off the project's other
# relationships (ix_ontology_relationship_contrib_scope).
_RELATIONSHIP_SOURCE = (
    "t.id IN (SELECT c.relationship_id FROM ontology_relationship_contributions c "
    "JOIN ontology_projection_runs run ON run.id=c.projection_run_id "
    "WHERE c.tenant_id=(SELECT m.tenant_id FROM tabular_ontology_mappings m "
    "WHERE m.id=:mapping) AND c.projector_id=:projector AND c.project_id=:project "
    "AND c.status='active' AND run.metadata_json->>'mapping_id'=CAST(:mapping AS text))"
)


def _physical_source(session: Session, kind: AssetKind) -> tuple[str, str] | None:
    """The table holding ``kind`` and the predicate naming the rows a mapping wrote."""
    table = table_of(kind)
    if kind == AssetKind.RELATIONSHIP:
        return table, _RELATIONSHIP_SOURCE
    if _has_column(session, table, "source_mapping_id"):
        return table, "t.source_mapping_id=:mapping"
    return None


def _params(project: uuid.UUID, mapping: uuid.UUID) -> dict[str, object]:
    return {
        "project": project,
        "mapping": mapping,
        "projector": tabular_relationship_projector_id(mapping),
    }


def mapping_record_count(
    session: Session,
    project: uuid.UUID,
    kind: AssetKind,
    mapping: uuid.UUID,
) -> int:
    """Count matching physical records and estimate matching bundled slots."""
    params = _params(project, mapping)
    source = _physical_source(session, kind)
    count = 0
    if source:
        table, predicate = source
        count = int(
            session.scalar(
                text(f"SELECT count(*) FROM {table} t WHERE t.project_id=:project AND {predicate}"),
                params,
            )
            or 0
        )
    if kind == AssetKind.RELATIONSHIP:
        count += int(
            session.scalar(
                text(
                    "SELECT coalesce(sum(cardinality(relationship_ids)),0) "
                    "FROM tabular_relationship_bundles "
                    "WHERE project_id=:project AND mapping_id=:mapping"
                ),
                params,
            )
            or 0
        )
    return count


def mapping_record_positions(
    session: Session,
    project: uuid.UUID,
    kind: AssetKind,
    mapping: uuid.UUID,
    *,
    limit: int,
    start: ScanPosition | None = None,
) -> Iterator[tuple[list[Record], ScanPosition]]:
    """Every record ``mapping`` wrote, with the position after each page, resumable from ``start``.

    Keeps all branches, archived records, full values, and the usual row locks.
    Filtering precedes property expansion and locking. Unrelated records can
    neither slow this source review nor make it contend with their writers.
    """
    start = start or ScanPosition()
    source = _physical_source(session, kind)
    if source and start.bundle is None:
        table, predicate = source
        # The approval worker keeps rows naming its mapping, as bundle rows do.
        # The input digest reads fixed identity fields and the rule's own
        # field paths, so naming the source does not change any evidence.
        statement = text(
            f"SELECT {_row_json(kind)} || jsonb_build_object('source_mapping_id',"
            f"CAST(:mapping AS text)) FROM {table} t WHERE t.project_id=:project "
            f"AND {predicate} AND (CAST(:after AS uuid) IS NULL OR t.id>CAST(:after AS uuid)) "
            "ORDER BY t.id LIMIT :limit FOR UPDATE NOWAIT"
        )
        params = _params(project, mapping)
        after = start.after
        while True:
            page = list(session.scalars(statement, params | {"after": after, "limit": limit}))
            if not page:
                break
            after = uuid.UUID(str(page[-1]["id"]))
            yield page, ScanPosition(after=after)
    if kind == AssetKind.RELATIONSHIP:
        for page, cursor in bundled_record_positions(
            session,
            project,
            limit=limit,
            include_branches=True,
            for_update=True,
            mapping_source=mapping,
            start=start.bundle,
        ):
            yield page, ScanPosition(bundle=cursor)
