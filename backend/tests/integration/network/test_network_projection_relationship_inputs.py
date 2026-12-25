"""Canonical relationship staging preserves full and incremental graph outputs."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.network.projections.evidence import EVIDENCE_CLASS_SQL
from backend.core.network.projections.materialization import materialize_network_graph_projection
from backend.core.network.projections.sql.signatures import _typed_sql
from backend.core.network.projections.sql.stages import prepare_projection_relationship_inputs
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.logical_relationships import network_relationships_sql
from backend.models.project_branches import ProjectBranch
from backend.modules.asset_graph.runtime.deadline import GraphExecutionCancelled
from backend.tests.integration.network.network_bundled_fixtures import _seed
from backend.tests.unit.network.test_network_graph_projection_incremental import (
    _projection_value_snapshot,
)

pytestmark = pytest.mark.integration


def _refresh(session, project, **kwargs):
    return materialize_network_graph_projection(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
        **kwargs,
    )


@pytest.mark.parametrize("on_branch", [False, True])
@pytest.mark.parametrize("mutation", ["source", "governance", "null_bounds", "inferred"])
def test_bundled_incremental_outputs_match_full_rebuild(db_session, project, on_branch, mutation):
    branch_id = None
    if on_branch:
        branch = ProjectBranch(
            tenant_id=project.tenant_id, project_id=project.id, name="Incremental"
        )
        db_session.add(branch)
        db_session.flush()
        branch_id = branch.id
    _seed(db_session, project, branch_id)
    statements = {
        "inferred": (
            "UPDATE entity_relationships SET properties='{\"_inferred\": null}', "
            "updated_at='2040-01-01' WHERE project_id=:id"
        ),
        "source": (
            "DELETE FROM entity_tabular_contributions WHERE project_id=:id AND row_key='source-0'"
        ),
        "governance": (
            "UPDATE entity_relationships SET review_status='rejected', updated_at='2040-01-01' "
            "WHERE project_id=:id AND relationship_type='plays'"
        ),
        "null_bounds": (
            "UPDATE tabular_relationship_bundles SET valid_from_values[1]=NULL, "
            "updated_at='2040-01-01' WHERE project_id=:id"
        ),
    }
    with selected_branch_scope(branch_id):
        projection = _refresh(db_session, project)
        db_session.commit()
        db_session.execute(text(statements[mutation]), {"id": project.id})
        db_session.commit()
        stages = []
        projection = _refresh(
            db_session,
            project,
            progress_callback=lambda stage, **_values: stages.append(stage),
        )
        assert "prepare_relationship_inputs" in stages
        assert (
            "prepare_relationship_inputs"
            in projection.metadata_json["projection_stage_timings_sec"]
        )
        incremental = _projection_value_snapshot(db_session, projection.id)
        db_session.commit()
        projection.graph_signature = "force-full-rebuild"
        projection.layout_algorithm = "force-full-rebuild"
        db_session.add(projection)
        db_session.commit()
        _refresh(db_session, project)
        assert _projection_value_snapshot(db_session, projection.id) == incremental


@pytest.mark.parametrize("on_branch", [False, True])
def test_shared_input_rows_equal_canonical_reader(db_session, project, on_branch):
    branch_id = None
    if on_branch:
        branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Inputs")
        db_session.add(branch)
        db_session.flush()
        branch_id = branch.id
    _seed(db_session, project, branch_id)
    # Valid parallel arrays may contain null IDs; staging must preserve the
    # canonical reader's single null-ID group and duplicate suppression.
    db_session.execute(
        text(
            "UPDATE tabular_relationship_bundles SET relationship_ids[2]=NULL WHERE project_id=:id"
        ),
        {"id": project.id},
    )
    params = {
        "project_id": project.id,
        "tenant_id": project.tenant_id,
        "current_project_branch_id": branch_id,
    }
    db_session.execute(
        text(
            "UPDATE entity_relationships SET properties='{\"_inferred\": null}' "
            "WHERE project_id=:id"
        ),
        {"id": project.id},
    )
    prepare_projection_relationship_inputs(db_session, params)
    columns = (
        "id, updated_at, project_id, tenant_id, project_branch_id, from_entity_id, "
        "to_entity_id, relationship_type, review_status, evidence_class"
    )
    canonical_columns = columns.replace(
        "evidence_class", f"({EVIDENCE_CLASS_SQL})::smallint AS evidence_class"
    )
    canonical = _typed_sql(
        f"SELECT {canonical_columns} "
        f"FROM ({network_relationships_sql()}) rel ORDER BY id NULLS LAST",
        include_entity_filters=False,
    )
    actual = db_session.execute(
        text(
            f"SELECT {columns} FROM network_graph_projection_relationship_inputs "
            "ORDER BY id NULLS LAST"
        )
    ).all()
    assert actual == db_session.execute(canonical, params).all()
    assert len(actual) == 3
    assert {row[-1] for row in actual} == {0, 1}
    # A new scoped call replaces the entire prior input relation.
    prepare_projection_relationship_inputs(db_session, {**params, "tenant_id": uuid.uuid4()})
    assert (
        db_session.execute(
            text("SELECT count(*) FROM network_graph_projection_relationship_inputs")
        ).scalar_one()
        == 0
    )


def test_input_stage_is_dropped_at_real_transaction_boundaries(db_session):
    bind = db_session.get_bind()
    engine = getattr(bind, "engine", bind)
    params = {"project_id": uuid.uuid4(), "tenant_id": None, "current_project_branch_id": None}
    with Session(engine) as session:
        prepare_projection_relationship_inputs(session, params)
        assert (
            session.execute(
                text("SELECT to_regclass('pg_temp.network_graph_projection_relationship_inputs')")
            ).scalar_one()
            is not None
        )
        session.commit()
        assert (
            session.execute(
                text("SELECT to_regclass('pg_temp.network_graph_projection_relationship_inputs')")
            ).scalar_one()
            is None
        )
        prepare_projection_relationship_inputs(session, params)
        session.rollback()
        assert (
            session.execute(
                text("SELECT to_regclass('pg_temp.network_graph_projection_relationship_inputs')")
            ).scalar_one()
            is None
        )


def test_cancel_after_inputs_rolls_back_temporary_snapshot(db_session, project):
    _seed(db_session, project, None)
    _refresh(db_session, project)
    db_session.commit()
    # Fixture commits release savepoints, so clear the initial full refresh
    # snapshot before checking the cancelled attempt's transaction cleanup.
    db_session.execute(text("DROP TABLE network_graph_projection_relationship_inputs"))
    db_session.commit()
    db_session.execute(
        text("UPDATE entity_relationships SET updated_at='2040-01-01' WHERE project_id=:id"),
        {"id": project.id},
    )
    db_session.commit()
    prepared = False

    def cancel(stage, **_values):
        nonlocal prepared
        if stage == "prepare_relationship_inputs":
            assert (
                db_session.execute(
                    text(
                        "SELECT to_regclass('pg_temp.network_graph_projection_relationship_inputs')"
                    )
                ).scalar_one()
                is None
            )
            prepared = True
        elif stage == "projection_rows" and prepared:
            raise GraphExecutionCancelled("Cancelled after inputs")

    with pytest.raises(GraphExecutionCancelled):
        _refresh(db_session, project, progress_callback=cancel)
    db_session.rollback()
    assert (
        db_session.execute(
            text("SELECT to_regclass('pg_temp.network_graph_projection_relationship_inputs')")
        ).scalar_one()
        is None
    )


def test_shared_inputs_preserve_revision_endpoint_mapping(db_session, project):
    from backend.models.knowledge.entities import Entity
    from backend.models.knowledge.identity_resolution import (
        EntityGraphRevision,
        EntityGraphRevisionMembership,
    )

    source, *_ = _seed(db_session, project, None)
    canonical = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Canonical source",
    )
    revision = EntityGraphRevision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        revision_number=1,
        status="active",
        source_kind="test",
    )
    db_session.add_all([canonical, revision])
    db_session.flush()
    project.active_entity_graph_revision_id = revision.id
    db_session.add(project)
    db_session.add(
        EntityGraphRevisionMembership(
            tenant_id=project.tenant_id,
            project_id=project.id,
            revision_id=revision.id,
            canonical_entity_id=canonical.id,
            member_entity_id=source.id,
            membership_status="merged",
        )
    )
    db_session.commit()
    projection = _refresh(db_session, project)
    db_session.commit()
    db_session.execute(
        text("UPDATE entity_relationships SET updated_at='2040-01-01' WHERE project_id=:id"),
        {"id": project.id},
    )
    db_session.commit()
    projection = _refresh(db_session, project)
    assert "prepare_relationship_inputs" in projection.metadata_json["projection_stage_timings_sec"]
    incremental = _projection_value_snapshot(db_session, projection.id)
    assert canonical.id in {row[0] for row in incremental[0]}
    assert source.id not in {row[0] for row in incremental[0]}
    projection.graph_signature = "force-full"
    projection.layout_algorithm = "force-full"
    db_session.add(projection)
    db_session.commit()
    _refresh(db_session, project)
    assert _projection_value_snapshot(db_session, projection.id) == incremental


def test_incremental_pipeline_reads_canonical_relationships_once(db_session, project, monkeypatch):
    _seed(db_session, project, None)
    projection = _refresh(db_session, project)
    db_session.commit()
    db_session.execute(
        text("UPDATE entity_relationships SET updated_at='2040-01-01' WHERE project_id=:id"),
        {"id": project.id},
    )
    db_session.commit()
    statements = []
    execute = db_session.execute

    def record(statement, *args, **kwargs):
        statements.append(str(statement))
        return execute(statement, *args, **kwargs)

    monkeypatch.setattr(db_session, "execute", record)
    _refresh(db_session, project)
    readers = [sql for sql in statements if "bool_or(candidate.bundled) OVER" in sql]
    assert len(readers) == 1
    assert "CREATE TEMP TABLE network_graph_projection_relationship_inputs" in readers[0]
    projection.graph_signature = "force-full"
    projection.layout_algorithm = "force-full"
    db_session.add(projection)
    db_session.commit()
    statements.clear()
    _refresh(db_session, project)
    readers = [sql for sql in statements if "bool_or(candidate.bundled) OVER" in sql]
    assert len(readers) == 1
    assert "CREATE TEMP TABLE network_graph_projection_relationship_inputs" in readers[0]


@pytest.mark.parametrize("on_branch", [False, True])
@pytest.mark.parametrize("marker", [{}, {"_inferred": None}, {"_inferred": False}])
def test_projection_inputs_preserve_large_property_evidence(db_session, project, on_branch, marker):
    from backend.models.knowledge.entities import EntityRelationship

    branch_id = None
    if on_branch:
        branch = ProjectBranch(tenant_id=project.tenant_id, project_id=project.id, name="Evidence")
        db_session.add(branch)
        db_session.flush()
        branch_id = branch.id
    _, _, _, overlap, physical, _ = _seed(db_session, project, branch_id)
    with selected_branch_scope(branch_id):
        properties = {"complete_source_text": "Source evidence " * 10_000, **marker}
        physical.properties = properties
        overlap.properties = properties
        db_session.add_all([physical, overlap])
        db_session.flush()
        params = {
            "project_id": project.id,
            "tenant_id": project.tenant_id,
            "current_project_branch_id": branch_id,
        }
        columns = (
            "id, updated_at, project_id, tenant_id, project_branch_id, from_entity_id, "
            "to_entity_id, relationship_type, review_status, evidence_class"
        )
        canonical = _typed_sql(
            "SELECT "
            + columns.replace("evidence_class", f"({EVIDENCE_CLASS_SQL})::smallint")
            + f" FROM ({network_relationships_sql()}) rel ORDER BY id",
            include_entity_filters=False,
        )
        expected = db_session.execute(canonical, params).all()
        prepare_projection_relationship_inputs(db_session, params)
        actual = db_session.execute(
            text(f"SELECT {columns} FROM network_graph_projection_relationship_inputs ORDER BY id")
        ).all()
        assert actual == expected
        classes = {row.id: row.evidence_class for row in actual}
        assert classes[physical.id] == (0 if marker else 1)
        assert classes[overlap.id] == 1
        db_session.expire_all()
        assert db_session.get(EntityRelationship, physical.id).properties == properties


def test_unchanged_trigger_reuses_projection_rows_and_layout(
    db_session, project, monkeypatch
) -> None:
    """Repeated fan-out triggers must not rebuild the whole project graph."""

    import backend.core.network.projections.binary.cache as binary_cache
    import backend.core.network.projections.layout.plan as projection_layout_plan
    import backend.core.network.projections.materialization as projection_materialization
    from backend.core.network.projections.binary.property_revision import PROPERTY_REVISION_KEY
    from backend.core.network.projections.inputs_watermark import INPUTS_AS_OF_KEY
    from backend.tests.unit.network.network_graph_projection_helpers import _seed_graph

    _ada, _lab, _relationship = _seed_graph(db_session, project)
    first = projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()
    before_metadata = dict(first.metadata_json or {})
    first_nodes = db_session.execute(
        text(
            "SELECT entity_id, x, y FROM network_graph_projection_nodes "
            "WHERE projection_id = :pid ORDER BY entity_id"
        ),
        {"pid": first.id},
    ).all()

    def fail_rebuild(*_args, **_kwargs):
        raise AssertionError("unchanged graph must not rebuild rows or layout")

    monkeypatch.setattr(projection_materialization, "materialize_projection_rows_sql", fail_rebuild)
    monkeypatch.setattr(projection_layout_plan, "_apply_stable_layout", fail_rebuild)
    geo_checks = []
    monkeypatch.setattr(
        projection_materialization,
        "ensure_geo_placement_current",
        lambda *_args, **_kwargs: geo_checks.append(True) or None,
    )
    monkeypatch.setattr(
        projection_materialization, "ensure_network_graph_binary_overview_artifact", fail_rebuild
    )
    monkeypatch.setattr(
        projection_materialization, "ensure_network_graph_binary_ids_artifact", fail_rebuild
    )
    monkeypatch.setattr(
        projection_materialization, "ensure_network_graph_binary_artifact", fail_rebuild
    )
    monkeypatch.setattr(binary_cache, "ensure_network_graph_binary_window_artifact", fail_rebuild)
    second = projection_materialization.materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=False,
    )
    db_session.commit()

    assert second.id == first.id
    assert geo_checks == [True]
    current_metadata = dict(second.metadata_json)
    # Each trigger restates when it last looked at the inputs.
    assert current_metadata.pop(INPUTS_AS_OF_KEY) > before_metadata.pop(INPUTS_AS_OF_KEY)
    assert current_metadata.pop(PROPERTY_REVISION_KEY) != before_metadata.pop(PROPERTY_REVISION_KEY)
    assert current_metadata == before_metadata
    assert (
        db_session.execute(
            text(
                "SELECT entity_id, x, y FROM network_graph_projection_nodes "
                "WHERE projection_id = :pid ORDER BY entity_id"
            ),
            {"pid": second.id},
        ).all()
        == first_nodes
    )
