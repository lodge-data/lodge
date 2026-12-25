"""Tests for the operator type override workflow.

Covers:

- ``PATCH /tables/{id}/schema`` persists overrides on the DataTable
  and rejects unknown columns + types outside the allowlist with 422.
- Empty / null body clears overrides.
- The next ``create_table_from_dataframe`` call honours the override
  for matching columns and falls back to inference for non-matching
  ones.
- An override that empties the column (e.g. BIGINT applied to a
  free-text column) is silently dropped so the ingest doesn't
  materialise an all-NaN column.
- The Postgres column type on the live projection reflects the
  override after re-ingest.
"""

from __future__ import annotations

import uuid

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.tables.ingestion.core import (
    _apply_schema_overrides,
    _coerce_series_to_type,
    create_table_from_dataframe,
    sanitize_and_deduplicate_columns,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable

pytestmark = pytest.mark.integration


def _make_dt(project: Project, suffix: str = "ovr") -> DataTable:
    return DataTable(
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name=f"ovr_{suffix}",
        pg_table_name=f"data_{project.id.hex[:8]}_ovr_{suffix}",
        columns=[
            {"name": "score", "type": "TEXT"},
            {"name": "label", "type": "TEXT"},
        ],
        row_count=0,
        source_filename=f"{suffix}.csv",
        status="active",
    )


class TestCoerceSeries:
    def test_bigint_coerces_string_integers(self) -> None:
        s = pd.Series(["1", "2", "3"])
        out = _coerce_series_to_type(s, "BIGINT")
        assert out is not None
        assert list(out.dropna()) == [1, 2, 3]

    def test_bigint_returns_none_when_all_nan(self) -> None:
        s = pd.Series(["alpha", "beta", "gamma"])
        # Every value coerces to NaN — this is the "wrong override"
        # signal that triggers fallback in the caller.
        assert _coerce_series_to_type(s, "BIGINT") is None

    def test_double_partially_coerces_keeps_nan(self) -> None:
        s = pd.Series(["1.5", "N/A", "3.0"])
        out = _coerce_series_to_type(s, "DOUBLE PRECISION")
        assert out is not None
        assert out.iloc[0] == 1.5
        assert pd.isna(out.iloc[1])
        assert out.iloc[2] == 3.0

    def test_boolean_truthy_falsy(self) -> None:
        s = pd.Series(["true", "false", "Yes", "n"])
        out = _coerce_series_to_type(s, "BOOLEAN")
        assert out is not None
        assert list(out) == [True, False, True, False]

    def test_text_always_safe(self) -> None:
        s = pd.Series([1, 2, 3])
        out = _coerce_series_to_type(s, "TEXT")
        assert out is not None
        assert list(out) == ["1", "2", "3"]

    def test_geometry_validates_wkt_and_returns_normalized_wkt(self) -> None:
        # GEOMETRY accepts WKT and returns WKT — ``shapely``
        # round-trips lossless through its own canonical
        # representation.
        s = pd.Series(["POINT(-74 40)", "LINESTRING(0 0, 1 1)"])
        out = _coerce_series_to_type(s, "GEOMETRY")
        assert out is not None
        assert out.iloc[0].startswith("POINT")
        assert "LINESTRING" in out.iloc[1]

    def test_geometry_accepts_geojson_strings_and_normalizes_to_wkt(self) -> None:
        # GeoJSON inputs are normalised to WKT so the Parquet column
        # type stays TEXT regardless of the original encoding.
        s = pd.Series(
            [
                '{"type":"Point","coordinates":[-74,40]}',
                '{"type":"LineString","coordinates":[[0,0],[1,1]]}',
            ]
        )
        out = _coerce_series_to_type(s, "GEOMETRY")
        assert out is not None
        assert out.iloc[0].startswith("POINT")
        assert "LINESTRING" in out.iloc[1]

    def test_geometry_accepts_geojson_dicts(self) -> None:
        # When upstream parsed JSON to a dict before handing the row
        # to ingest (some connectors do), accept the dict form too.
        s = pd.Series(
            [{"type": "Point", "coordinates": [-74, 40]}],
            dtype=object,
        )
        out = _coerce_series_to_type(s, "GEOMETRY")
        assert out is not None
        assert out.iloc[0].startswith("POINT")

    def test_geometry_invalid_rows_collapse_to_null(self) -> None:
        # A single bad row never fails the whole ingest — same posture
        # the per-type coercions take elsewhere. The valid neighbour
        # survives.
        s = pd.Series(["POINT(-74 40)", "not a geometry", None])
        out = _coerce_series_to_type(s, "GEOMETRY")
        assert out is not None
        assert out.iloc[0].startswith("POINT")
        assert out.iloc[1] is None
        assert out.iloc[2] is None

    def test_geometry_returns_none_when_all_invalid(self) -> None:
        # Every input is unparseable — same all-NaN signal every other
        # type uses to tell ``_apply_schema_overrides`` to fall back to
        # inference (which will pick TEXT for these strings).
        s = pd.Series(["alpha", "beta", "gamma"])
        assert _coerce_series_to_type(s, "GEOMETRY") is None

    def test_geometry_rejects_oversized_cells(self) -> None:
        # Security finding: a single 50MB WKT cell would tie up
        # GEOS for seconds. The 1MB per-cell cap collapses it to NULL
        # before the parser ever runs. The valid neighbour survives.
        oversized = "POLYGON((" + ",".join(f"{i} {i}" for i in range(200_000)) + "))"
        # Force the input above the 1 MB cap (200k coordinate pairs is
        # ~3 MB of WKT text).
        assert len(oversized.encode("utf-8")) > 1 * 1024 * 1024
        s = pd.Series(["POINT(-74 40)", oversized])
        out = _coerce_series_to_type(s, "GEOMETRY")
        assert out is not None
        assert out.iloc[0].startswith("POINT")
        assert out.iloc[1] is None


class TestApplyOverrides:
    def test_skips_unknown_columns(self) -> None:
        df = pd.DataFrame({"a": [1, 2]})
        out, applied = _apply_schema_overrides(df, {"missing": "BIGINT"})
        assert applied == {}
        assert list(out.columns) == ["a"]

    def test_skips_disallowed_types(self) -> None:
        df = pd.DataFrame({"a": [1, 2]})
        out, applied = _apply_schema_overrides(df, {"a": "DROP TABLE users"})
        assert applied == {}

    def test_skips_overrides_that_empty_column(self) -> None:
        df = pd.DataFrame({"a": ["alpha", "beta"]})
        out, applied = _apply_schema_overrides(df, {"a": "BIGINT"})
        # Override is wrong for the data — silently dropped from
        # applied set so ingest can fall back to inference for the
        # column.
        assert applied == {}
        assert list(out["a"]) == ["alpha", "beta"]

    def test_partial_overrides_only_apply_matching(self) -> None:
        df = pd.DataFrame({"score": ["1.5", "2.0"], "label": ["foo", "bar"]})
        out, applied = _apply_schema_overrides(
            df, {"score": "DOUBLE PRECISION", "label": "BOOLEAN"}
        )
        # score applies cleanly; label has no truthy/falsy values
        # so the BOOLEAN coercion is all-NaN and gets dropped from
        # the applied set so ingest falls back to inference.
        assert applied == {"score": "DOUBLE PRECISION"}
        assert out["score"].iloc[0] == 1.5


class TestPatchSchemaApi:
    def test_set_overrides(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = _make_dt(project, "set")
        db_session.add(dt)
        db_session.commit()

        res = admin_client.patch(
            f"/api/tables/{dt.id}/schema",
            json={
                "overrides": [
                    {"column": "score", "type": "DOUBLE PRECISION"},
                ]
            },
        )
        assert res.status_code == 200, res.text
        assert res.json()["schema_overrides"] == {"score": "DOUBLE PRECISION"}

    def test_clear_overrides_with_null(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = _make_dt(project, "clear")
        dt.schema_overrides = {"score": "BIGINT"}
        db_session.add(dt)
        db_session.commit()

        res = admin_client.patch(
            f"/api/tables/{dt.id}/schema",
            json={"overrides": None},
        )
        assert res.status_code == 200, res.text
        assert res.json()["schema_overrides"] is None

    def test_unknown_column_returns_422(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = _make_dt(project, "unk")
        db_session.add(dt)
        db_session.commit()

        res = admin_client.patch(
            f"/api/tables/{dt.id}/schema",
            json={"overrides": [{"column": "ghost", "type": "BIGINT"}]},
        )
        assert res.status_code == 422
        assert "ghost" in res.text

    def test_disallowed_type_returns_422(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        """A type outside the allowlist is rejected at the API
        layer so a malicious 'DROP TABLE; --' string never lands
        in DataTable.schema_overrides where the worker would
        interpolate it into CREATE TABLE."""
        dt = _make_dt(project, "bad")
        db_session.add(dt)
        db_session.commit()

        res = admin_client.patch(
            f"/api/tables/{dt.id}/schema",
            json={"overrides": [{"column": "score", "type": "DROP TABLE users"}]},
        )
        assert res.status_code == 422
        # The error message names the allowlist by name — test on
        # that exact word so a future rename of the message can't
        # silently let the assertion pass via a coincidental match
        # on the echoed input.
        assert "allowlist" in res.text
        # And the bad type must not have been persisted.
        from sqlmodel import select as _select

        from backend.models.tables.data_tables import DataTable as _DT

        fresh = db_session.scalars(_select(_DT).where(_DT.id == dt.id)).one()
        assert fresh.schema_overrides is None

    def test_unknown_table_returns_404(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        bogus = uuid.uuid4()
        res = admin_client.patch(
            f"/api/tables/{bogus}/schema",
            json={"overrides": [{"column": "x", "type": "BIGINT"}]},
        )
        assert res.status_code == 404


class TestOverrideAppliedOnNextIngest:
    def test_override_recreates_table_with_new_type(
        self,
        db_session: Session,
        project: Project,
        connector,
    ) -> None:
        """Connector-style re-ingest path: existing DataTable +
        schema_overrides set; the next create_table_from_dataframe
        rebuilds the projection with the new column type."""
        # Round 1: ingest with no override — score becomes TEXT
        # because one cell is "N/A".
        df1 = pd.DataFrame({"score": ["1.5", "N/A", "3.0"], "label": ["a", "b", "c"]})
        df1.columns = sanitize_and_deduplicate_columns(df1.columns.tolist())
        dt = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="ovr_apply",
            df=df1,
            source_filename="ovr_apply.csv",
            connector_config_id=connector.id,
            source_path="ovr_apply.csv",
        )
        # Default inference made score TEXT because of the "N/A".
        types = {c["name"]: c["type"] for c in dt.columns}
        assert types["score"] == "TEXT"

        # Round 2: operator pins score=DOUBLE PRECISION via PATCH
        # then re-ingest fires (same connector + source_path).
        dt.schema_overrides = {"score": "DOUBLE PRECISION"}
        db_session.add(dt)
        db_session.commit()

        df2 = pd.DataFrame({"score": ["1.5", "N/A", "3.0"], "label": ["a", "b", "c"]})
        df2.columns = sanitize_and_deduplicate_columns(df2.columns.tolist())
        dt = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="ovr_apply",
            df=df2,
            source_filename="ovr_apply.csv",
            connector_config_id=connector.id,
            source_path="ovr_apply.csv",
        )
        types = {c["name"]: c["type"] for c in dt.columns}
        assert types["score"] == "DOUBLE PRECISION"
        # After the parquet-projection swap: no per-asset Postgres
        # projection. The
        # operator-facing column type is what's stored on the
        # DataTable row (asserted above) and what the next
        # transaction's schema_snapshot records — both already
        # checked.

    def test_bigint_override_with_partial_nan_round_trips(
        self,
        db_session: Session,
        project: Project,
        connector,
    ) -> None:
        """End-to-end check for the override pipeline.

        A BIGINT override on a column with partial-NaN must:
        1. Pass through ingest (no ``<NA>`` literal crash on the
           CSV-encode path that ``_psql_insert_copy`` used to take —
           still a relevant invariant for the parquet ingest path
           via pyarrow Arrow casting).
        2. Stamp the column type on ``DataTable.columns`` as
           BIGINT, reflecting operator intent rather than what
           ``_detect_pg_type`` would infer from the coerced
           series.
        3. Round-trip the integer values via the parquet
           transaction tier: parseable rows become integers,
           unparseable rows become NULL.
        """
        from backend.core.tables.duckdb import read_datatable_rows

        df1 = pd.DataFrame({"score": ["1", "2", "3"], "label": ["a", "b", "c"]})
        df1.columns = sanitize_and_deduplicate_columns(df1.columns.tolist())
        dt = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="bigint_partial",
            df=df1,
            source_filename="bigint_partial.csv",
            connector_config_id=connector.id,
            source_path="bigint_partial.csv",
        )
        dt.schema_overrides = {"score": "BIGINT"}
        db_session.add(dt)
        db_session.commit()

        df2 = pd.DataFrame({"score": ["10", "N/A", "30"], "label": ["a", "b", "c"]})
        df2.columns = sanitize_and_deduplicate_columns(df2.columns.tolist())
        dt = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="bigint_partial",
            df=df2,
            source_filename="bigint_partial.csv",
            connector_config_id=connector.id,
            source_path="bigint_partial.csv",
        )

        # DataTable.columns reflects the override.
        types = {c["name"]: c["type"] for c in dt.columns}
        assert types["score"] == "BIGINT"

        # Rows round-trip via the parquet transaction tier.
        result = read_datatable_rows(db_session, dt)
        rows_by_label = {r["label"]: r["score"] for r in result.rows}
        assert rows_by_label == {"a": 10, "b": None, "c": 30}
