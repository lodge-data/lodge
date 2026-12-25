"""Real native and Iceberg row-rule publication and independent withdrawal."""

from __future__ import annotations

import json
import os
import uuid
from contextlib import contextmanager

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.tables.access.row_provenance import (
    ROW_PROVENANCE_COLUMN,
    decode_provenance,
    signing_payload,
)
from backend.core.tables.duckdb import read_datatable_arrow
from backend.models.tables.data_tables import DataTable
from backend.modules.permissions.data_access.governance_rules import Progress
from backend.modules.permissions.data_access.rule_store import get_rule
from backend.modules.permissions.data_access.rules import ClassificationRule
from backend.modules.permissions.data_access.table_row_access import (
    TableRowsChanged,
    apply_table_row_rule,
    withdraw_table_row_rule,
)
from backend.tests.integration.tabular.test_governed_table_reader import World
from backend.tests.integration.tabular.test_governed_table_reader import access_fixture as access_fixture
from backend.tests.integration.tabular.test_governed_table_reader import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_governed_table_reader import native_storage as native_storage
from backend.tests.integration.tabular.test_governed_table_reader import world as world
from backend.workers import access_context

pytestmark = pytest.mark.integration


@contextmanager
def system(monkeypatch):
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    with principal_scope(None), access_context.scheduler_access_scope():
        yield


def _progress(w, session, *, report=lambda _n: True, fence=lambda: True):
    return Progress(report, session.commit, fence, uuid.UUID(w.f.principal.principal_id))


def save_rule(session, w: World, *, key: str, name: str):
    session.execute(
        text("UPDATE users SET is_admin=true WHERE id=:id"),
        {"id": uuid.UUID(w.f.principal.principal_id)},
    )
    rule = ClassificationRule.model_validate(
        {
            "target": "table_rows",
            "table_id": str(w.table_id),
            "selector": {"asset_kinds": ["datatable"]},
            "scopes": [
                {
                    "dimension_id": str(w.f.dimension),
                    "values": {"source": "constant", "values": [key]},
                }
            ],
        }
    )
    identifier = uuid.uuid4()
    session.execute(
        text(
            "INSERT INTO access_rules(id,project_id,tenant_id,kind,name,definition,watch_kinds) "
            "VALUES (:id,:p,:tenant,'classification',:name,CAST(:definition AS jsonb),"
            "ARRAY['datatable'])"
        ),
        {
            "id": identifier,
            "p": w.f.project,
            "tenant": w.f.tenant,
            "name": name,
            "definition": json.dumps(rule.model_dump(mode="json")),
        },
    )
    session.commit()
    return get_rule(session, w.f.project, identifier)


def complete_rule(session, rule):
    session.execute(
        text("UPDATE access_rules SET applied_version=version WHERE id=:id"), {"id": rule.id}
    )
    session.execute(
        text("DELETE FROM lodge_private.access_record_holds WHERE project_id=:p"),
        {"p": rule.project_id},
    )
    session.commit()


def test_two_row_rules_withdraw_independently_and_keep_legacy_floor(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        first = save_rule(session, w, key="first", name="First")
        progress = _progress(w, session)
        assert apply_table_row_rule(session, w.f.project, first, progress)["scanned"] == 10
        complete_rule(session, first)
        second = save_rule(session, w, key="second", name="Second")
        assert apply_table_row_rule(session, w.f.project, second, progress)["scanned"] == 10
        complete_rule(session, second)
        table = session.get(DataTable, w.table_id)
        full = read_datatable_arrow(session, table)
        assert full.num_rows == 10
        assert ROW_PROVENANCE_COLUMN in full.column_names
    w.grant(w.f.first)
    with w.as_viewer() as viewer:
        assert read_datatable_arrow(viewer.session, viewer.table).num_rows == 0
    with system(monkeypatch), Session(w.owner_engine) as session:
        session.execute(
            text("UPDATE access_rules SET enabled=false WHERE id=:id"), {"id": second.id}
        )
        session.commit()
        progress = _progress(w, session)
        assert withdraw_table_row_rule(session, w.f.project, second.id, progress)["scanned"] == 10
        complete_rule(session, second)
    with w.as_viewer() as viewer:
        rows = read_datatable_arrow(viewer.session, viewer.table)
        assert rows.column("id").to_pylist() == [0, 2, 4, 6, 8, 9]
        assert ROW_PROVENANCE_COLUMN not in rows.column_names
    with system(monkeypatch), Session(w.owner_engine) as session:
        session.execute(
            text("UPDATE access_rules SET enabled=false WHERE id=:id"), {"id": first.id}
        )
        session.commit()
        withdraw_table_row_rule(session, w.f.project, first.id, _progress(w, session))
        complete_rule(session, first)
    with w.as_viewer() as viewer:
        assert read_datatable_arrow(viewer.session, viewer.table).column("id").to_pylist() == [
            0,
            2,
            4,
            6,
            8,
            9,
        ]


@pytest.mark.parametrize("cancel_at", ["scan", "publication"])
def test_cancelled_backfill_never_advances_table_head(world, monkeypatch, cancel_at):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        rule = save_rule(session, w, key="first", name="Cancelled")
        old_head = session.get(DataTable, w.table_id).live_transaction_id
        progress = _progress(
            w,
            session,
            report=lambda _n: cancel_at != "scan",
            fence=lambda: cancel_at != "publication",
        )
        result = apply_table_row_rule(session, w.f.project, rule, progress)
        assert result["cancelled"]
        session.commit()
        assert session.get(DataTable, w.table_id).live_transaction_id == old_head
        assert not session.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM lodge_private.table_row_rule_targets "
                "WHERE project_id=:p)"
            ),
            {"p": w.f.project},
        )


def test_head_change_during_scan_refuses_stale_publication(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        rule = save_rule(session, w, key="first", name="Changed source")

        def changed(_n):
            session.execute(
                text("UPDATE data_tables SET live_transaction_id=NULL WHERE id=:id"),
                {"id": w.table_id},
            )
            session.commit()
            return True

        with pytest.raises(TableRowsChanged):
            apply_table_row_rule(session, w.f.project, rule, _progress(w, session, report=changed))
        session.rollback()


def test_runtime_can_verify_evidence_but_cannot_read_or_mint_its_key(world, monkeypatch):
    from sqlalchemy.exc import DBAPIError

    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        rule = save_rule(session, w, key="first", name="Verification")
        apply_table_row_rule(session, w.f.project, rule, _progress(w, session))
        complete_rule(session, rule)
        row = read_datatable_arrow(session, session.get(DataTable, w.table_id)).to_pylist()[-1]
    sources, mac = decode_provenance(row[ROW_PROVENANCE_COLUMN])
    evidence = {"payload": signing_payload(w.f.project, w.table_id, row, sources), "mac": mac}
    w.grant(w.f.first)
    with w.as_viewer() as viewer:
        query = text("SELECT lodge_table_row_provenance_valid(:p,:t,CAST(:evidence AS jsonb))")
        params = {"p": w.f.project, "t": w.table_id, "evidence": json.dumps([evidence])}
        assert viewer.session.scalar(query, params)
        changed = {
            **evidence,
            "payload": signing_payload(w.f.project, w.table_id, {**row, "score": 999}, sources),
        }
        assert not viewer.session.scalar(query, {**params, "evidence": json.dumps([changed])})
        assert not viewer.session.scalar(query, {**params, "t": uuid.uuid4()})
        with pytest.raises(DBAPIError), viewer.session.begin_nested():
            viewer.session.execute(text("SELECT secret FROM lodge_private.table_row_signing_keys"))


def test_owner_pool_without_persisted_initiator_cannot_change_row_rules(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        rule = save_rule(session, w, key="first", name="Missing initiator")
        old = session.get(DataTable, w.table_id).live_transaction_id
        with pytest.raises(PermissionError, match="persisted initiating person"):
            apply_table_row_rule(
                session, w.f.project, rule, Progress(lambda _n: True, session.commit, lambda: True)
            )
        session.rollback()
        assert session.get(DataTable, w.table_id).live_transaction_id == old


def test_suspending_reviewer_during_scan_prevents_publication(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        rule = save_rule(session, w, key="first", name="Suspended initiator")
        old = session.get(DataTable, w.table_id).live_transaction_id

        def revoke(_n):
            session.execute(
                text("UPDATE users SET is_active=false WHERE id=:id"),
                {"id": uuid.UUID(w.f.principal.principal_id)},
            )
            session.commit()
            return True

        with pytest.raises(PermissionError):
            apply_table_row_rule(session, w.f.project, rule, _progress(w, session, report=revoke))
        session.rollback()
        assert session.get(DataTable, w.table_id).live_transaction_id == old


def test_scope_administrator_still_needs_actual_marking_assign_authority(world, monkeypatch):
    from backend.modules.permissions.data_access.authority import AuthorityRequired

    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        rule = save_rule(session, w, key="first", name="Marking authority")
        session.execute(
            text(
                "UPDATE access_rules SET definition=jsonb_set(definition,'{markings}',"
                "CAST(:markings AS jsonb)) WHERE id=:id"
            ),
            {"id": rule.id, "markings": json.dumps([str(w.f.marking)])},
        )
        session.commit()
        rule = get_rule(session, w.f.project, rule.id)
        old = session.get(DataTable, w.table_id).live_transaction_id
        with pytest.raises(AuthorityRequired):
            apply_table_row_rule(session, w.f.project, rule, _progress(w, session))
        session.rollback()
        assert session.get(DataTable, w.table_id).live_transaction_id == old


def test_failed_database_commit_restores_iceberg_catalog_pointer(world, monkeypatch):
    from sqlalchemy.exc import DBAPIError

    from backend.core.tables.iceberg import table_identifier
    from backend.core.tables.iceberg.catalog_pointers import catalog_pointer

    w = world
    if w.storage_format != "iceberg":
        pytest.skip("Iceberg catalog transaction compensation")
    identifier = table_identifier(w.f.project, w.table_id, tenant_id=w.f.tenant)
    with system(monkeypatch), Session(w.owner_engine) as session:
        rule = save_rule(session, w, key="first", name="Failed commit")
        before = catalog_pointer(*identifier)
        old_head = session.get(DataTable, w.table_id).live_transaction_id
        apply_table_row_rule(session, w.f.project, rule, _progress(w, session))
        assert catalog_pointer(*identifier).location != before.location
        session.execute(
            text(
                "CREATE TEMP TABLE failed_row_commit_probe (id uuid PRIMARY KEY, "
                "parent uuid REFERENCES failed_row_commit_probe(id) "
                "DEFERRABLE INITIALLY DEFERRED) ON COMMIT DROP"
            )
        )
        session.execute(
            text("INSERT INTO failed_row_commit_probe VALUES (:id,:missing)"),
            {"id": uuid.uuid4(), "missing": uuid.uuid4()},
        )
        with pytest.raises(DBAPIError):
            session.commit()
        session.rollback()
        assert catalog_pointer(*identifier) == before
        assert session.get(DataTable, w.table_id).live_transaction_id == old_head


def test_row_rule_and_authenticated_data_follow_logical_table_branch_copies(world, monkeypatch):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.tables.ingestion.branching import require_branch_owned_table
    from backend.models.project_branches import ProjectBranch
    from backend.modules.permissions.data_access.table_row_access import row_signer

    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        first = save_rule(session, w, key="first", name="Branch first")
        apply_table_row_rule(session, w.f.project, first, _progress(w, session))
        complete_rule(session, first)
        main = session.get(DataTable, w.table_id)
        branch = ProjectBranch(project_id=w.f.project, tenant_id=w.f.tenant, name="Row policy copy")
        session.add(branch)
        session.commit()
        branch_id = branch.id
        with selected_branch_scope(branch_id):
            working = require_branch_owned_table(session, branch, main, action="change rows")
            session.commit()
            branch_table_id = working.id
            signer = row_signer(session, w.f.project, branch_table_id)
            rows = read_datatable_arrow(session, working).to_pylist()
            assert len(rows) == 10
            assert all(signer.sources(row) for row in rows)
        second = save_rule(session, w, key="second", name="Branch second")
        result = apply_table_row_rule(session, w.f.project, second, _progress(w, session))
        assert result == {"scanned": 20, "tables": 2}
        complete_rule(session, second)
    w.grant(w.f.first)
    with w.as_viewer() as viewer:
        assert read_datatable_arrow(viewer.session, viewer.table).num_rows == 0
        with selected_branch_scope(branch_id):
            copied = viewer.session.get(DataTable, branch_table_id)
            assert read_datatable_arrow(viewer.session, copied).num_rows == 0


def test_row_storage_entrypoints_refuse_an_ordinary_runtime_viewer(world):
    from backend.core.tables.transactions.row_rewrite import publish_native_rewrite
    from backend.core.tables.transactions.row_rewrite_iceberg import (
        IcebergRowStage,
        publish_iceberg_rewrite,
    )

    with world.as_viewer() as viewer:
        with pytest.raises(RuntimeError, match="explicit system worker scope"):
            IcebergRowStage(viewer.table)
        with pytest.raises(RuntimeError, match="explicit system worker scope"):
            publish_native_rewrite(
                viewer.session, viewer.table, uuid.uuid4(), [], [], idempotency_key="refused"
            )
        with pytest.raises(RuntimeError, match="explicit system worker scope"):
            publish_iceberg_rewrite(viewer.session, viewer.table, uuid.uuid4(), [], [], None)
