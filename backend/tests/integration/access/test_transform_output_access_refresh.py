"""A transform whose output is held while it is classified waits instead of failing.

Two pipelines share one transform. When one run's write left the
shared output hidden from the other run, that run's write of the same output
failed with "target_datatable_id ... not found", and the Python path created a
second output table. A refresh barrier hid every table then; since migration
0888 only a hold on the output itself hides it. Both paths raise
``TransformAccessRefreshing``, write nothing, and write into the same table once
it is classified. An applying rule hides nothing, so it never makes them wait.
"""

import json
import uuid

import pandas as pd
import pyarrow as pa
import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.transforms.errors import TransformAccessRefreshing, TransformExecutionError
from backend.core.transforms.execution.python_materialization import materialize_python_output
from backend.core.transforms.sql.materialization import _materialize_duckdb_arrow_result
from backend.models.transforms import Transform
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.data_access import hold_table

pytestmark = pytest.mark.integration


def _materialize_sql(session: Session, transform: Transform, value: int) -> uuid.UUID:
    result = _materialize_duckdb_arrow_result(
        session,
        transform,
        pa.table({"value": [value]}),
        downstream_policy=None,
        resolved_input_assets=None,
        materialization_context=None,
        log_label="test",
        input_transaction_ids={},
    )
    return result.output_datatable_id


def _materialize_python(session: Session, transform: Transform, value: int) -> uuid.UUID:
    output_id, *_ = materialize_python_output(
        session,
        transform,
        pd.DataFrame({"value": [value]}),
        snapshots={},
        error_cls=TransformExecutionError,
        bad_output_name_message="bad output name",
        output_col_message="bad output column",
    )
    return output_id


def _set_rule_pending(owner_engine, rule_id: uuid.UUID, *, pending: bool) -> None:
    with Session(owner_engine) as session:
        session.execute(
            text("UPDATE access_rules SET applied_version = version - :lag WHERE id = :id"),
            {"id": rule_id, "lag": 1 if pending else 0},
        )
        session.commit()


def _add_rule(owner_engine, f) -> uuid.UUID:
    """A classification rule on documents, which never reclassifies the output table."""
    rule_id = uuid.uuid4()
    definition = {
        "kind": "classification",
        "selector": {"asset_kinds": ["document"]},
        "scopes": [
            {
                "dimension_id": str(f.dimension),
                "values": {"source": "constant", "values": ["first"]},
            }
        ],
    }
    with Session(owner_engine) as session:
        session.execute(
            text(
                "INSERT INTO access_rules(id,tenant_id,project_id,kind,name,definition,"
                "watch_kinds,version,applied_version) VALUES(:id,:t,:p,'classification',"
                "'Documents',CAST(:definition AS jsonb),ARRAY['document'],1,1)"
            ),
            {"id": rule_id, "t": f.tenant, "p": f.project, "definition": json.dumps(definition)},
        )
        session.commit()
    return rule_id


def _new_transform(owner_engine, f, kind: str) -> uuid.UUID:
    with Session(owner_engine) as session:
        transform = Transform(
            id=uuid.uuid4(),
            tenant_id=f.tenant,
            project_id=f.project,
            display_name=f"Shared output {kind}",
            kind=kind,
            source_code="SELECT 1 AS value" if kind == "sql" else "output = inputs",
        )
        session.add(transform)
        session.commit()
        return transform.id


def _table_count(owner_engine, f) -> int:
    with Session(owner_engine) as session:
        return int(
            session.scalar(
                text("SELECT count(*) FROM data_tables WHERE project_id = :p"), {"p": f.project}
            )
        )


@pytest.fixture
def storage(monkeypatch, tmp_path):
    from backend.modules.object_storage.local import LocalFilesystemBackend

    monkeypatch.setattr("backend.config.settings.new_table_storage_format", "native")
    store = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr("backend.modules.object_storage.factory.get_object_storage", lambda: store)


@pytest.mark.parametrize("kind", ["sql", "python"])
def test_hidden_output_waits_then_writes_the_same_table(
    engine, owner_engine, access_fixture, storage, kind
):
    f = access_fixture
    rule_id = _add_rule(owner_engine, f)
    transform_id = _new_transform(owner_engine, f, kind)

    materialize = {"sql": _materialize_sql, "python": _materialize_python}[kind]

    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        transform = session.get(Transform, transform_id)
        assert transform is not None
        first_output = materialize(session, transform, 1)
        transform.output_asset_id = first_output
        session.add(transform)
        session.commit()
    tables_after_first = _table_count(owner_engine, f)

    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        transform = session.get(Transform, transform_id)
        assert transform is not None
        # Another run's write lands after this step loaded its transform.
        hold_table(owner_engine, f.project, first_output, held=True)
        with pytest.raises(TransformAccessRefreshing):
            materialize(session, transform, 2)
        session.rollback()
    assert _table_count(owner_engine, f) == tables_after_first

    hold_table(owner_engine, f.project, first_output, held=False)
    _set_rule_pending(owner_engine, rule_id, pending=True)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        transform = session.get(Transform, transform_id)
        assert transform is not None
        assert materialize(session, transform, 3) == first_output, "an applying rule hides nothing"
        session.commit()
    assert _table_count(owner_engine, f) == tables_after_first


def test_missing_output_outside_a_refresh_still_fails(
    engine, owner_engine, access_fixture, storage
):
    f = access_fixture
    transform_id = _new_transform(owner_engine, f, "sql")
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        transform = session.get(Transform, transform_id)
        assert transform is not None
        transform.output_asset_id = uuid.uuid4()
        with pytest.raises(TransformExecutionError) as caught:
            _materialize_sql(session, transform, 1)
        assert not isinstance(caught.value, TransformAccessRefreshing)
