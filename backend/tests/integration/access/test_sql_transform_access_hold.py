"""A classified output stays writable until its transform is finalized."""

import json
import uuid

import pyarrow as pa
import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.transforms.sql.materialization import _materialize_duckdb_arrow_result
from backend.models.transforms import Transform
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def test_new_classified_output_finishes_before_the_writer_commits(
    engine, owner_engine, access_fixture, monkeypatch, tmp_path
):
    from backend.modules.object_storage.local import LocalFilesystemBackend

    f = access_fixture
    monkeypatch.setattr("backend.config.settings.new_table_storage_format", "native")
    store = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr("backend.modules.object_storage.factory.get_object_storage", lambda: store)
    with Session(owner_engine) as session:
        transform = Transform(
            id=uuid.uuid4(),
            tenant_id=f.tenant,
            project_id=f.project,
            display_name="Classified output",
            kind="sql",
            source_code="SELECT 1 AS value",
        )
        session.add(transform)
        session.flush()
        transform_id = transform.id
        definition = {
            "kind": "classification",
            "selector": {"asset_kinds": ["datatable"]},
            "scopes": [
                {
                    "dimension_id": str(f.dimension),
                    "values": {"source": "constant", "values": ["first"]},
                }
            ],
        }
        session.execute(
            text(
                "INSERT INTO access_rules(id,tenant_id,project_id,kind,name,definition,"
                "watch_kinds,applied_version) VALUES(:id,:t,:p,'classification','Tables',"
                "CAST(:definition AS jsonb),ARRAY['datatable'],1)"
            ),
            {
                "id": uuid.uuid4(),
                "t": f.tenant,
                "p": f.project,
                "definition": json.dumps(definition),
            },
        )
        session.commit()

    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        transform = session.get(Transform, transform_id)
        assert transform is not None
        result = _materialize_duckdb_arrow_result(
            session,
            transform,
            pa.table({"value": [1]}),
            downstream_policy=None,
            resolved_input_assets=None,
            materialization_context=None,
            log_label="test",
            input_transaction_ids={},
        )
        assert transform.output_asset_id == result.output_datatable_id
        assert (
            session.scalar(
                text("SELECT count(*) FROM data_tables WHERE id=:id"),
                {"id": result.output_datatable_id},
            )
            == 1
        )
        session.commit()
