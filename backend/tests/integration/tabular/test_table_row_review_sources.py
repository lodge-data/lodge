"""An exact rule's transient hold reveals review metadata while bytes stay held."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.tables.data_tables import DataTable
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access.contributions import (
    Contribution,
    replace_source_contributions,
)
from backend.modules.permissions.data_access.table_row_review import list_table_row_review_sources
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    save_rule,
    system,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    world as world,
)

pytestmark = pytest.mark.integration


def _sources(w, rule):
    with tenant_scope(w.f.tenant), principal_scope(w.f.principal), Session(w.engine) as session:
        return list_table_row_review_sources(session, w.f.project, rule.id)


def test_own_hold_opens_only_metadata_and_other_hold_or_tuple_still_closes_it(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        rule = save_rule(session, w, key="first", name="Held row source")
        head = session.get(DataTable, w.table_id).live_transaction_id
        session.execute(
            text(
                "INSERT INTO lodge_private.access_record_holds "
                "(project_id,target_kind,target_id,rule_id,instance_id,operations) "
                "VALUES (:p,'datatable',:t,:r,:t,ARRAY['read'])"
            ),
            {"p": w.f.project, "t": w.table_id, "r": rule.id},
        )
        session.commit()
    with w.as_viewer() as viewer:
        assert viewer.table is None
    assert _sources(w, rule) == [
        {
            "id": w.table_id,
            "name": "games",
            "live_transaction_id": head,
            "branch_id": None,
            "branch_name": None,
        }
    ]
    other_hold = uuid.uuid4()
    with system(monkeypatch), Session(w.owner_engine) as session:
        session.execute(
            text(
                "INSERT INTO lodge_private.access_record_holds "
                "(project_id,target_kind,target_id,rule_id,instance_id,operations) "
                "VALUES (:p,'datatable',:t,:r,:t,ARRAY['read'])"
            ),
            {"p": w.f.project, "t": w.table_id, "r": other_hold},
        )
        session.commit()
    assert _sources(w, rule) == []
    with system(monkeypatch), Session(w.owner_engine) as session:
        session.execute(
            text("DELETE FROM lodge_private.access_record_holds WHERE rule_id=:r"),
            {"r": other_hold},
        )
        replace_source_contributions(
            session,
            w.f.project,
            source_kind="direct",
            source_id=uuid.uuid4(),
            contributions=[
                Contribution(
                    AssetKind.DATATABLE,
                    w.table_id,
                    AccessRequirements(
                        frozenset({ScopeRequirement(w.f.dimension, frozenset({w.f.first}))})
                    ),
                )
            ],
        )
        session.commit()
    assert _sources(w, rule) == []
    w.grant(w.f.first)
    assert len(_sources(w, rule)) == 1
    w.grant()
    assert _sources(w, rule) == []


def test_pending_other_rule_and_wrong_admission_cannot_reveal_review_source(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        rule = save_rule(session, w, key="first", name="Own source")
        other = save_rule(session, w, key="second", name="Other pending source")
    assert _sources(w, rule) == []
    with system(monkeypatch), Session(w.owner_engine) as session:
        session.execute(text("DELETE FROM access_rules WHERE id=:r"), {"r": other.id})
        session.commit()
    with w.as_viewer() as viewer:
        with pytest.raises(DBAPIError) as denied, viewer.session.begin_nested():
            viewer.session.scalar(
                text("SELECT lodge_table_row_review_sources(:p,:r)"),
                {"p": w.f.project, "r": rule.id},
            )
        assert denied.value.orig.pgcode == "42501"
        list_table_row_review_sources(viewer.session, w.f.project, rule.id)
        with pytest.raises(DBAPIError) as forged, viewer.session.begin_nested():
            viewer.session.scalar(
                text("SELECT lodge_table_row_review_sources(:p,:r)"),
                {"p": w.f.project, "r": uuid.uuid4()},
            )
        assert forged.value.orig.pgcode == "42501"


def test_wrong_tenant_and_inactive_reviewer_cannot_list_source(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        rule = save_rule(session, w, key="first", name="Live review identity")
    with tenant_scope(uuid.uuid4()), principal_scope(w.f.principal), Session(w.engine) as session:
        with pytest.raises((PermissionError, DBAPIError)):
            list_table_row_review_sources(session, w.f.project, rule.id)
    with system(monkeypatch), Session(w.owner_engine) as session:
        session.execute(
            text("UPDATE users SET is_active=false WHERE id=:id"),
            {"id": uuid.UUID(w.f.principal.principal_id)},
        )
        session.commit()
    with pytest.raises(PermissionError):
        _sources(w, rule)
