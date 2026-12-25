"""Physical and compact relationship parity through persisted graph exports."""

from __future__ import annotations

import json
import struct
import uuid
from datetime import UTC, datetime

from sqlalchemy import text

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.tabular_relationship_bundles import TabularRelationshipBundle
from backend.models.tables.tabular_ontology import EntityTabularContribution, TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundles import (
    append_relationship_bundle_observation,
    new_relationship_bundle_value,
)
from backend.tests.integration.ontology.test_relationship_bundle_publisher import _run


def _seed(session, project, branch_id):
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Inherited target",
    )
    session.add(target)
    session.flush()
    with selected_branch_scope(branch_id):
        run = _run(session, project)
        session.execute(
            text("UPDATE data_tables SET pg_table_name=:name WHERE id=:id"),
            {"name": f"network_probe_{run.id.hex}", "id": run.datatable_id},
        )
        mapping = session.get(TabularOntologyMapping, run.mapping_id)
        mapping.mapping_config = {
            **mapping.mapping_config,
            "relationship_mappings": [{"relationship_type": "plays"}],
        }
        source = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name="Source",
        )
        other = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name="Other",
        )
        session.add_all([source, other])
        session.flush()
        overlap = EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_type="plays",
            valid_from=datetime(1990, 1, 1, tzinfo=UTC),
            review_status="accepted",
        )
        physical = EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=target.id,
            to_entity_id=other.id,
            relationship_type="knows",
            review_status="accepted",
        )
        projection = OntologyProjectionRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind="datatable",
            source_asset_id=run.datatable_id,
            projector_id="tabular_relationship_join",
            write_scope="test",
            status="completed",
        )
        session.add_all([overlap, physical, projection])
        session.flush()
        bundled_id = uuid.uuid4()
        for index in range(2):
            key = f"source-{index}"
            session.add(
                EntityTabularContribution(
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                    datatable_id=run.datatable_id,
                    mapping_id=run.mapping_id,
                    materialization_run_id=run.id,
                    entity_id=source.id,
                    row_key=key,
                    projection_run_id=projection.id,
                    source_asset_kind="datatable",
                    source_asset_id=run.datatable_id,
                )
            )
            bundle = new_relationship_bundle_value(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch_id,
                mapping_id=run.mapping_id,
                projection_run_id=projection.id,
                relationship_projection_run_id=projection.id,
                source_entity_id=source.id,
                row_key=key,
            )
            for edge_id, endpoint in [(overlap.id, target.id), (bundled_id, other.id)]:
                append_relationship_bundle_observation(
                    bundle,
                    relationship_id=edge_id,
                    target_entity_id=endpoint,
                    evidence_id=uuid.uuid4(),
                    mapping_ordinal=0,
                    valid_from=datetime(2026, 1 + index, 1, tzinfo=UTC),
                    valid_to=None
                    if edge_id == bundled_id
                    else datetime(2026, 2 + index, 1, tzinfo=UTC),
                )
            session.add(TabularRelationshipBundle(**bundle))
        session.commit()
    return source, target, other, overlap, physical, bundled_id


def _arrays(payload):
    header_length = struct.unpack_from("<I", payload, 8)[0]
    header = json.loads(payload[12 : 12 + header_length])
    offset = (12 + header_length + 3) // 4 * 4
    arrays = {}
    formats = {
        "uint8": "B",
        "uint16": "H",
        "uint32": "I",
        "int16": "h",
        "int32": "i",
        "float32": "f",
        "float64": "d",
    }
    for name, kind, count in header["arrays"]:
        if kind != "uint8":
            offset = (offset + 3) // 4 * 4
        code = formats[kind]
        arrays[name] = struct.unpack_from(f"<{count}{code}", payload, offset)
        offset += struct.calcsize(code) * count
    assert offset == len(payload)
    return header, arrays
