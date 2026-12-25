"""Tests for the Python transform executor."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.unit.misc.python_executor_helpers import *  # noqa: F403


class TestInputSnapshotFailures:
    def test_missing_live_parquet_names_the_input_and_repair(
        self,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        upstream = _seed_input(
            db_session,
            project,
            suffix="py_missing_blob",
            rows=[{"id": 1, "label": "alpha"}],
            display_name="Trial Evidence Snapshot",
        )

        # The input has a live transaction, but its underlying snapshot is
        # unreadable. The engine-aware streamed-write seam raises; staging must
        # scrub the storage key and surface the repair-guidance message.
        from backend.core.tables.duckdb import BlobUnavailableError

        def fail_read(*_args, **_kwargs):
            raise BlobUnavailableError(
                "Parquet blob unavailable: Parquet read failed; see server logs."
            )

        monkeypatch.setattr(
            "backend.core.transforms.runners.stage_inputs.write_datatable_parquet",
            fail_read,
        )

        t = _seed_transform(
            db_session,
            project,
            display_name="missing_blob_transform",
            source_code="def transform(inputs): return inputs['src']",
            inputs=[{"kind": "datatable", "id": str(upstream.id), "name": "src"}],
        )
        with pytest.raises(PythonExecutionError) as excinfo:
            execute_python_transform(db_session, t, **_FAST_KW)

        msg = str(excinfo.value)
        assert "Input 'src'" in msg
        assert "Trial Evidence Snapshot" in msg
        assert str(upstream.id) in msg
        assert "Rerun the upstream transform, connector, or table materialization" in msg
        assert "Parquet read failed; see server logs." in msg
        assert "hidden/object-storage/path.parquet" not in msg


class TestPythonRowSources:
    def test_code_names_each_output_rows_input_rows_by_row_id(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        import json

        from backend.core.tables.ingestion.column_schema import (
            INTERNAL_ROW_ID_COLUMN,
            INTERNAL_ROW_SOURCES_COLUMN,
        )
        from backend.core.tables.ingestion.core import create_table_from_dataframe
        from backend.core.tables.storage.tiered_read import read_rows

        upstream = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="Row sources upstream",
            df=DataFrame({"id": [1, 2], "label": ["alpha", "beta"]}),
            source_filename="upstream.csv",
        )
        db_session.commit()
        upstream_ids = {
            row["id"]: row[INTERNAL_ROW_ID_COLUMN]
            for row in read_rows(db_session, upstream, include_internal_columns=True).rows
        }
        t = _seed_transform(
            db_session,
            project,
            display_name="row_sources_transform",
            source_code=(
                "def transform(inputs):\n"
                "    src = inputs['src']\n"
                "    out = src[['id', 'label']].copy()\n"
                "    out['__lodge_row_sources'] = [\n"
                "        [{'input': 'src', 'row_id': row_id}] for row_id in src['__row_id']\n"
                "    ]\n"
                "    return out\n"
            ),
            inputs=[{"kind": "datatable", "id": str(upstream.id), "name": "src"}],
        )

        result = execute_python_transform(db_session, t, **_FAST_KW)
        db_session.commit()

        output = db_session.get(DataTable, result.output_datatable_id)
        rows = read_rows(db_session, output, include_internal_columns=True).rows
        recorded = {row["id"]: json.loads(row[INTERNAL_ROW_SOURCES_COLUMN]) for row in rows}
        snapshot = str(upstream.live_transaction_id)
        # Row ids as an ingested table has them, so the next transform can name these rows.
        assert [column["name"] for column in output.columns] == [
            "id",
            "label",
            INTERNAL_ROW_ID_COLUMN,
            INTERNAL_ROW_SOURCES_COLUMN,
        ]
        assert [column["name"] for column in upstream.columns][-1] == INTERNAL_ROW_ID_COLUMN
        assert recorded == {
            key: {"n": 1, "rows": [[str(upstream.id), snapshot, upstream_ids[key]]]}
            for key in (1, 2)
        }

    def test_a_transform_reading_a_python_output_names_its_rows(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """A Python transform's output carries row ids, as an ingested table's
        do, so the next transform in a chain can name the rows it folded."""
        import json

        from backend.core.tables.ingestion.column_schema import (
            INTERNAL_ROW_ID_COLUMN,
            INTERNAL_ROW_SOURCES_COLUMN,
        )
        from backend.core.tables.ingestion.core import create_table_from_dataframe
        from backend.core.tables.storage.tiered_read import read_rows

        sheet = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="Chain sheet",
            df=DataFrame({"name": ["Jo", "Jo", "Pat"], "tab": ["a", "b", "a"]}),
            source_filename="sheet.csv",
        )
        db_session.commit()
        records = _seed_transform(
            db_session,
            project,
            display_name="chain_records",
            source_code=(
                "def transform(inputs):\n"
                "    src = inputs['sheet']\n"
                "    out = src[['name', 'tab']].copy()\n"
                "    out['__lodge_row_sources'] = [\n"
                "        [{'input': 'sheet', 'row_id': r}] for r in src['__row_id']\n"
                "    ]\n"
                "    return out\n"
            ),
            inputs=[{"kind": "datatable", "id": str(sheet.id), "name": "sheet"}],
        )
        records_out = db_session.get(
            DataTable, execute_python_transform(db_session, records, **_FAST_KW).output_datatable_id
        )
        db_session.commit()
        record_ids = {
            (row["name"], row["tab"]): row[INTERNAL_ROW_ID_COLUMN]
            for row in read_rows(db_session, records_out, include_internal_columns=True).rows
        }
        assert all(record_ids.values())
        assert len(set(record_ids.values())) == 3

        entities = _seed_transform(
            db_session,
            project,
            display_name="chain_entities",
            source_code=(
                "import json\n"
                "def transform(inputs):\n"
                "    recs = inputs['records']\n"
                "    rows = []\n"
                "    for name, group in recs.groupby('name', sort=True):\n"
                "        rows.append({'name': name, '__lodge_row_sources': json.dumps(\n"
                "            [{'input': 'records', 'row_id': r} for r in group['__row_id']])})\n"
                "    import pandas as pd\n"
                "    return pd.DataFrame(rows)\n"
            ),
            inputs=[{"kind": "datatable", "id": str(records_out.id), "name": "records"}],
        )
        entities_out = db_session.get(
            DataTable,
            execute_python_transform(db_session, entities, **_FAST_KW).output_datatable_id,
        )
        db_session.commit()
        snapshot = str(records_out.live_transaction_id)
        recorded = {
            row["name"]: json.loads(row[INTERNAL_ROW_SOURCES_COLUMN])
            for row in read_rows(db_session, entities_out, include_internal_columns=True).rows
        }
        assert {name: value["n"] for name, value in recorded.items()} == {"Jo": 2, "Pat": 1}
        assert {name: sorted(map(tuple, value["rows"])) for name, value in recorded.items()} == {
            "Jo": sorted(
                (str(records_out.id), snapshot, record_ids[("Jo", tab)]) for tab in ("a", "b")
            ),
            "Pat": [(str(records_out.id), snapshot, record_ids[("Pat", "a")])],
        }
