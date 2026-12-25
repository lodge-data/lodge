"""Foundation-layer tests for the Iceberg DataTable storage engine.

Covers the dormant building blocks: type mapping, identity, FileIO wiring, the
disabled-engine guard, and a full catalog round-trip (create namespace + table,
append, scan, list) against the test Postgres + a local-FS warehouse. The
round-trip is the proof that the catalog, FileIO, schema mapping, and identity
compose into a working table; the rest need no database.
"""

from __future__ import annotations

import uuid

import pandas as pd
import pyarrow as pa
import pytest

from backend.config import Settings
from backend.core.tables.iceberg import (
    IcebergNotEnabledError,
    IcebergStorageConfigError,
    arrow_schema_from_columns,
    arrow_type_for,
    build_catalog_properties,
    dataframe_to_arrow,
    get_catalog,
    table_identifier,
    table_name,
    table_namespace,
    warehouse_location,
)

# A representative DataTable schema spanning every Lodge column type.
COLUMNS = [
    {"name": "id", "type": "BIGINT"},
    {"name": "label", "type": "TEXT"},
    {"name": "score", "type": "DOUBLE PRECISION"},
    {"name": "flag", "type": "BOOLEAN"},
    {"name": "seen_at", "type": "TIMESTAMP"},
    {"name": "geom", "type": "GEOMETRY"},
]


# --------------------------------------------------------------------------- #
# Type mapping
# --------------------------------------------------------------------------- #


def test_arrow_type_for_canonical_labels():
    assert arrow_type_for("BIGINT") == pa.int64()
    assert arrow_type_for("DOUBLE PRECISION") == pa.float64()
    assert arrow_type_for("BOOLEAN") == pa.bool_()
    assert arrow_type_for("TIMESTAMP") == pa.timestamp("us", tz="UTC")
    assert arrow_type_for("TEXT") == pa.string()
    # GEOMETRY is stored as WKT text.
    assert arrow_type_for("GEOMETRY") == pa.string()


def test_arrow_type_for_aliases_and_unknown_fallback():
    assert arrow_type_for("integer") == pa.int64()
    assert arrow_type_for("float8") == pa.float64()
    assert arrow_type_for("timestamptz") == pa.timestamp("us", tz="UTC")
    assert arrow_type_for("varchar") == pa.string()
    # Unknown -> TEXT (same fallback as _detect_pg_type).
    assert arrow_type_for("some_custom_type") == pa.string()


def test_arrow_schema_from_columns_shape():
    schema = arrow_schema_from_columns(COLUMNS)
    assert schema.names == ["id", "label", "score", "flag", "seen_at", "geom"]
    assert all(schema.field(i).nullable for i in range(len(schema)))


def test_dataframe_to_arrow_respects_declared_types_and_nulls():
    df = pd.DataFrame(
        {
            "id": [1, 2, 3],
            "label": ["a", "b", None],
            # All-integral values but declared TEXT -> must stay string.
            "score": [1.5, 2.5, 3.5],
            "flag": [True, False, True],
            "seen_at": pd.to_datetime(["2026-01-01", "2026-01-02", None]),
            "geom": ["POINT(0 0)", None, "POINT(1 1)"],
        }
    )
    table = dataframe_to_arrow(df, COLUMNS)
    assert table.schema == arrow_schema_from_columns(COLUMNS)
    assert table.num_rows == 3
    cols = table.to_pydict()
    assert cols["label"] == ["a", "b", None]
    assert cols["geom"] == ["POINT(0 0)", None, "POINT(1 1)"]
    # Timestamp localized to UTC; the null survives.
    assert cols["seen_at"][2] is None


def test_dataframe_to_arrow_fills_missing_columns_with_nulls():
    # A DataFrame missing a declared column still satisfies the schema.
    df = pd.DataFrame({"id": [1], "label": ["x"]})
    table = dataframe_to_arrow(df, COLUMNS)
    assert table.num_rows == 1
    assert table.to_pydict()["score"] == [None]


def test_dataframe_to_arrow_declared_text_beats_numeric_inference():
    # Column is numeric in the frame but declared TEXT: must serialize as text.
    df = pd.DataFrame(
        {
            "id": [1],
            "label": [42],
            "score": [0.0],
            "flag": [False],
            "seen_at": pd.to_datetime(["2026-01-01"]),
            "geom": [None],
        }
    )
    table = dataframe_to_arrow(df, COLUMNS)
    assert table.schema.field("label").type == pa.string()
    assert table.to_pydict()["label"] == ["42"]


# --------------------------------------------------------------------------- #
# Identity
# --------------------------------------------------------------------------- #


def test_table_identity_is_uuid_derived_and_stable():
    project_id = uuid.uuid4()
    dt_id = uuid.uuid4()
    ns, table = table_identifier(project_id, dt_id)
    assert ns == f"p_{project_id.hex}"
    assert table == f"dt_{dt_id.hex}"
    # Stable: identity does not depend on display name / pg_table_name.
    assert table_identifier(project_id, dt_id) == (ns, table)


def test_table_namespace_tenant_prefix():
    project_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    assert table_namespace(project_id, tenant_id=tenant_id) == (
        f"t_{tenant_id.hex}__p_{project_id.hex}"
    )
    assert table_name(dt := uuid.uuid4()) == f"dt_{dt.hex}"


# --------------------------------------------------------------------------- #
# FileIO wiring
# --------------------------------------------------------------------------- #


def test_warehouse_location_local(tmp_path):
    cfg = Settings(
        object_storage_backend="local",
        object_storage_local_root=str(tmp_path),
        iceberg_warehouse_prefix="iceberg",
    )
    loc = warehouse_location(cfg)
    assert loc.startswith("file://")
    assert loc.endswith("/iceberg")


def test_warehouse_location_s3_and_props():
    cfg = Settings(
        object_storage_backend="s3",
        object_storage_s3_bucket="my-bucket",
        object_storage_s3_region="us-west-2",
        object_storage_s3_endpoint_url="https://minio.local:9000",
        object_storage_s3_access_key_id="AK",
        object_storage_s3_secret_access_key="SK",
        iceberg_warehouse_prefix="iceberg",
    )
    assert warehouse_location(cfg) == "s3://my-bucket/iceberg"
    props = build_catalog_properties(cfg)
    assert props["py-io-impl"] == "backend.core.tables.iceberg.metered_fileio.WarehouseFileIO"
    assert props["s3.endpoint"] == "https://minio.local:9000"
    assert props["s3.region"] == "us-west-2"
    assert props["s3.access-key-id"] == "AK"
    assert props["s3.secret-access-key"] == "SK"


def test_warehouse_location_s3_requires_bucket():
    cfg = Settings(object_storage_backend="s3", object_storage_s3_bucket="")
    with pytest.raises(IcebergStorageConfigError):
        warehouse_location(cfg)


def test_warehouse_location_azure_and_ambient_identity_props():
    cfg = Settings(
        object_storage_backend="azure",
        object_storage_azure_account_url="https://examplestorage.blob.core.windows.net",
        object_storage_azure_container="objects",
        iceberg_warehouse_prefix="iceberg",
    )
    assert warehouse_location(cfg) == "abfss://objects/iceberg"
    assert build_catalog_properties(cfg) == {
        "py-io-impl": "backend.core.tables.iceberg.metered_fileio.WarehouseFileIO",
        "adls.account-name": "examplestorage",
        "warehouse": "abfss://objects/iceberg",
        "lodge.object-root": "abfss://objects",
        "lodge.tenant-storage-scoped": "false",
    }


def test_warehouse_location_azure_uses_connection_string_credentials():
    cfg = Settings(
        object_storage_backend="azure",
        object_storage_azure_container="objects",
        object_storage_azure_connection_string="AccountName=examplestorage;AccountKey=secret",
    )
    assert warehouse_location(cfg) == "abfss://objects/iceberg"
    props = build_catalog_properties(cfg)
    assert props["adls.account-name"] == "examplestorage"
    assert props["adls.account-key"] == "secret"


def test_warehouse_location_azure_requires_container():
    cfg = Settings(
        object_storage_backend="azure",
        object_storage_azure_account_url="https://examplestorage.blob.core.windows.net",
    )
    with pytest.raises(IcebergStorageConfigError):
        warehouse_location(cfg)


def test_warehouse_location_rejects_path_traversal_prefix(tmp_path):
    cfg = Settings(
        object_storage_backend="local",
        object_storage_local_root=str(tmp_path),
        iceberg_warehouse_prefix="../../etc",
    )
    with pytest.raises(IcebergStorageConfigError):
        warehouse_location(cfg)


def test_build_catalog_properties_omits_empty_s3_creds():
    # No creds set -> only the FileIO impl is pinned; pyarrow falls back to the
    # ambient AWS provider chain (matches S3Backend / boto3 behaviour).
    cfg = Settings(object_storage_backend="s3", object_storage_s3_bucket="b")
    props = build_catalog_properties(cfg)
    assert props == {
        "py-io-impl": "backend.core.tables.iceberg.metered_fileio.WarehouseFileIO",
        "warehouse": "s3://b/iceberg",
        "lodge.object-root": "s3://b",
        "lodge.tenant-storage-scoped": "false",
    }


# --------------------------------------------------------------------------- #
# Disabled-engine guard
# --------------------------------------------------------------------------- #


def test_get_catalog_disabled_raises():
    cfg = Settings(iceberg_enabled=False)
    with pytest.raises(IcebergNotEnabledError):
        get_catalog(cfg)


# --------------------------------------------------------------------------- #
# Full catalog round-trip (needs Postgres)
# --------------------------------------------------------------------------- #


def test_catalog_roundtrip_create_append_scan(database_url: str, tmp_path):
    cfg = Settings(
        iceberg_enabled=True,
        object_storage_backend="local",
        object_storage_local_root=str(tmp_path / "objstore"),
        iceberg_warehouse_prefix="iceberg",
        iceberg_catalog_schema="iceberg_catalog_test",
        iceberg_catalog_name="lodge_test",
        database_url=database_url,
    )
    catalog = get_catalog(cfg)
    try:
        project_id = uuid.uuid4()
        dt_id = uuid.uuid4()
        namespace, table = table_identifier(project_id, dt_id)
        catalog.create_namespace_if_not_exists(namespace)

        iceberg_table = catalog.create_table(
            (namespace, table), schema=arrow_schema_from_columns(COLUMNS)
        )

        df = pd.DataFrame(
            {
                "id": [1, 2, 3],
                "label": ["alpha", "beta", None],
                "score": [1.5, 2.5, 3.5],
                "flag": [True, False, True],
                "seen_at": pd.to_datetime(["2026-01-01", "2026-01-02", "2026-01-03"]),
                "geom": ["POINT(0 0)", None, "POINT(1 1)"],
            }
        )
        iceberg_table.append(dataframe_to_arrow(df, COLUMNS))

        scanned = iceberg_table.scan().to_arrow()
        assert scanned.num_rows == 3
        result = scanned.to_pydict()
        assert sorted(result["id"]) == [1, 2, 3]
        assert "alpha" in result["label"]
        assert "POINT(1 1)" in result["geom"]

        # Identity is addressable + listable.
        assert catalog.table_exists((namespace, table))
        listed = [tuple(ident) for ident in catalog.list_tables(namespace)]
        assert (namespace, table) in listed

        # Time-travel anchor: the append produced exactly one snapshot.
        reloaded = catalog.load_table((namespace, table))
        assert reloaded.current_snapshot() is not None
    finally:
        # Keep the shared test DB clean: drop the isolated catalog schema.
        from sqlalchemy import create_engine, text

        sync = database_url.replace("+asyncpg", "")
        cleanup_engine = create_engine(sync)
        try:
            with cleanup_engine.begin() as conn:
                conn.execute(text('DROP SCHEMA IF EXISTS "iceberg_catalog_test" CASCADE'))
        finally:
            cleanup_engine.dispose()
