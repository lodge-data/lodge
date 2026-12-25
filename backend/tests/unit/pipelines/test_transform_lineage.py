"""Tests for transform-as-asset lineage emission.

Pins:

- After execute_sql_transform / execute_python_transform stamps
  the output asset, ``emit_transform_lineage`` writes one
  ``derived_from`` edge per declared input AND one
  ``asset_materializations`` row carrying transform metadata.
- Idempotent across re-runs: edge dedup means the same input →
  output pair on the second run does NOT create a duplicate
  edge. The materialization stream IS append-only — a re-run
  produces a second event row, which is the right semantic
  (every run is a distinct materialization).
- A bad input pointer (missing/unrecognized kind, malformed id)
  is SKIPPED with a warning rather than aborting the rest of
  the emission. The transform input validators reject these at
  the API boundary; the helper's defense is for stale rows /
  hand-edited JSONB.
- SAVEPOINT isolation: a lineage write that fails (e.g. an
  oversized metadata payload that hits the cap then keeps
  failing) MUST NOT roll back the outer transaction holding the
  transform's own materialization.
"""

from __future__ import annotations

import textwrap
import uuid

import pytest
from sqlmodel import Session

from backend.core.transforms.errors import TransformExecutionError
from backend.core.transforms.execution.python import execute_python_transform
from backend.core.transforms.execution.sql import execute_sql_transform
from backend.core.transforms.lineage import emit_transform_lineage
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import DataTableTransaction
from backend.tests.unit.pipelines.transform_lineage_helpers import (
    FAST_PYTHON_EXECUTOR_KW,
    edges_into,
    materializations_for,
    seed_input,
    seed_transform,
)

pytestmark = pytest.mark.unit


class TestSqlExecutorEmitsLineage:
    def test_one_edge_per_input_plus_materialization(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        a = seed_input(db_session, project, suffix="lin_sql_a", rows=[{"id": 1, "label": "x"}])
        b = seed_input(db_session, project, suffix="lin_sql_b", rows=[{"id": 2, "label": "y"}])
        t = seed_transform(
            db_session,
            project,
            display_name="sql_join",
            kind="sql",
            source_code=(
                f'SELECT * FROM "{a.pg_table_name}" UNION ALL SELECT * FROM "{b.pg_table_name}"'
            ),
            inputs=[
                {"kind": "datatable", "id": str(a.id)},
                {"kind": "datatable", "id": str(b.id)},
            ],
        )
        result = execute_sql_transform(db_session, t)
        db_session.commit()

        edges = edges_into(db_session, result.output_datatable_id)
        # Datatable-side derived_from edges plus the transform-as-node
        # 'produces' edge.
        derived_edges = [e for e in edges if e.edge_type == "derived_from"]
        upstreams = sorted((e.upstream_id, e.edge_type) for e in derived_edges)
        assert upstreams == sorted([(a.id, "derived_from"), (b.id, "derived_from")])
        for edge in derived_edges:
            assert edge.edge_metadata is not None
            assert edge.edge_metadata["transform_id"] == str(t.id)
            assert edge.edge_metadata["transform_kind"] == "sql"
        # Transform-as-node edges.
        transform_output_edges = [
            e for e in edges if e.edge_type == "produces" and e.upstream_id == t.id
        ]
        assert len(transform_output_edges) == 1

        # Materialization event landed.
        events = materializations_for(db_session, result.output_datatable_id)
        assert len(events) == 1
        meta = events[0].metadata_json or {}
        assert meta["transform_id"] == str(t.id)
        assert meta["transform_name"] == "sql_join"
        assert meta["transform_kind"] == "sql"
        assert meta["row_count"] == result.row_count
        assert meta["declared_input_count"] == 2
        assert meta["emitted_input_count"] == 2

    def test_idempotent_edges_on_rerun(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Edge dedup is on (upstream, downstream, edge_type) —
        a re-run of the same transform must NOT create duplicate
        edges. Pin this so a future change to the dedup key
        ships a failing test before reaching prod."""
        a = seed_input(db_session, project, suffix="lin_idem", rows=[{"id": 1, "label": "x"}])
        t = seed_transform(
            db_session,
            project,
            display_name="idem_run",
            kind="sql",
            source_code=f'SELECT * FROM "{a.pg_table_name}"',
            inputs=[{"kind": "datatable", "id": str(a.id)}],
        )
        first = execute_sql_transform(db_session, t)
        db_session.commit()
        second = execute_sql_transform(db_session, t)
        db_session.commit()

        # Pin the re-run contract: same output asset id (the
        # SQL executor updates in-place; if a future change
        # ever minted a new id on re-run, querying by
        # first.output_datatable_id alone would pass with the
        # wrong row).
        assert second.output_datatable_id == first.output_datatable_id
        edges = edges_into(db_session, first.output_datatable_id)
        # 1 derived_from (input→output) + 1 produces (transform→output) = 2.
        # Both are dedup-keyed by (upstream, downstream, edge_type), so
        # rerun doesn't duplicate either.
        derived_count = sum(1 for e in edges if e.edge_type == "derived_from")
        produces_count = sum(1 for e in edges if e.edge_type == "produces")
        assert derived_count == 1
        assert produces_count == 1
        # Materializations DO append on every run — distinct
        # rows, not idempotent.
        events = materializations_for(db_session, first.output_datatable_id)
        assert len(events) == 2

    def test_pipeline_context_flows_to_materialization_and_edges(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        upstream = seed_input(
            db_session,
            project,
            suffix="ctx_up",
            rows=[{"id": 1, "label": "x"}],
        )
        downstream = seed_input(db_session, project, suffix="ctx_out", rows=[])
        t = seed_transform(
            db_session,
            project,
            display_name="ctx_transform",
            kind="sql",
            source_code="SELECT 1",
            inputs=[{"kind": "datatable", "id": str(upstream.id)}],
        )
        pipeline_run_id = uuid.uuid4()
        run_node_id = uuid.uuid4()

        emit_transform_lineage(
            db_session,
            t,
            output_asset_kind="datatable",
            output_asset_id=downstream.id,
            row_count=1,
            materialization_context={
                "producer_kind": "managed_pipeline",
                "managed_pipeline_run_id": str(pipeline_run_id),
                "managed_pipeline_run_node_id": str(run_node_id),
                "managed_pipeline_node_key": "enrich_contacts",
            },
        )
        db_session.commit()

        materialization = materializations_for(db_session, downstream.id)[0]
        assert materialization.run_id is None
        metadata = materialization.metadata_json or {}
        assert metadata["materialization_context"]["managed_pipeline_run_id"] == str(
            pipeline_run_id
        )
        envelope = metadata["provenance_envelope"]
        assert envelope["processing_run"]["id"] == str(pipeline_run_id)

        edges = edges_into(db_session, downstream.id)
        assert any(
            (edge.edge_metadata or {}).get("emitter_run_id") == str(pipeline_run_id)
            for edge in edges
        )

    def test_no_inputs_no_edges_but_materialization_lands(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Trivial transform with no declared inputs (e.g.
        ``SELECT 1 AS n``) lands no edges but DOES emit a
        materialization event so the freshness layer sees it."""
        t = seed_transform(
            db_session,
            project,
            display_name="trivial",
            kind="sql",
            source_code="SELECT 1 AS n",
            inputs=[],
        )
        result = execute_sql_transform(db_session, t)
        db_session.commit()
        edges = edges_into(db_session, result.output_datatable_id)
        # No inputs means no INPUT->OUTPUT or INPUT->TRANSFORM edges.
        # The transform-as-node TRANSFORM->OUTPUT edge still fires though,
        # because the transform always produces its output regardless
        # of whether it had inputs.
        derived_edges = [e for e in edges if e.edge_type == "derived_from"]
        produces_edges = [e for e in edges if e.edge_type == "produces"]
        assert derived_edges == []
        assert len(produces_edges) == 1
        assert produces_edges[0].upstream_kind == "transform"
        assert produces_edges[0].upstream_id == t.id
        events = materializations_for(db_session, result.output_datatable_id)
        assert len(events) == 1
        meta = events[0].metadata_json or {}
        assert meta["declared_input_count"] == 0
        assert meta["emitted_input_count"] == 0


class TestPythonExecutorEmitsLineage:
    def test_python_transform_emits_edges_and_materialization(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        upstream = seed_input(
            db_session,
            project,
            suffix="lin_py_up",
            rows=[{"id": 1, "label": "a"}, {"id": 2, "label": "b"}],
        )
        source = textwrap.dedent(
            """
            def transform(inputs):
                return inputs["src"]
            """
        )
        t = seed_transform(
            db_session,
            project,
            display_name="py_passthrough",
            kind="python",
            source_code=source,
            inputs=[{"kind": "datatable", "id": str(upstream.id), "name": "src"}],
        )
        result = execute_python_transform(db_session, t, **FAST_PYTHON_EXECUTOR_KW)
        db_session.commit()

        edges = edges_into(db_session, result.output_datatable_id)
        derived = [e for e in edges if e.edge_type == "derived_from"]
        produces = [e for e in edges if e.edge_type == "produces"]
        assert len(derived) == 1
        assert derived[0].upstream_id == upstream.id
        assert derived[0].edge_metadata["transform_kind"] == "python"
        # Transform-as-node TRANSFORM -> OUTPUT edge.
        assert len(produces) == 1
        assert produces[0].upstream_id == t.id

        events = materializations_for(db_session, result.output_datatable_id)
        assert len(events) == 1
        assert (events[0].metadata_json or {})["transform_kind"] == "python"

    def test_python_transform_sidecar_emits_cell_level_lineage(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        upstream = seed_input(
            db_session,
            project,
            suffix="lin_py_cell_up",
            rows=[{"id": 1, "label": "grant update"}],
        )
        source = textwrap.dedent(
            f"""
            import pandas as pd

            def transform(inputs):
                return pd.DataFrame({{
                    "subject": ["grant update"],
                    "__lodge_lineage": [{{
                        "cells": {{
                            "subject": [{{
                                "kind": "datatable",
                                "id": "{upstream.id}",
                                "locator": {{
                                    "cell": {{"row_id": 0, "column": "label"}}
                                }},
                            }}],
                        }},
                    }}],
                }})
            """
        )
        t = seed_transform(
            db_session,
            project,
            display_name="py_cell_lineage",
            kind="python",
            source_code=source,
            inputs=[{"kind": "datatable", "id": str(upstream.id), "name": "src"}],
        )

        result = execute_python_transform(db_session, t, **FAST_PYTHON_EXECUTOR_KW)
        db_session.commit()

        edges = edges_into(db_session, result.output_datatable_id)
        granular = [
            edge
            for edge in edges
            if edge.edge_type == "derived_from" and edge.downstream_locator is not None
        ]
        assert len(granular) == 1
        edge = granular[0]
        assert edge.upstream_id == upstream.id
        assert edge.locator == {
            "cell": {"row_id": 0, "column": "label"},
            "transaction_id": str(upstream.live_transaction_id),
        }
        assert edge.downstream_locator["cell"]["column"] == "subject"
        assert edge.downstream_locator["cell"]["row_key"]
        envelope = edge.edge_metadata["provenance_envelope"]
        assert envelope["input_assets"][0]["locator"] == edge.locator
        assert envelope["output_assets"][0]["locator"] == edge.downstream_locator


@pytest.mark.parametrize("invalid_source", ["unread", "wrong_version"])
def test_python_rejects_cell_evidence_not_read_by_the_execution(
    db_session: Session, project: Project, invalid_source: str
) -> None:
    source = seed_input(
        db_session, project, suffix="py_pinned_source", rows=[{"id": 1, "label": "current"}]
    )
    locator = {"cell": {"row_key": "source-row", "column": "label"}}
    if invalid_source == "wrong_version":
        locator["transaction_id"] = str(uuid.uuid4())
    source_id = uuid.uuid4() if invalid_source == "unread" else source.id
    code = textwrap.dedent(f"""
        import pandas as pd
        def transform(inputs):
            return pd.DataFrame({{"subject": ["current"], "__lodge_lineage": [{{
                "cells": {{"subject": [{{"kind": "datatable", "id": "{source_id}",
                    "locator": {locator!r}}}]}}
            }}]}})
    """)
    transform = seed_transform(
        db_session,
        project,
        display_name="py_reject_unread_evidence",
        kind="python",
        source_code=code,
        inputs=[{"kind": "datatable", "id": str(source.id), "name": "src"}],
    )
    reason = "not read" if invalid_source == "unread" else "does not match"
    with pytest.raises(TransformExecutionError, match=reason):
        execute_python_transform(db_session, transform, **FAST_PYTHON_EXECUTOR_KW)
    assert transform.output_asset_id is None


@pytest.mark.parametrize("invalid", [None, "unread", "column", "output", "json"])
def test_python_column_dependencies_are_checked_and_saved_in_the_snapshot(
    db_session: Session, project: Project, invalid: str | None
) -> None:
    import json

    source = seed_input(
        db_session, project, suffix="py_column_source", rows=[{"id": 1, "label": "current"}]
    )
    references = [{"table_id": str(source.id), "column": "label"}]
    if invalid == "unread":
        references[0]["table_id"] = str(uuid.uuid4())
    if invalid == "column":
        references[0]["column"] = "missing"
    declaration = json.dumps({"missing" if invalid == "output" else "subject": references})
    if invalid == "json":
        declaration = "{invalid"
    code = textwrap.dedent(f"""
        import pandas as pd
        def transform(inputs):
            return pd.DataFrame({{"subject": inputs['src']['label'],
                "__lodge_column_sources": [{declaration!r}]}})
    """)
    transform = seed_transform(
        db_session,
        project,
        display_name="py_column_dependencies",
        kind="python",
        source_code=code,
        inputs=[{"kind": "datatable", "id": str(source.id), "name": "src"}],
    )
    if invalid:
        with pytest.raises(TransformExecutionError, match="Column evidence"):
            execute_python_transform(db_session, transform, **FAST_PYTHON_EXECUTOR_KW)
        assert transform.output_asset_id is None
        return
    result = execute_python_transform(db_session, transform, **FAST_PYTHON_EXECUTOR_KW)
    table = db_session.get(DataTable, result.output_datatable_id)
    assert table is not None
    version = db_session.get(DataTableTransaction, table.live_transaction_id)
    assert version is not None
    columns = {column["name"]: column for column in version.schema_snapshot}
    assert "__lodge_column_sources" not in columns
    assert "lodge_column_sources" not in columns
    assert columns["subject"]["source_columns"] == references
