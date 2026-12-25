"""Tests for the data_quality_rule model + CRUD helpers."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, select

from backend.models.projects.projects import Project
from backend.models.tables.data_quality_rules import DataQualityRule
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.quality import (
    RULE_TYPES,
    create_rule,
    delete_rule,
    list_due_rules_for_tenant,
    list_rules_for_asset,
    list_rules_for_tenant,
    update_rule,
)
from backend.modules.quality.rules import InvalidRuleScheduleError, UnknownRuleTypeError

pytestmark = pytest.mark.unit


def _table(session: Session, project: Project, tenant_id: uuid.UUID | None = None) -> DataTable:
    table = DataTable(
        tenant_id=tenant_id,
        project_id=project.id,
        display_name=f"table-{uuid.uuid4()}",
        pg_table_name=f"data_{uuid.uuid4().hex}",
    )
    session.add(table)
    session.commit()
    session.refresh(table)
    return table


class TestCreateRule:
    def test_creates_row(self, db_session: Session, project: Project) -> None:
        asset_id = _table(db_session, project).id
        rule = create_rule(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=asset_id,
            name="revenue-not-null",
            rule_type="not_null",
            config={"column": "revenue"},
            description="Revenue must be populated",
        )
        db_session.commit()

        stored = db_session.scalars(
            select(DataQualityRule).where(DataQualityRule.id == rule.id)
        ).one()
        assert stored.asset_kind == "datatable"
        assert stored.name == "revenue-not-null"
        assert stored.rule_type == "not_null"
        assert stored.config == {"column": "revenue"}
        assert stored.enabled is True
        assert stored.schedule_cron is None
        assert stored.retry_count == 0

    def test_accepts_valid_schedule_cron(self, db_session: Session, project: Project) -> None:
        rule = create_rule(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=_table(db_session, project).id,
            name="scheduled",
            rule_type="not_null",
            schedule_cron="*/15 * * * *",
        )
        db_session.commit()

        assert rule.schedule_cron == "*/15 * * * *"

    def test_invalid_schedule_cron_raises(self, db_session: Session) -> None:
        with pytest.raises(InvalidRuleScheduleError):
            create_rule(
                db_session,
                asset_kind=AssetKind.DATATABLE,
                asset_id=uuid.uuid4(),
                name="bad-schedule",
                rule_type="not_null",
                schedule_cron="not a cron",
            )

    def test_unknown_rule_type_raises(self, db_session: Session) -> None:
        """The evaluator can't dispatch on an unknown type — fail fast
        at insert so the admin UI surfaces a clear error instead of
        silently storing a dead rule."""
        with pytest.raises(UnknownRuleTypeError):
            create_rule(
                db_session,
                asset_kind=AssetKind.DATATABLE,
                asset_id=uuid.uuid4(),
                name="whatever",
                rule_type="something_bogus",
            )

    def test_duplicate_name_on_same_asset_fails(
        self, db_session: Session, project: Project
    ) -> None:
        from sqlalchemy.exc import IntegrityError

        asset_id = _table(db_session, project).id
        create_rule(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=asset_id,
            name="dup",
            rule_type="not_null",
        )
        db_session.commit()

        with pytest.raises(IntegrityError):
            create_rule(
                db_session,
                asset_kind=AssetKind.DATATABLE,
                asset_id=asset_id,
                name="dup",
                rule_type="unique",
            )
            db_session.commit()
        db_session.rollback()

    def test_same_name_on_different_assets_ok(self, db_session: Session, project: Project) -> None:
        a = _table(db_session, project).id
        b = _table(db_session, project).id
        create_rule(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=a,
            name="freshness-24h",
            rule_type="freshness",
        )
        create_rule(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=b,
            name="freshness-24h",
            rule_type="freshness",
        )
        db_session.commit()
        # Both commit.

    def test_all_rule_types_accepted(self, db_session: Session, project: Project) -> None:
        asset_id = _table(db_session, project).id
        for rt in RULE_TYPES:
            create_rule(
                db_session,
                asset_kind=AssetKind.DATATABLE,
                asset_id=asset_id,
                name=f"rule-{rt}",
                rule_type=rt,
            )
        db_session.commit()
        rows = list_rules_for_asset(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=asset_id,
            tenant_id=project.tenant_id,
        )
        assert len(rows) == len(RULE_TYPES)


class TestUpdateRule:
    def test_patch_fields(self, db_session: Session, project: Project) -> None:
        asset_id = _table(db_session, project).id
        rule = create_rule(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=asset_id,
            name="r1",
            rule_type="unique",
        )
        db_session.commit()

        updated = update_rule(
            db_session,
            rule.id,
            config={"column": "id"},
            enabled=False,
            description="disabled for noise",
            tenant_id=project.tenant_id,
        )
        db_session.commit()

        assert updated is not None
        assert updated.config == {"column": "id"}
        assert updated.enabled is False
        assert updated.description == "disabled for noise"

    def test_patch_schedule_resets_pending_state(
        self, db_session: Session, project: Project
    ) -> None:
        rule = create_rule(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=_table(db_session, project).id,
            name="scheduled",
            rule_type="not_null",
        )
        rule.next_scheduled_run_at = datetime.now(timezone.utc) + timedelta(days=1)
        rule.next_retry_at = datetime.now(timezone.utc) + timedelta(hours=1)
        rule.retry_count = 3
        db_session.add(rule)
        db_session.commit()

        updated = update_rule(
            db_session,
            rule.id,
            schedule_cron="0 * * * *",
            tenant_id=project.tenant_id,
        )
        db_session.commit()

        assert updated is not None
        assert updated.schedule_cron == "0 * * * *"
        assert updated.next_scheduled_run_at is None
        assert updated.next_retry_at is None
        assert updated.retry_count == 0

        cleared = update_rule(db_session, rule.id, schedule_cron=None, tenant_id=project.tenant_id)
        db_session.commit()

        assert cleared is not None
        assert cleared.schedule_cron is None

    def test_missing_id_returns_none(self, db_session: Session) -> None:
        assert update_rule(db_session, uuid.uuid4(), name="x") is None

    def test_tenant_scope_prevents_cross_update(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """A caller in tenant A must not be able to update a rule in
        tenant B even if they know its id."""
        tenant_a = uuid.uuid4()
        table = _table(db_session, project, tenant_id=tenant_a)
        rule = create_rule(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=table.id,
            name="scoped",
            rule_type="not_null",
            tenant_id=tenant_a,
        )
        db_session.commit()

        # tenant_id=None (pre-tenant-scoping caller) can't see tenant A's rule.
        assert update_rule(db_session, rule.id, name="hijack", tenant_id=None) is None


class TestDeleteRule:
    def test_removes_row(self, db_session: Session, project: Project) -> None:
        asset_id = _table(db_session, project).id
        rule = create_rule(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=asset_id,
            name="gone",
            rule_type="not_null",
        )
        db_session.commit()

        assert delete_rule(db_session, rule.id, tenant_id=project.tenant_id) is True
        db_session.commit()
        assert (
            db_session.scalars(select(DataQualityRule).where(DataQualityRule.id == rule.id)).first()
            is None
        )

    def test_missing_id_returns_false(self, db_session: Session) -> None:
        assert delete_rule(db_session, uuid.uuid4()) is False


class TestListHelpers:
    def test_list_rules_for_asset_newest_first(self, db_session: Session, project: Project) -> None:
        asset_id = _table(db_session, project).id
        for n in ["a", "b", "c"]:
            create_rule(
                db_session,
                asset_kind=AssetKind.DATATABLE,
                asset_id=asset_id,
                name=n,
                rule_type="not_null",
            )
            db_session.commit()

        rows = list_rules_for_asset(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=asset_id,
            tenant_id=project.tenant_id,
        )
        names = [r.name for r in rows]
        # Newest first in the order we created them.
        assert names == ["c", "b", "a"]

    def test_list_rules_for_tenant_enabled_only(
        self, db_session: Session, project: Project
    ) -> None:
        asset_id = _table(db_session, project).id
        live = create_rule(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=asset_id,
            name="live",
            rule_type="not_null",
        )
        dead = create_rule(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=asset_id,
            name="dead",
            rule_type="not_null",
            enabled=False,
        )
        db_session.commit()

        all_rows = list_rules_for_tenant(db_session, tenant_id=project.tenant_id)
        enabled_rows = list_rules_for_tenant(
            db_session,
            tenant_id=project.tenant_id,
            enabled_only=True,
        )
        all_ids = {r.id for r in all_rows}
        enabled_ids = {r.id for r in enabled_rows}
        assert live.id in all_ids and live.id in enabled_ids
        assert dead.id in all_ids and dead.id not in enabled_ids

    def test_list_tenant_isolated(self, db_session: Session, project: Project) -> None:
        tenant_a = uuid.uuid4()
        tenant_b = uuid.uuid4()
        table_a = _table(db_session, project, tenant_id=tenant_a)
        table_b = _table(db_session, project, tenant_id=tenant_b)
        create_rule(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=table_a.id,
            name="a-rule",
            rule_type="not_null",
            tenant_id=tenant_a,
        )
        create_rule(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=table_b.id,
            name="b-rule",
            rule_type="not_null",
            tenant_id=tenant_b,
        )
        db_session.commit()

        a_rows = list_rules_for_tenant(db_session, tenant_id=tenant_a)
        assert {r.name for r in a_rows} == {"a-rule"}

    def test_list_due_rules_includes_new_and_due_retry(
        self, db_session: Session, project: Project
    ) -> None:
        now = datetime(2026, 4, 30, 12, 0, tzinfo=timezone.utc)
        new_rule = create_rule(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=_table(db_session, project).id,
            name="new",
            rule_type="not_null",
        )
        retry_rule = create_rule(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=_table(db_session, project).id,
            name="retry",
            rule_type="not_null",
        )
        future_rule = create_rule(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=_table(db_session, project).id,
            name="future",
            rule_type="not_null",
        )
        retry_rule.next_retry_at = now - timedelta(minutes=1)
        future_rule.next_scheduled_run_at = now + timedelta(hours=1)
        db_session.add(retry_rule)
        db_session.add(future_rule)
        db_session.commit()

        due = list_due_rules_for_tenant(db_session, now=now, tenant_id=project.tenant_id)
        due_ids = {r.id for r in due}
        assert new_rule.id in due_ids
        assert retry_rule.id in due_ids
        assert future_rule.id not in due_ids
