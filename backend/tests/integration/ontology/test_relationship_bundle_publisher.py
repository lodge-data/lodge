"""PostgreSQL publication of bounded relationship bundle chunks."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping import schema_fingerprint
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundle_publisher import (
    finalize_relationship_bundle_observations,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundle_staging import (
    stage_relationship_bundle_observations,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundles import (
    append_relationship_bundle_observation,
    new_relationship_bundle_value,
)
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch

pytestmark = pytest.mark.integration


def _run(db_session: Session, project: Project) -> TabularOntologyMaterializationRun:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Bounded publisher probe",
        pg_table_name="test_bounded_publisher_probe",
        source_path="test://bounded-publisher-probe",
        source_filename="probe.csv",
        columns=[{"name": "source_id", "type": "TEXT"}],
        row_count=2,
    )
    db_session.add(table)
    db_session.flush()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Bounded publisher probe",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config={"entity_type": "publisher_probe", "identity_columns": ["source_id"]},
    )
    db_session.add(mapping)
    db_session.flush()
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="running",
    )
    db_session.add(run)
    db_session.flush()
    return run


def test_publisher_writes_bounded_chunks_and_replays_stamps(
    db_session: Session,
    project: Project,
) -> None:
    run = _run(db_session, project)
    scratch = RunScratch(db_session, run_id=run.id)
    bundle = new_relationship_bundle_value(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=None,
        mapping_id=run.mapping_id,
        projection_run_id=uuid.uuid4(),
        relationship_projection_run_id=uuid.uuid4(),
        source_entity_id=uuid.uuid4(),
        row_key="high-fanout-row",
    )
    for ordinal in range(5_001):
        append_relationship_bundle_observation(
            bundle,
            relationship_id=uuid.uuid5(uuid.NAMESPACE_URL, f"relationship-{ordinal}"),
            target_entity_id=uuid.uuid5(uuid.NAMESPACE_URL, f"target-{ordinal}"),
            evidence_id=uuid.uuid5(uuid.NAMESPACE_URL, f"evidence-{ordinal}"),
            mapping_ordinal=ordinal % 2,
            valid_from=None,
            valid_to=None,
        )
    stage_relationship_bundle_observations(
        db_session, [bundle], run_id=run.id, generation=scratch.generation
    )

    changed = finalize_relationship_bundle_observations(
        db_session,
        run_id=run.id,
        generation=scratch.generation,
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=None,
        mapping_id=run.mapping_id,
    )

    published = db_session.execute(
        text(
            "SELECT chunk_ordinal, bundle_id, cardinality(relationship_ids) AS count "
            "FROM tabular_relationship_bundles WHERE mapping_id=:mapping_id "
            "ORDER BY chunk_ordinal"
        ),
        {"mapping_id": run.mapping_id},
    ).all()
    assert changed == 2
    assert [(row.chunk_ordinal, row.count) for row in published] == [(0, 5_000), (1, 1)]
    assert published[0].bundle_id == bundle["bundle_id"]
    assert published[1].bundle_id == uuid.uuid5(bundle["bundle_id"], "1")

    next_projection_run_id = uuid.uuid4()
    next_relationship_projection_run_id = uuid.uuid4()
    replay = {
        **bundle,
        "projection_run_id": next_projection_run_id,
        "relationship_projection_run_id": next_relationship_projection_run_id,
    }
    stage_relationship_bundle_observations(
        db_session, [replay], run_id=run.id, generation=scratch.generation
    )
    assert (
        finalize_relationship_bundle_observations(
            db_session,
            run_id=run.id,
            generation=scratch.generation,
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=None,
            mapping_id=run.mapping_id,
        )
        == 2
    )
    assert (
        finalize_relationship_bundle_observations(
            db_session,
            run_id=run.id,
            generation=scratch.generation,
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=None,
            mapping_id=run.mapping_id,
        )
        == 0
    )
    stamped = db_session.execute(
        text(
            "SELECT projection_run_id, relationship_projection_run_id "
            "FROM tabular_relationship_bundles WHERE mapping_id=:mapping_id "
            "AND chunk_ordinal=0"
        ),
        {"mapping_id": run.mapping_id},
    ).one()
    assert stamped.projection_run_id == next_projection_run_id
    assert stamped.relationship_projection_run_id == next_relationship_projection_run_id

    def published_observations():
        return db_session.execute(
            text(
                "SELECT relationship_id, target_entity_id, evidence_id, mapping_ordinal "
                "FROM tabular_relationship_bundles bundle CROSS JOIN LATERAL unnest("
                "bundle.relationship_ids, bundle.target_entity_ids, bundle.evidence_ids, "
                "bundle.mapping_ordinals) AS observation(relationship_id, target_entity_id, "
                "evidence_id, mapping_ordinal) WHERE bundle.mapping_id=:mapping_id "
                "ORDER BY mapping_ordinal, relationship_id"
            ),
            {"mapping_id": run.mapping_id},
        ).all()

    expected = sorted(
        zip(
            bundle["relationship_ids"],
            bundle["target_entity_ids"],
            bundle["evidence_ids"],
            bundle["mapping_ordinals"],
        ),
        key=lambda row: (row[3], row[0]),
    )
    assert published_observations() == expected

    arguments = dict(
        run_id=run.id,
        generation=scratch.generation,
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=None,
        mapping_id=run.mapping_id,
    )
    db_session.execute(
        text(
            "UPDATE tabular_materialization_run_relationship_observations "
            "SET relationship_projection_run_id=:stamp WHERE run_id=:run_id "
            "AND generation=:generation"
        ),
        {"stamp": uuid.uuid4(), "run_id": run.id, "generation": scratch.generation},
    )

    def cancel_after_write(stage, processed, total):
        if processed:
            raise RuntimeError("operator cancelled publication")

    with pytest.raises(RuntimeError, match="operator cancelled publication"):
        with db_session.begin_nested():
            finalize_relationship_bundle_observations(
                db_session,
                **arguments,
                progress_callback=cancel_after_write,
            )
    assert published_observations() == expected
    stamps = (
        db_session.execute(
            text(
                "SELECT DISTINCT relationship_projection_run_id FROM tabular_relationship_bundles "
                "WHERE mapping_id=:mapping_id"
            ),
            {"mapping_id": run.mapping_id},
        )
        .scalars()
        .all()
    )
    assert stamps == [next_relationship_projection_run_id]

    db_session.execute(
        text(
            "DELETE FROM tabular_materialization_run_relationship_observations "
            "WHERE run_id=:run_id AND generation=:generation AND evidence_id<>:keep"
        ),
        {"run_id": run.id, "generation": scratch.generation, "keep": bundle["evidence_ids"][0]},
    )
    assert finalize_relationship_bundle_observations(db_session, **arguments) == 2
    assert published_observations() == [
        tuple(
            column[0]
            for column in (
                bundle["relationship_ids"],
                bundle["target_entity_ids"],
                bundle["evidence_ids"],
                bundle["mapping_ordinals"],
            )
        )
    ]

    scratch.write_keys("entity_key", {bundle["row_key"]: False})
    db_session.execute(
        text(
            "DELETE FROM tabular_materialization_run_relationship_observations "
            "WHERE run_id=:run_id AND generation=:generation"
        ),
        {"run_id": run.id, "generation": scratch.generation},
    )
    assert finalize_relationship_bundle_observations(db_session, **arguments) == 1
    assert published_observations() == []
