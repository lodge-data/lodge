"""Direct transform lineage helper and transform-node edge tests."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.core.security.sql_safety import build_data_table_name
from backend.core.transforms.execution.sql import execute_sql_transform
from backend.core.transforms.lineage import emit_transform_lineage
from backend.models.assets.edges import AssetEdge
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.tests.unit.pipelines.transform_lineage_helpers import (
    edges_into,
    materializations_for,
    seed_input,
    seed_transform,
)

pytestmark = pytest.mark.unit


class TestEmitHelperDefense:
    """Direct tests of the helper's defensive branches.

    These paths are unreachable through the API, where Pydantic validators reject
    malformed inputs, but matter for stale rows or hand-edited JSONB.
    """

    def test_unrecognized_input_kind_skipped(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        downstream = seed_input(db_session, project, suffix="def_out", rows=[])
        good_input = seed_input(db_session, project, suffix="def_good", rows=[])
        transform = seed_transform(
            db_session,
            project,
            display_name="malformed",
            kind="sql",
            source_code="SELECT 1",
            inputs=[
                {"kind": "datatable", "id": str(good_input.id)},
                {"kind": "not_a_real_kind", "id": str(uuid.uuid4())},
                {"kind": "datatable", "id": "not-a-uuid"},
                "this is not a dict",
            ],
        )
        emit_transform_lineage(
            db_session,
            transform,
            output_asset_kind="datatable",
            output_asset_id=downstream.id,
            row_count=0,
        )
        db_session.commit()

        edges = edges_into(db_session, downstream.id)
        derived = [edge for edge in edges if edge.edge_type == "derived_from"]
        assert len(derived) == 1
        assert derived[0].upstream_id == good_input.id

        produces = [edge for edge in edges if edge.edge_type == "produces"]
        assert len(produces) == 1
        assert produces[0].upstream_id == transform.id

    def test_cross_project_input_rejected_at_emit_layer(
        self,
        db_session: Session,
        project: Project,
        admin_user,
    ) -> None:
        other_project = Project(
            id=uuid.uuid4(),
            name="other",
            description="",
            owner_id=admin_user.id,
        )
        db_session.add(other_project)
        db_session.commit()

        other_input = seed_input(db_session, other_project, suffix="cross_in", rows=[])
        downstream = seed_input(db_session, project, suffix="cross_out", rows=[])
        good_input = seed_input(db_session, project, suffix="cross_good", rows=[])
        transform = seed_transform(
            db_session,
            project,
            display_name="cross_emit",
            kind="sql",
            source_code="SELECT 1",
            inputs=[
                {"kind": "datatable", "id": str(good_input.id)},
                {"kind": "datatable", "id": str(other_input.id)},
            ],
        )
        emit_transform_lineage(
            db_session,
            transform,
            output_asset_kind="datatable",
            output_asset_id=downstream.id,
            row_count=0,
        )
        db_session.commit()

        edges = edges_into(db_session, downstream.id)
        upstream_ids = {edge.upstream_id for edge in edges}
        assert good_input.id in upstream_ids
        assert other_input.id not in upstream_ids

        events = materializations_for(db_session, downstream.id)
        metadata = events[0].metadata_json or {}
        assert metadata["declared_input_count"] == 2
        assert metadata["emitted_input_count"] == 1

    def test_unknown_output_kind_skips_emission_entirely(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        upstream = seed_input(db_session, project, suffix="def_unk_out", rows=[])
        transform = seed_transform(
            db_session,
            project,
            display_name="unknown_out",
            kind="sql",
            source_code="SELECT 1",
            inputs=[{"kind": "datatable", "id": str(upstream.id)}],
        )
        downstream_id = uuid.uuid4()

        emit_transform_lineage(
            db_session,
            transform,
            output_asset_kind="not_a_real_kind",
            output_asset_id=downstream_id,
            row_count=0,
        )
        db_session.commit()

        assert edges_into(db_session, downstream_id) == []

    def test_savepoint_isolates_lineage_failure(
        self,
        db_session: Session,
        project: Project,
        monkeypatch,
    ) -> None:
        upstream = seed_input(db_session, project, suffix="sp_up", rows=[])
        downstream_id = uuid.uuid4()
        transform = seed_transform(
            db_session,
            project,
            display_name="sp_fail",
            kind="sql",
            source_code="SELECT 1",
            inputs=[{"kind": "datatable", "id": str(upstream.id)}],
        )

        canary_id = uuid.uuid4()
        canary = DataTable(
            id=canary_id,
            project_id=project.id,
            display_name="canary",
            pg_table_name=build_data_table_name(project.id, "sp_canary"),
            columns=[],
            row_count=0,
            source_filename="c.csv",
        )
        db_session.add(canary)
        db_session.flush()

        import backend.core.transforms.lineage as lineage_mod

        def _broken_edge(*args, **kwargs):
            raise RuntimeError("simulated edge write failure")

        monkeypatch.setattr(lineage_mod, "record_edge", _broken_edge)

        with pytest.raises(RuntimeError, match="simulated edge write failure"):
            emit_transform_lineage(
                db_session,
                transform,
                output_asset_kind="datatable",
                output_asset_id=downstream_id,
                row_count=0,
            )

        db_session.commit()
        assert db_session.get(DataTable, canary_id) is not None
        assert edges_into(db_session, downstream_id) == []


class TestTransformAsNode:
    """Transform is a first-class graph node in emitted lineage."""

    def test_transform_input_and_output_edges_emitted(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        first_input = seed_input(
            db_session,
            project,
            suffix="node_a",
            rows=[{"id": 1, "label": "x"}],
        )
        second_input = seed_input(
            db_session,
            project,
            suffix="node_b",
            rows=[{"id": 2, "label": "y"}],
        )
        transform = seed_transform(
            db_session,
            project,
            display_name="node_join",
            kind="sql",
            source_code=(
                f'SELECT * FROM "{first_input.pg_table_name}" '
                f'UNION ALL SELECT * FROM "{second_input.pg_table_name}"'
            ),
            inputs=[
                {"kind": "datatable", "id": str(first_input.id)},
                {"kind": "datatable", "id": str(second_input.id)},
            ],
        )
        result = execute_sql_transform(db_session, transform)
        db_session.commit()

        input_to_transform = list(
            db_session.scalars(
                select(AssetEdge).where(
                    col(AssetEdge.downstream_kind) == "transform",
                    col(AssetEdge.downstream_id) == transform.id,
                )
            )
        )
        assert {edge.upstream_id for edge in input_to_transform} == {
            first_input.id,
            second_input.id,
        }
        assert all(edge.edge_type == "consumed_by" for edge in input_to_transform)

        transform_to_output = list(
            db_session.scalars(
                select(AssetEdge).where(
                    col(AssetEdge.upstream_kind) == "transform",
                    col(AssetEdge.upstream_id) == transform.id,
                )
            )
        )
        assert len(transform_to_output) == 1
        assert transform_to_output[0].downstream_id == result.output_datatable_id
        assert transform_to_output[0].edge_type == "produces"

    def test_transform_node_edges_dedup_on_rerun(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        upstream = seed_input(
            db_session,
            project,
            suffix="node_re",
            rows=[{"id": 1, "label": "x"}],
        )
        transform = seed_transform(
            db_session,
            project,
            display_name="node_rerun",
            kind="sql",
            source_code=f'SELECT * FROM "{upstream.pg_table_name}"',
            inputs=[{"kind": "datatable", "id": str(upstream.id)}],
        )
        execute_sql_transform(db_session, transform)
        db_session.commit()
        execute_sql_transform(db_session, transform)
        db_session.commit()

        input_to_transform = list(
            db_session.scalars(
                select(AssetEdge).where(
                    col(AssetEdge.downstream_kind) == "transform",
                    col(AssetEdge.downstream_id) == transform.id,
                )
            )
        )
        assert len(input_to_transform) == 1

        transform_to_output = list(
            db_session.scalars(
                select(AssetEdge).where(
                    col(AssetEdge.upstream_kind) == "transform",
                    col(AssetEdge.upstream_id) == transform.id,
                )
            )
        )
        assert len(transform_to_output) == 1
