"""Tests for the Python transform executor."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from backend.tests.unit.misc.python_executor_helpers import *  # noqa: F403


class TestHappyPath:
    def test_datatable_input_survives_remote_sandbox_staging(
        self,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path,
    ) -> None:
        import backend.core.sandbox.os_launch as os_launch

        upstream = _seed_input(
            db_session,
            project,
            suffix="py_remote_input",
            rows=[{"id": 1, "label": "alpha"}, {"id": 2, "label": "beta"}],
        )
        transform = _seed_transform(
            db_session,
            project,
            display_name="remote_input",
            source_code="def transform(inputs):\n    return inputs['src']\n",
            inputs=[{"kind": "datatable", "id": str(upstream.id), "name": "src"}],
        )
        monkeypatch.setenv(os_launch.RUNNER_SOCKET_ENV, str(tmp_path / "sandbox.sock"))
        monkeypatch.setenv(os_launch.RUNNER_JOBS_DIR_ENV, str(tmp_path / "jobs"))

        def _execute_remote_job(_socket_path, payload, *, timeout):
            del timeout
            args = payload["args"]
            workdir = Path(payload["workdir"])
            inputs_path = Path(args[args.index("--inputs") + 1])
            manifest = json.loads(inputs_path.read_text())
            assert manifest == [{"name": "src", "path": "in_src.parquet"}]
            staged_input = pd.read_parquet(workdir / manifest[0]["path"])
            output_path = Path(args[args.index("--output") + 1])
            staged_input.to_parquet(output_path, index=False)
            return {
                "returncode": 0,
                "stdout": "",
                "stderr": "",
            }

        monkeypatch.setattr(os_launch, "_send_runner_request", _execute_remote_job)

        result = execute_python_transform(db_session, transform, **_FAST_KW)

        assert result.row_count == 2

    def test_filter_then_materialize(
        self,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import backend.core.transforms.execution.python as python_executor

        def _reject_isolated_success(**_kwargs) -> None:
            raise AssertionError("successful transform metering must use the caller transaction")

        monkeypatch.setattr(
            python_executor,
            "record_usage_event_isolated",
            _reject_isolated_success,
        )
        upstream = _seed_input(
            db_session,
            project,
            suffix="py14_filter",
            rows=[
                {"id": 1, "label": "alpha"},
                {"id": 2, "label": "beta"},
                {"id": 3, "label": "alpha"},
            ],
        )
        source = textwrap.dedent(
            """
            def transform(inputs):
                df = inputs["src"]
                return df[df["label"] == "alpha"].reset_index(drop=True)
            """
        )
        t = _seed_transform(
            db_session,
            project,
            display_name="filter_alpha",
            source_code=source,
            inputs=[{"kind": "datatable", "id": str(upstream.id), "name": "src"}],
        )

        result = execute_python_transform(db_session, t, **_FAST_KW)
        db_session.commit()

        assert result.row_count == 2
        rows = db_session.execute(
            text(f'SELECT id FROM "{result.pg_table_name}" ORDER BY id')
        ).all()
        assert [r[0] for r in rows] == [1, 3]

        # Transform was stamped.
        db_session.refresh(t)
        assert t.output_asset_kind == "datatable"
        assert t.output_asset_id == result.output_datatable_id
        output = db_session.get(DataTable, result.output_datatable_id)
        assert output is not None
        assert output.live_transaction_id is not None
        branch = db_session.exec(
            select(DataTableBranch)
            .where(DataTableBranch.datatable_id == output.id)
            .where(DataTableBranch.is_default.is_(True))  # type: ignore[attr-defined]
        ).one()
        assert branch.head_transaction_id == output.live_transaction_id

    def test_literal_input_key_mismatch_lists_available_names(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        upstream = _seed_input(
            db_session,
            project,
            suffix="py14_input_key",
            rows=[{"id": 1, "label": "alpha"}],
        )
        source = textwrap.dedent(
            """
            def transform(inputs):
                return inputs["contact_enrichment"]
            """
        )
        t = _seed_transform(
            db_session,
            project,
            display_name="bad_input_key",
            source_code=source,
            inputs=[{"kind": "datatable", "id": str(upstream.id), "name": "sync_icloud_contacts"}],
        )

        with pytest.raises(PythonExecutionError) as excinfo:
            execute_python_transform(db_session, t, **_FAST_KW)

        msg = str(excinfo.value)
        assert "contact_enrichment" in msg
        assert "sync_icloud_contacts" in msg
        assert "input_bindings" in msg
        assert "see server logs" not in msg

    def test_re_run_updates_in_place(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Re-run preserves output_asset_id so transform-lineage
        edges pointing at the output stay valid across reruns."""
        upstream = _seed_input(
            db_session,
            project,
            suffix="py14_rerun",
            rows=[{"id": 1, "label": "x"}],
        )
        source = textwrap.dedent(
            """
            def transform(inputs):
                return inputs["src"]
            """
        )
        t = _seed_transform(
            db_session,
            project,
            display_name="rerun_target",
            source_code=source,
            inputs=[{"kind": "datatable", "id": str(upstream.id), "name": "src"}],
        )

        first = execute_python_transform(db_session, t, **_FAST_KW)
        db_session.commit()
        first_id = first.output_datatable_id

        # Add a row to upstream via the transaction ledger (the engine-aware
        # read seam reads merged snapshots, not the raw pg projection).
        from pandas import DataFrame

        from backend.core.tables.transactions import commit_append

        commit_append(
            db_session,
            datatable_id=upstream.id,
            df=DataFrame([{"id": 2, "label": "y"}]),
            schema_snapshot=upstream.columns,
            idempotency_key="rerun-append",
        )
        db_session.commit()
        db_session.refresh(upstream)

        second = execute_python_transform(db_session, t, **_FAST_KW)
        db_session.commit()

        assert second.output_datatable_id == first_id
        refreshed = db_session.get(DataTable, first_id)
        assert refreshed is not None
        assert refreshed.row_count == 2
        assert refreshed.live_transaction_id is not None
        branch = db_session.exec(
            select(DataTableBranch)
            .where(DataTableBranch.datatable_id == first_id)
            .where(DataTableBranch.is_default.is_(True))  # type: ignore[attr-defined]
        ).one()
        assert branch.head_transaction_id == refreshed.live_transaction_id

    def test_rename_drops_old_pg_table(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        upstream = _seed_input(
            db_session,
            project,
            suffix="py14_ren",
            rows=[{"id": 1, "label": "x"}],
        )
        source = textwrap.dedent(
            """
            def transform(inputs):
                return inputs["src"]
            """
        )
        t = _seed_transform(
            db_session,
            project,
            display_name="orig_name",
            source_code=source,
            inputs=[{"kind": "datatable", "id": str(upstream.id), "name": "src"}],
        )
        first = execute_python_transform(db_session, t, **_FAST_KW)
        db_session.commit()
        old_pg = first.pg_table_name

        t.display_name = "renamed_pyt"
        db_session.add(t)
        db_session.commit()

        execute_python_transform(db_session, t, **_FAST_KW)
        db_session.commit()

        existed = db_session.execute(
            text(
                "SELECT 1 FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = :n"
            ),
            {"n": old_pg},
        ).first()
        assert existed is None

    def test_materialize_uses_session_connection_for_to_sql(
        self,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """pandas.to_sql must share the transaction that created
        the output table; a fresh Engine connection can block on
        the uncommitted CREATE TABLE in Postgres."""
        original_to_sql = DataFrame.to_sql
        seen_connections: list[object] = []

        def spy_to_sql(self, name, con, *args, **kwargs):
            seen_connections.append(con)
            return original_to_sql(self, name, con, *args, **kwargs)

        monkeypatch.setattr(DataFrame, "to_sql", spy_to_sql)

        upstream = _seed_input(
            db_session,
            project,
            suffix="py14_conn",
            rows=[{"id": 1, "label": "x"}],
        )
        source = textwrap.dedent(
            """
            def transform(inputs):
                return inputs["src"]
            """
        )
        t = _seed_transform(
            db_session,
            project,
            display_name="connection_target",
            source_code=source,
            inputs=[{"kind": "datatable", "id": str(upstream.id), "name": "src"}],
        )

        execute_python_transform(db_session, t, **_FAST_KW)

        assert seen_connections
        assert all(not isinstance(con, Engine) for con in seen_connections)
