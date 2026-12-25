from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.models.assets.edges import AssetEdge, EmitterEnvelope
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.lineage_maintenance.asset_edges import (
    compact_tabular_entity_lineage_envelopes,
)
from backend.modules.ontology.tabular_mapping.materialization.provenance import (
    PendingTabularEntityLineage,
    _tabular_entity_lineage_values,
)
from backend.modules.provenance import PROVENANCE_ENVELOPE_KEY


def test_tabular_entity_lineage_values_omit_redundant_envelope() -> None:
    values = _tabular_entity_lineage_values(
        PendingTabularEntityLineage(
            datatable_id=uuid.uuid4(),
            entity_id=uuid.uuid4(),
            row_key="row-1",
            identities={"trial_id": "NCT00000001"},
            mapping_id=uuid.uuid4(),
            materialization_run_id=uuid.uuid4(),
            entity_type="clinical_trial",
            tenant_id=uuid.uuid4(),
            actor_id=uuid.uuid4(),
            emitter=EmitterEnvelope(tool_name="tabular_ontology.materialize"),
        )
    )

    assert values["locator"] == {
        "row_key": "row-1",
        "identity": {"trial_id": "NCT00000001"},
    }
    assert values["edge_metadata"]["entity_type"] == "clinical_trial"
    assert values["edge_metadata"]["emitter_tool_name"] == "tabular_ontology.materialize"
    assert PROVENANCE_ENVELOPE_KEY not in values["edge_metadata"]


def _endpoints(session: Session, project: Project) -> tuple[uuid.UUID, uuid.UUID]:
    table = DataTable(
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name="Source",
        pg_table_name=f"test_{uuid.uuid4().hex}",
    )
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="trial",
        canonical_name="Test record",
    )
    session.add(table)
    session.add(entity)
    session.flush()
    return table.id, entity.id


def test_compact_tabular_entity_lineage_envelopes(db_session: Session, project: Project) -> None:
    compactable_id = uuid.uuid4()
    preserved_id = uuid.uuid4()
    source_id, target_id = _endpoints(db_session, project)
    preserved_source_id, preserved_target_id = _endpoints(db_session, project)
    db_session.add(
        AssetEdge(
            id=compactable_id,
            tenant_id=project.tenant_id,
            upstream_kind="datatable",
            upstream_id=source_id,
            downstream_kind="entity",
            downstream_id=target_id,
            edge_type="produces",
            locator={"row_key": "row-1"},
            edge_metadata={
                "mapping_id": str(uuid.uuid4()),
                "materialization_run_id": str(uuid.uuid4()),
                "entity_type": "trial",
                PROVENANCE_ENVELOPE_KEY: {"schema": "lodge.provenance.envelope.v1"},
            },
        )
    )
    db_session.add(
        AssetEdge(
            id=preserved_id,
            tenant_id=project.tenant_id,
            upstream_kind="datatable",
            upstream_id=preserved_source_id,
            downstream_kind="entity",
            downstream_id=preserved_target_id,
            edge_type="produces",
            locator={"row_key": "row-2"},
            edge_metadata={
                "materialization_run_id": str(uuid.uuid4()),
                "entity_type": "trial",
                PROVENANCE_ENVELOPE_KEY: {"schema": "lodge.provenance.envelope.v1"},
            },
        )
    )
    db_session.flush()

    dry_run = compact_tabular_entity_lineage_envelopes(db_session, dry_run=True)
    assert dry_run.candidate_rows == 1
    assert dry_run.rows_compacted == 0

    result = compact_tabular_entity_lineage_envelopes(db_session, batch_size=1)
    assert result.candidate_rows == 1
    assert result.rows_compacted == 1
    assert result.batches == 1

    compacted = db_session.get(AssetEdge, compactable_id)
    preserved = db_session.get(AssetEdge, preserved_id)
    assert compacted is not None
    assert preserved is not None
    assert compacted.edge_metadata is not None
    assert compacted.edge_metadata["entity_type"] == "trial"
    assert PROVENANCE_ENVELOPE_KEY not in compacted.edge_metadata
    assert preserved.edge_metadata is not None
    assert PROVENANCE_ENVELOPE_KEY in preserved.edge_metadata


def test_compaction_respects_max_batches(db_session: Session, project: Project) -> None:
    edge_ids = [uuid.uuid4(), uuid.uuid4()]
    for edge_id in edge_ids:
        source_id, target_id = _endpoints(db_session, project)
        db_session.add(
            AssetEdge(
                id=edge_id,
                tenant_id=project.tenant_id,
                upstream_kind="datatable",
                upstream_id=source_id,
                downstream_kind="entity",
                downstream_id=target_id,
                edge_type="produces",
                locator={"row_key": str(edge_id)},
                edge_metadata={
                    "mapping_id": str(uuid.uuid4()),
                    "materialization_run_id": str(uuid.uuid4()),
                    "entity_type": "publication",
                    PROVENANCE_ENVELOPE_KEY: {"schema": "lodge.provenance.envelope.v1"},
                },
            )
        )
    db_session.flush()

    result = compact_tabular_entity_lineage_envelopes(
        db_session,
        batch_size=1,
        max_batches=1,
    )

    assert result.candidate_rows == 2
    assert result.rows_compacted == 1
    remaining = compact_tabular_entity_lineage_envelopes(db_session, dry_run=True)
    assert remaining.candidate_rows == 1
