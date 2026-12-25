"""A killed actual copy process leaves durable exact outputs for the normal worker."""

import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.config import settings
from backend.core.tables.iceberg.catalog_pointers import catalog_pointer
from backend.core.tables.iceberg.identity import table_identifier
from backend.modules.permissions.data_access.governance_worker import drain
from backend.tests.integration.tabular.test_table_destination_rows import access_fixture as access_fixture
from backend.tests.integration.tabular.test_table_destination_rows import copied_world as copied_world
from backend.tests.integration.tabular.test_table_destination_rows import field_schema as field_schema
from backend.tests.integration.tabular.test_table_destination_rows import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_table_destination_rows import native_storage as native_storage
from backend.tests.integration.tabular.test_table_destination_rows import world as world
from backend.tests.integration.tabular.test_table_row_rule_backfill import system

pytestmark = pytest.mark.integration

_CRASHING_COPY = r"""
import json,os,uuid
from pathlib import Path
from sqlalchemy.engine import make_url
from sqlmodel import Session,create_engine
from backend.config import Settings,settings

parameters=json.loads(os.environ.pop('LODGE_ALLOCATION_TEST_PARAMETERS'))
settings.auth_signing_key=os.environ.pop('LODGE_ALLOCATION_TEST_SIGNING_KEY')
base=parameters['database']
runtime=make_url(base).update_query_dict(
    {'options':'-c timezone=UTC -c role=lodge_app'}).render_as_string(hide_password=False)
settings.database_url=runtime
settings.database_migration_url=base
settings.iceberg_enabled=True
settings.new_table_storage_format=parameters['format']
settings.object_storage_backend='local'
settings.object_storage_local_root=parameters['object_root']
import backend.main
import backend.core.db.access_settings
from backend.core.db.session import set_control_session_factory
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.middleware.principal_context import AccessPrincipal,principal_scope
from backend.core.auth.base import AuthUser
from backend.core.tables.transactions.copy_table import copy_selected_table
from backend.models.tables.data_tables import DataTable
import backend.core.tables.iceberg as iceberg
engine=create_engine(runtime)
set_control_session_factory(lambda:Session(engine))
cfg=Settings(iceberg_enabled=True,object_storage_backend='local',object_storage_local_root=parameters['catalog_root'],
    iceberg_warehouse_prefix='iceberg',iceberg_catalog_schema='governed_reader_test',
    iceberg_catalog_name='lodge_test',database_url=runtime,database_migration_url=base)
catalog=iceberg.get_catalog(cfg)
iceberg.get_catalog=lambda *args,**kwargs:catalog
principal=AccessPrincipal('user',parameters['actor'])
with (tenant_scope(uuid.UUID(parameters['tenant'])),principal_scope(principal),
      Session(engine) as session):
    source=session.get(DataTable,uuid.UUID(parameters['source']))
    user=AuthUser(user_id=parameters['actor'],email='copy@example.test',display_name='Copy',tenant_id=uuid.UUID(parameters['tenant']))
    def crash(rows):
        if rows:
            pending=session.info['lodge_durable_object_allocations']
            allocation=next(iter(pending.values()))[0]
            Path(parameters['control']).write_text(json.dumps({'allocation':str(allocation.id),'target':str(allocation.target_id)}))
            os._exit(27)
    copy_selected_table(session,source,user,display_name='Crashed copy',progress=crash)
raise RuntimeError('Copy did not reach its crash point')
"""


@pytest.mark.parametrize("destination_format", ["native", "iceberg"])
def test_actual_process_crash_is_recovered_by_existing_worker(
    copied_world,
    iceberg_catalog,
    monkeypatch,
    tmp_path,
    database_url,
    destination_format,
):
    from urllib.parse import urlparse

    from pyiceberg.io import load_file_io

    from backend.modules.object_storage import get_object_storage

    w = copied_world
    control = tmp_path / "crash.json"
    catalog_root = str(Path(urlparse(iceberg_catalog.properties["warehouse"]).path).parent)
    parameters = {
        "database": database_url,
        "source": str(w.table_id),
        "actor": w.f.principal.principal_id,
        "tenant": str(w.f.tenant),
        "format": destination_format,
        "control": str(control),
        "object_root": settings.object_storage_local_root or settings.storage_root,
        "catalog_root": catalog_root,
    }
    environment = {
        **os.environ,
        "LODGE_ALLOCATION_TEST_PARAMETERS": json.dumps(parameters),
        "LODGE_ALLOCATION_TEST_SIGNING_KEY": settings.effective_auth_signing_key,
    }
    child = subprocess.run(
        [sys.executable, "-c", _CRASHING_COPY],
        cwd=Path(__file__).parents[4],
        env=environment,
        capture_output=True,
        text=True,
        timeout=40,
    )
    assert child.returncode == 27, child.stderr
    identity = json.loads(control.read_text())
    with Session(w.owner_engine) as session:
        objects = (
            session.execute(
                text("SELECT * FROM lodge_private.table_storage_objects WHERE allocation_id=:id"),
                {"id": identity["allocation"]},
            )
            .mappings()
            .all()
        )
        assert objects
        assert (
            session.scalar(
                text("SELECT count(*) FROM data_tables WHERE id=:id"), {"id": identity["target"]}
            )
            == 0
        )
        session.execute(
            text("UPDATE access_work SET lease_until=now()-interval '1 second' WHERE id=:id"),
            {"id": identity["allocation"]},
        )
        session.commit()

    def exists(obj):
        if obj["storage_kind"] == "parquet":
            return get_object_storage().exists(obj["object_key"])
        return (
            load_file_io(properties=iceberg_catalog.properties, location=obj["object_key"])
            .new_input(obj["object_key"])
            .exists()
        )

    assert all(exists(obj) for obj in objects)
    with system(monkeypatch):
        assert drain(lambda: Session(w.owner_engine), max_batches=3) > 0
    with Session(w.owner_engine) as session:
        status, result = session.execute(
            text("SELECT status,result FROM access_work WHERE id=:id"),
            {"id": identity["allocation"]},
        ).one()
        assert status == "succeeded", session.scalars(
            text("SELECT error_text FROM lodge_private.access_work_diagnostics WHERE work_id=:id"),
            {"id": identity["allocation"]},
        ).all()
        assert result["deleted"] == len(objects)
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.table_storage_objects "
                    "WHERE allocation_id=:id AND state<>'deleted'"
                ),
                {"id": identity["allocation"]},
            )
            == 0
        )
    assert not any(exists(obj) for obj in objects)
    if destination_format == "iceberg":
        assert (
            catalog_pointer(
                *table_identifier(w.f.project, uuid.UUID(identity["target"]), tenant_id=w.f.tenant)
            ).location
            is None
        )
