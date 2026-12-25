"""A DataTable parquet put survives a failed settings probe in its admission.

The storage-operation admission in front of every put calls
``refresh_overrides_if_stale`` on its session. When that probe failed, the
swallowed error left the admission transaction aborted and the put failed
with "Parquet put failed" before the provider was called.
"""

from contextlib import contextmanager

import pandas as pd
import pytest
from sqlalchemy import text

import backend.core.settings.store as store
import backend.core.tables.storage.parquet as parquet_mod
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.tenants.tenants import Tenant
from backend.modules.metering import operation
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.metering import MeteredStorageBackend
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend

pytestmark = pytest.mark.integration


def test_put_admission_survives_a_failed_settings_probe(db_session, monkeypatch, tmp_path):
    tenant = Tenant(name="Probe tenant", slug="probe-tenant")
    db_session.add(tenant)
    db_session.flush()

    @contextmanager
    def session_scope():
        yield db_session

    monkeypatch.setattr(operation, "get_control_session", session_scope)
    monkeypatch.setitem(store._recheck_state, "checked_at", 0.0)
    monkeypatch.setattr(
        store,
        "_current_stamp",
        lambda session: session.execute(text("SELECT * FROM lodge_no_such_relation")),
    )
    sleeps: list[float] = []
    monkeypatch.setattr(parquet_mod, "_sleep", sleeps.append)
    raw = LocalFilesystemBackend(tmp_path)
    backend = TenantScopedBackend(MeteredStorageBackend(raw))
    import backend.modules.object_storage.factory as factory_mod

    monkeypatch.setattr(factory_mod, "get_object_storage", lambda: backend)

    with tenant_scope(tenant.id):
        parquet_mod.write_parquet_blob(pd.DataFrame({"mw": [1.5, 2.5]}), "datatables/p/t/x.parquet")

    assert sleeps == []
    assert raw.exists(f"tenants/{tenant.id}/datatables/p/t/x.parquet")
