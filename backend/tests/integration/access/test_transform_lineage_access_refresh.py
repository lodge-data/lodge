"""A transform whose lineage ends are hidden by an access refresh waits instead of failing.

A shared step wrote its output, then a refresh that
started mid-run hid the ends of its lineage edges, and ``asset_edges`` refused
the row ("new row violates row-level security policy lodge_endpoint_access").
The step failed. A hidden input was worse: lineage skipped it as "not in
project" and the run committed without that edge. Both now raise
``TransformAccessRefreshing`` while the refresh is the reason, and a refusal
with no refresh behind it still fails.
"""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.transforms.errors import TransformAccessRefreshing
from backend.core.transforms.lineage.finalize import finalize_transform_run
from backend.models.assets.provenance_operations import ORIGIN_DETERMINISTIC_SYSTEM
from backend.models.transforms import Transform
from backend.modules.assets import AssetKind
from backend.modules.lineage.service import EdgeEndpointNotVisible
from backend.modules.provenance.mutation_gateway import record_asset_state_write
from backend.tests.integration.access.test_transform_output_access_refresh import (
    _materialize_sql,
)
from backend.tests.integration.access.test_transform_output_access_refresh import (
    storage as storage,
)
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.data_access import hold_table

pytestmark = pytest.mark.integration


def _new_transform(owner_engine, f) -> uuid.UUID:
    with Session(owner_engine) as session:
        transform = Transform(
            id=uuid.uuid4(),
            tenant_id=f.tenant,
            project_id=f.project,
            display_name=f"Lineage {uuid.uuid4().hex[:8]}",
            kind="sql",
            source_code="SELECT 1 AS value",
        )
        session.add(transform)
        session.commit()
        return transform.id


def _materialized(engine, owner_engine, f) -> tuple[uuid.UUID, uuid.UUID]:
    """A transform and the output table its first run wrote."""

    transform_id = _new_transform(owner_engine, f)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        transform = session.get(Transform, transform_id)
        assert transform is not None
        output_id = _materialize_sql(session, transform, 1)
        session.commit()
    return transform_id, output_id


def _record_run(session: Session, transform: Transform) -> None:
    """The provenance a run binds before it changes its transform, as a pipeline step does."""

    record_asset_state_write(
        session,
        target_kind=AssetKind.TRANSFORM,
        target_id=transform.id,
        project_id=transform.project_id,
        tenant_id=transform.tenant_id,
        actor_id=None,
        operation_type="pipeline_runtime_inputs",
        tool_name="test.transform_lineage",
        unit_key="asset:whole",
        locator={},
        origin_class=ORIGIN_DETERMINISTIC_SYSTEM,
    )


def _edges_into(owner_engine, output_id: uuid.UUID) -> set[tuple[str, uuid.UUID]]:
    with Session(owner_engine) as session:
        rows = session.execute(
            text("SELECT upstream_kind, upstream_id FROM asset_edges WHERE downstream_id = :id"),
            {"id": output_id},
        ).all()
    return {(str(kind), upstream) for kind, upstream in rows}


def _finalize(engine, f, transform_id: uuid.UUID, output_id: uuid.UUID, inputs=None) -> None:
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        transform = session.get(Transform, transform_id)
        assert transform is not None
        _record_run(session, transform)
        if inputs is not None:
            transform.inputs = inputs
        finalize_transform_run(
            session,
            transform,
            output_asset_kind="datatable",
            output_asset_id=output_id,
            row_count=1,
        )
        session.commit()


@pytest.fixture
def cleanup_edges(owner_engine, access_fixture):
    yield
    with owner_engine.begin() as connection:
        connection.execute(
            text("DELETE FROM asset_edges WHERE tenant_id = :tenant"),
            {"tenant": access_fixture.tenant},
        )


def test_refused_lineage_edge_waits_then_lands(
    engine, owner_engine, access_fixture, storage, cleanup_edges
):
    f = access_fixture
    transform_id, output_id = _materialized(engine, owner_engine, f)
    with owner_engine.begin() as connection:
        connection.execute(
            text("DELETE FROM asset_edges WHERE downstream_id = :id"), {"id": output_id}
        )

    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        transform = session.get(Transform, transform_id)
        assert transform is not None
        _record_run(session, transform)
        # A refresh starts after the step loaded its transform and wrote output.
        hold_table(owner_engine, f.project, output_id, held=True)
        with pytest.raises(TransformAccessRefreshing):
            finalize_transform_run(
                session,
                transform,
                output_asset_kind="datatable",
                output_asset_id=output_id,
                row_count=1,
            )
        session.rollback()
    assert _edges_into(owner_engine, output_id) == set()

    hold_table(owner_engine, f.project, output_id, held=False)
    _finalize(engine, f, transform_id, output_id)
    assert ("transform", transform_id) in _edges_into(owner_engine, output_id)


def _hold(owner_engine, f, table_id: uuid.UUID, *, held: bool) -> None:
    """Hide one table the way the access worker does while it reclassifies it."""

    with owner_engine.begin() as connection:
        if held:
            connection.execute(
                text(
                    "INSERT INTO lodge_private.access_record_holds"
                    "(project_id, target_kind, target_id, operations) "
                    "VALUES (:p, 'datatable', :id, ARRAY['read'])"
                ),
                {"p": f.project, "id": table_id},
            )
        else:
            connection.execute(
                text("DELETE FROM lodge_private.access_record_holds WHERE target_id = :id"),
                {"id": table_id},
            )


def test_hidden_input_waits_instead_of_losing_its_edge(
    engine, owner_engine, access_fixture, storage, cleanup_edges
):
    f = access_fixture
    _source_transform, source_table = _materialized(engine, owner_engine, f)
    transform_id, output_id = _materialized(engine, owner_engine, f)
    inputs = [{"kind": "datatable", "id": str(source_table), "name": "source"}]

    # Only the input is held: the transform and its output stay readable.
    _hold(owner_engine, f, source_table, held=True)
    try:
        with pytest.raises(TransformAccessRefreshing):
            _finalize(engine, f, transform_id, output_id, inputs=inputs)
    finally:
        _hold(owner_engine, f, source_table, held=False)
    assert ("datatable", source_table) not in _edges_into(owner_engine, output_id)

    _finalize(engine, f, transform_id, output_id, inputs=inputs)
    assert ("datatable", source_table) in _edges_into(owner_engine, output_id)


def test_refusal_outside_a_refresh_still_fails(
    engine, owner_engine, access_fixture, storage, cleanup_edges
):
    f = access_fixture
    transform_id, _output_id = _materialized(engine, owner_engine, f)
    with pytest.raises(EdgeEndpointNotVisible) as caught:
        # An output nobody can see: the edge is refused and no refresh explains it.
        _finalize(engine, f, transform_id, uuid.uuid4())
    assert not isinstance(caught.value, TransformAccessRefreshing)
