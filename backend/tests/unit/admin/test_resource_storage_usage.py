"""Capacity accounting includes retained table data and excludes other tenants."""

import uuid

from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.usage import tenant_storage_usage


def test_tenant_usage_includes_uploads_and_all_warehouse_versions(tmp_path, monkeypatch):
    from backend.modules.object_storage import usage

    monkeypatch.setattr(usage.settings, "iceberg_warehouse_prefix", "warehouse/tables")
    tenant = uuid.uuid4()
    other = uuid.uuid4()
    store = LocalFilesystemBackend(tmp_path)
    store.put(f"tenants/{tenant}/document", b"original")
    for project in (uuid.uuid4(), uuid.uuid4()):
        namespace = f"warehouse/tables/t_{tenant.hex}__p_{project.hex}"
        store.put(f"{namespace}/data/old.parquet", b"old")
        store.put(f"{namespace}/data/new.parquet", b"new")
        store.put(f"{namespace}/metadata/snapshot.json", b"metadata")
    store.put(f"warehouse/tables/t_{other.hex}__p_example/data/file", b"excluded")
    store.put(f"tenants/{other}/document", b"excluded")
    result = tenant_storage_usage(store, tenant)
    assert result.total_bytes == 8 + 2 * (3 + 3 + 8)
    assert result.object_count == 7
    assert not result.truncated


def test_local_prefix_matches_files_and_partial_names_without_escaping(tmp_path):
    store = LocalFilesystemBackend(tmp_path / "objects")
    store.put("reports/first", b"one")
    store.put("reports/final", b"two")
    store.put("reports/other", b"three")
    assert set(store.list("reports/fi")) == {"reports/first", "reports/final"}
    assert list(store.list("reports/first")) == ["reports/first"]
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret").write_text("outside")
    (tmp_path / "objects" / "external").symlink_to(outside, target_is_directory=True)
    assert list(store.list("external/")) == []
