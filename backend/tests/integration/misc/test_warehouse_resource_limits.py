"""Exercise the actual native Parquet stream and the ordinary upload boundary."""

import uuid

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from sqlmodel import Session

from backend.config import Settings
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.tables.iceberg.fileio import build_catalog_properties, warehouse_location
from backend.core.tables.iceberg.identity import table_identifier
from backend.models.tenants.tenants import Tenant
from backend.modules.object_storage.factory import get_object_storage
from backend.modules.object_storage.quota import StorageQuotaExceededError


def test_warehouse_and_uploads_share_capacity_and_preserve_accepted_parquet(
    db_session, tmp_path, monkeypatch
):
    from pyiceberg.io import load_file_io

    from backend.modules.metering import operation
    from backend.modules.object_storage import capacity, usage

    tenant = Tenant(
        name="Warehouse capacity",
        slug="warehouse-capacity",
        settings_json={"resources": {"allowances": [{"metric": "storage_bytes", "limit": 1}]}},
    )
    db_session.add(tenant)
    db_session.commit()
    engine = db_session.get_bind()
    monkeypatch.setattr(operation, "get_control_session", lambda: Session(engine))
    monkeypatch.setattr(capacity, "get_control_session", lambda: Session(engine))
    monkeypatch.setattr(usage.settings, "iceberg_warehouse_prefix", "iceberg")
    cfg = Settings(
        object_storage_backend="local",
        object_storage_local_root=str(tmp_path),
        object_storage_tenant_scoped=True,
        iceberg_warehouse_prefix="iceberg",
    )
    fileio = load_file_io(build_catalog_properties(cfg))
    namespace, table = table_identifier(uuid.uuid4(), uuid.uuid4(), tenant_id=tenant.id)
    path = f"{warehouse_location(cfg)}/{namespace}/{table}/data/first.parquet"
    source = pa.table({"complete": ["full value " * 5000]})
    with tenant_scope(tenant.id):
        # The stream's final encoded size is unknown at admission. It must
        # complete even when its first accepted file exceeds remaining bytes.
        with fileio.new_output(path).create() as stream:
            pq.write_table(source, stream)
        with fileio.new_input(path).open() as stream:
            assert pq.read_table(stream).equals(source)
        assert get_object_storage(cfg).usage_for_prefix("").total_bytes > 1
        with pytest.raises(StorageQuotaExceededError):
            fileio.new_output(path.replace("first", "second")).create()
        with pytest.raises(StorageQuotaExceededError):
            get_object_storage(cfg).put("document.txt", b"full document")
        fileio.delete(path)
        # Deletion frees capacity immediately, before the periodic sampler.
        get_object_storage(cfg).put("small", b"1")
        assert get_object_storage(cfg).get("small") == b"1"


def test_warehouse_rejects_another_tenant_before_io(tmp_path):
    from pyiceberg.io import load_file_io

    cfg = Settings(object_storage_backend="local", object_storage_local_root=str(tmp_path))
    fileio = load_file_io(build_catalog_properties(cfg))
    namespace, table = table_identifier(uuid.uuid4(), uuid.uuid4(), tenant_id=uuid.uuid4())
    with tenant_scope(uuid.uuid4()), pytest.raises(ValueError, match="current tenant"):
        fileio.new_input(f"{warehouse_location(cfg)}/{namespace}/{table}/data/file")


def test_flat_storage_cannot_bypass_a_configured_tenant_capacity(db_session, tmp_path, monkeypatch):
    from pyiceberg.io import load_file_io

    from backend.modules.metering import operation
    from backend.modules.object_storage import capacity

    tenant = Tenant(
        name="Flat storage",
        slug="flat-storage",
        settings_json={"resources": {"allowances": [{"metric": "storage_bytes", "limit": 1000}]}},
    )
    db_session.add(tenant)
    db_session.commit()
    engine = db_session.get_bind()
    monkeypatch.setattr(operation, "get_control_session", lambda: Session(engine))
    monkeypatch.setattr(capacity, "get_control_session", lambda: Session(engine))
    cfg = Settings(
        object_storage_backend="local",
        object_storage_local_root=str(tmp_path),
        object_storage_tenant_scoped=False,
    )
    fileio = load_file_io(build_catalog_properties(cfg))
    namespace, table = table_identifier(uuid.uuid4(), uuid.uuid4(), tenant_id=tenant.id)
    with tenant_scope(tenant.id):
        with pytest.raises(StorageQuotaExceededError, match="tenant-scoped"):
            get_object_storage(cfg).put("legacy-document", b"complete document")
        with pytest.raises(StorageQuotaExceededError, match="tenant-scoped"):
            fileio.new_output(f"{warehouse_location(cfg)}/{namespace}/{table}/data/file").create()
    assert not list(tmp_path.rglob("legacy-document"))


def test_manifest_size_is_admitted_before_provider_write(db_session, tmp_path, monkeypatch):
    from pyiceberg.io import load_file_io

    from backend.modules.metering import operation
    from backend.modules.object_storage import capacity

    tenant = Tenant(
        name="Manifest capacity", slug="manifest-capacity",
        settings_json={"resources": {"allowances": [{"metric": "storage_bytes", "limit": 4096}]}},
    )
    db_session.add(tenant)
    db_session.commit()
    engine = db_session.get_bind()
    monkeypatch.setattr(operation, "get_control_session", lambda: Session(engine))
    monkeypatch.setattr(capacity, "get_control_session", lambda: Session(engine))
    cfg = Settings(
        object_storage_backend="local", object_storage_local_root=str(tmp_path),
        object_storage_tenant_scoped=True,
    )
    fileio = load_file_io(build_catalog_properties(cfg))
    namespace, table = table_identifier(uuid.uuid4(), uuid.uuid4(), tenant_id=tenant.id)
    first = f"{warehouse_location(cfg)}/{namespace}/{table}/metadata/first.avro"
    second = first.replace("first.avro", "second.avro")
    with tenant_scope(tenant.id):
        with fileio.new_output(first).create() as stream:
            stream.write(b"a" * 2048)
        with pytest.raises(StorageQuotaExceededError):
            with fileio.new_output(second).create() as stream:
                stream.write(b"b" * 3072)
        assert not fileio.new_input(second).exists()
        with fileio.new_input(first).open() as stream:
            assert stream.read() == b"a" * 2048
        fileio.delete(first)
        with fileio.new_output(second).create() as stream:
            stream.write(b"b" * 3072)
