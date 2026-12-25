"""The ordinary fork writer carries authentic certificates atomically, without review."""

import hashlib
import io
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.tables.access.branch_copies import BranchCopyUnavailable
from backend.core.tables.access.row_provenance import InvalidRowProvenance
from backend.core.tables.access.selected_stream import open_governed_table_selection
from backend.core.tables.ingestion import branch_snapshot
from backend.core.tables.ingestion.branching import require_branch_owned_table
from backend.models.project_branches import ProjectBranch
from backend.models.tables.data_tables import DataTable
from backend.modules.object_storage import get_object_storage
from backend.tests.integration.tabular.test_table_destination_rows import access_fixture as access_fixture
from backend.tests.integration.tabular.test_table_destination_rows import copied_world as copied_world
from backend.tests.integration.tabular.test_table_destination_rows import field_schema as field_schema
from backend.tests.integration.tabular.test_table_destination_rows import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_table_destination_rows import native_storage as native_storage
from backend.tests.integration.tabular.test_table_destination_rows import world as world

pytestmark = pytest.mark.integration


def _branch(w, name="Ordinary fork"):
    with Session(w.owner_engine) as session:
        branch = ProjectBranch(project_id=w.f.project, tenant_id=w.f.tenant, name=name)
        session.add(branch)
        session.commit()
        session.refresh(branch)
        return branch


def test_actual_runtime_fork_never_publishes_a_partial_head_or_needs_recertification(copied_world):
    w = copied_world
    branch = _branch(w)
    with selected_branch_scope(branch.id), w.as_viewer() as viewer:
        working = require_branch_owned_table(viewer.session, branch, viewer.table, action="edit")
        working_id = working.id
        with Session(w.owner_engine) as observer:
            assert (
                observer.scalar(
                    text("SELECT count(*) FROM data_tables WHERE id=:id"), {"id": working_id}
                )
                == 0
            )
        with open_governed_table_selection(viewer.session, working, w.user) as stream:
            assert sum(batch.values.num_rows for batch in stream) == 10
        viewer.session.commit()
    with Session(w.owner_engine) as observer:
        assert (
            observer.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.table_row_rule_targets "
                    "WHERE table_id=:id AND transaction_id="
                    "(SELECT live_transaction_id FROM data_tables WHERE id=:id)"
                ),
                {"id": working_id},
            )
            == 1
        )


def test_corrupt_actual_fork_storage_rolls_back_the_unpublished_row_and_certificate(
    copied_world, monkeypatch
):
    import pyarrow as pa
    import pyarrow.parquet as pq

    w = copied_world
    branch = _branch(w)
    original_publish = branch_snapshot.publish_branch_copy
    pending = []

    def corrupt(session, source, destination, *args, **kwargs):
        result = original_publish(session, source, destination, *args, **kwargs)
        pending.append(destination.id)
        key = next(item["key"] for item in kwargs["artifacts"] if item["key"].endswith(".parquet"))
        if w.storage_format == "native":
            storage = get_object_storage()
            table = pq.read_table(io.BytesIO(storage.get(key)))
        else:
            from backend.core.tables.iceberg import get_catalog
            from backend.core.tables.iceberg.identity import table_identifier

            warehouse = get_catalog()
            identifier = table_identifier(
                destination.project_id, destination.id, tenant_id=destination.tenant_id
            )
            with warehouse.load_table(identifier).io.new_input(key).open() as stream:
                table = pq.read_table(stream)
        scores = table.column("score").to_pylist()
        scores[0] += 1
        table = table.set_column(
            table.column_names.index("score"),
            "score",
            pa.array(scores, type=table.schema.field("score").type),
        )
        output = io.BytesIO()
        pq.write_table(table, output)
        output.seek(0)
        if w.storage_format == "native":
            storage.put(key, output)
        else:
            with (
                warehouse.load_table(identifier).io.new_output(key).create(overwrite=True) as stream
            ):
                stream.write(output.getvalue())
        return result

    monkeypatch.setattr(branch_snapshot, "publish_branch_copy", corrupt)
    with selected_branch_scope(branch.id), w.as_viewer() as viewer:
        with pytest.raises((BranchCopyUnavailable, InvalidRowProvenance)):
            require_branch_owned_table(viewer.session, branch, viewer.table, action="edit")
        viewer.session.rollback()
    assert pending
    with Session(w.owner_engine) as observer:
        assert (
            observer.scalar(
                text("SELECT count(*) FROM data_tables WHERE id=:id"), {"id": pending[0]}
            )
            == 0
        )
        assert (
            observer.scalar(
                text(
                    "SELECT count(*) FROM lodge_private.table_row_rule_targets WHERE table_id=:id"
                ),
                {"id": pending[0]},
            )
            == 0
        )


def test_runtime_pool_cannot_assert_an_owner_system_fork(copied_world, monkeypatch):
    from backend.core.middleware.principal_context import principal_scope

    w = copied_world
    branch = _branch(w)
    # Make every endpoint, family and source certificate valid. Only the
    # original invoking database role may reject this signed owner claim.
    from backend.core.tables.ingestion.physical_names import allocate_data_table_name
    from backend.modules.project_branches.branches import record_branch_change
    from backend.tests.integration.tabular.test_table_row_rule_backfill import system

    with system(monkeypatch), selected_branch_scope(branch.id), Session(w.owner_engine) as session:
        source = session.get(DataTable, w.table_id)
        destination = DataTable(
            tenant_id=w.f.tenant,
            project_id=w.f.project,
            project_branch_id=branch.id,
            display_name="Unpublished fork",
            columns=source.columns,
            row_count=0,
            pg_table_name=allocate_data_table_name(session, w.f.project, "unpublished fork"),
            storage_format=source.storage_format,
        )
        session.add(destination)
        session.flush()
        record_branch_change(
            session,
            project_id=w.f.project,
            tenant_id=w.f.tenant,
            resource_kind="datatable",
            resource_id=destination.id,
            logical_resource_id=source.id,
            display_name=destination.display_name,
            change_type="updated",
        )
        session.commit()
        destination_id = destination.id
    with w.as_viewer() as viewer, principal_scope(None):
        viewer.session.rollback()
        claims = {
            "project": str(w.f.project),
            "tenant": str(w.f.tenant),
            "source": str(w.table_id),
            "destination": str(destination_id),
            "branch": str(branch.id),
            "actor": None,
            "principal_kind": None,
            "transaction": viewer.session.scalar(text("SELECT pg_current_xact_id()::text")),
            "body_sha256": hashlib.sha256(b'{"rows":[]}').hexdigest(),
            "operation": "begin",
        }
        payload, signature = sign_auth_assertion("lodge-db:table-branch-copy", claims)
        with pytest.raises(DBAPIError) as error:
            viewer.session.scalar(
                text("SELECT lodge_attest_table_branch_copy(:p,:s,:b)"),
                {"p": payload, "s": signature, "b": '{"rows":[]}'},
            )
        assert error.value.orig.pgcode == "42501"
        viewer.session.rollback()


def test_real_batch_boundary_preserves_public_selection_and_completes_certificate(
    world, monkeypatch, field_schema
):
    import pandas as pd

    from backend.core.tables.access import branch_copies
    from backend.core.tables.transactions import commit_snapshot
    from backend.tests.integration.tabular.test_table_destination_rows import _copy_world
    from backend.tests.integration.tabular.test_table_row_rule_backfill import system
    from backend.tests.support.database_roles import owner_role

    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        commit_snapshot(
            session,
            datatable_id=w.table_id,
            df=pd.DataFrame({"id": range(1025), "score": range(1025), "name": ["batch"] * 1025}),
            schema_snapshot=[
                {"name": "id", "type": "BIGINT"},
                {"name": "score", "type": "BIGINT"},
                {"name": "name", "type": "TEXT"},
            ],
            idempotency_key=str(uuid.uuid4()),
        )
        session.commit()
    w = _copy_world(w, monkeypatch)
    branch = _branch(w)
    original_call = branch_copies._call
    observed = []

    def inspect_batch(session, source, destination, claims, body):
        result = original_call(session, source, destination, claims, body)
        if claims.get("operation") == "rows" and not claims["final"]:
            with owner_role(session):
                observed.append(
                    session.scalar(
                        text(
                            "SELECT columns FROM lodge_private.table_copy_publications "
                            "WHERE target_id=:id AND transaction_id=pg_current_xact_id()"
                        ),
                        {"id": destination.id},
                    )
                )
        return result

    monkeypatch.setattr(branch_copies, "_call", inspect_batch)
    with selected_branch_scope(branch.id), w.as_viewer() as viewer:
        working = require_branch_owned_table(viewer.session, branch, viewer.table, action="edit")
        assert observed == [["id", "score", "name"]]
        with open_governed_table_selection(viewer.session, working, w.user) as stream:
            assert sum(batch.values.num_rows for batch in stream) == 1025
        with owner_role(viewer.session):
            assert (
                viewer.session.scalar(
                    text(
                        "SELECT count(*) FROM lodge_private.table_copy_publications "
                        "WHERE expected->>'complete'='true' AND "
                        "target_id=:id"
                    ),
                    {"id": working.id},
                )
                == 1
            )
        working.display_name = "Edited after atomic fork"
        viewer.session.add(working)
        viewer.session.commit()


def test_receiver_checks_complete_typed_claim_against_the_original_mac(copied_world, monkeypatch):
    from backend.core.tables.access import branch_copies

    w = copied_world
    branch = _branch(w)
    encode_row = branch_copies._row

    def altered(row):
        return encode_row({**row, "score": row["score"] + 1})

    monkeypatch.setattr(branch_copies, "_row", altered)
    with selected_branch_scope(branch.id), w.as_viewer() as viewer:
        with pytest.raises(BranchCopyUnavailable):
            require_branch_owned_table(viewer.session, branch, viewer.table, action="edit")
        viewer.session.rollback()
