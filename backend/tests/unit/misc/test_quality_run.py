"""Tests for the quality_runs model + read/write helpers."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, select

from backend.models.operations.quality_runs import QualityRun
from backend.models.tables.data_quality_rules import DataQualityRule
from backend.modules.assets import AssetKind
from backend.modules.quality import (
    InvalidOutcomeError,
    create_rule,
    delete_rule,
    latest_run_per_rule,
    outcome_counts,
    record_quality_run,
    runs_for_asset,
    runs_for_rule,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def bypass_asset_lookup_for_history_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    """History behavior is independent of rule creation's asset lookup."""
    monkeypatch.setattr(
        "backend.modules.quality.rules._tenant_id_for_asset",
        lambda *_args, **_kwargs: None,
    )


def _rule(
    session: Session,
    *,
    name: str = "r",
    tenant_id: uuid.UUID | None = None,
) -> DataQualityRule:
    return create_rule(
        session,
        asset_kind=AssetKind.DATATABLE,
        asset_id=uuid.uuid4(),
        name=name,
        rule_type="not_null",
        tenant_id=tenant_id,
    )


class TestRecordQualityRun:
    def test_inserts_row(self, db_session: Session) -> None:
        rule = _rule(db_session, name="basic")
        db_session.commit()
        run = record_quality_run(
            db_session,
            rule=rule,
            outcome="pass",
            metric={"rows": 100, "nulls": 0},
            message="OK",
        )
        db_session.commit()

        stored = db_session.scalars(select(QualityRun).where(QualityRun.id == run.id)).one()
        assert stored.outcome == "pass"
        assert stored.rule_id == rule.id
        # Denormalized context for post-delete forensics.
        assert stored.rule_name == "basic"
        assert stored.rule_type == "not_null"
        assert stored.asset_kind == "datatable"
        assert stored.asset_id == rule.asset_id

    def test_invalid_outcome_rejected(self, db_session: Session) -> None:
        rule = _rule(db_session)
        db_session.commit()
        with pytest.raises(InvalidOutcomeError):
            record_quality_run(db_session, rule=rule, outcome="dunno")

    def test_appends_every_call(self, db_session: Session) -> None:
        """Unlike asset_health, quality_runs is append-only —
        re-running the same rule records a new row each time."""
        rule = _rule(db_session, name="repeat")
        db_session.commit()
        for _ in range(3):
            record_quality_run(db_session, rule=rule, outcome="pass")
        db_session.commit()

        rows = runs_for_rule(db_session, rule.id)
        assert len(rows) == 3

    def test_rule_deletion_preserves_history(self, db_session: Session) -> None:
        """ON DELETE SET NULL keeps the history readable after a
        rule is deleted — the denormalized fields carry the context."""
        rule = _rule(db_session, name="soon-deleted")
        db_session.commit()
        record_quality_run(
            db_session,
            rule=rule,
            outcome="fail",
            message="column nulls",
        )
        db_session.commit()

        assert delete_rule(db_session, rule.id) is True
        db_session.commit()

        rows = list(
            db_session.scalars(
                select(QualityRun).where(QualityRun.rule_name == "soon-deleted")
            ).all()
        )
        assert len(rows) == 1
        # FK was set to NULL, not the row removed.
        assert rows[0].rule_id is None
        assert rows[0].outcome == "fail"
        assert rows[0].message == "column nulls"


class TestLatestRunPerRule:
    def test_returns_most_recent_per_rule(self, db_session: Session) -> None:
        r1 = _rule(db_session, name="r1")
        r2 = _rule(db_session, name="r2")
        db_session.commit()

        now = datetime.now(timezone.utc)
        record_quality_run(db_session, rule=r1, outcome="pass", ran_at=now - timedelta(hours=2))
        record_quality_run(db_session, rule=r1, outcome="fail", ran_at=now)
        record_quality_run(db_session, rule=r2, outcome="pass", ran_at=now)
        db_session.commit()

        latest = latest_run_per_rule(db_session)
        assert latest[r1.id].outcome == "fail"
        assert latest[r2.id].outcome == "pass"

    def test_rules_with_no_runs_absent(self, db_session: Session) -> None:
        rule = _rule(db_session)
        db_session.commit()
        latest = latest_run_per_rule(db_session)
        assert rule.id not in latest

    def test_tenant_isolation(self, db_session: Session) -> None:
        t_a = uuid.uuid4()
        t_b = uuid.uuid4()
        r_a = _rule(db_session, name="ra", tenant_id=t_a)
        r_b = _rule(db_session, name="rb", tenant_id=t_b)
        db_session.commit()

        record_quality_run(db_session, rule=r_a, outcome="pass")
        record_quality_run(db_session, rule=r_b, outcome="fail")
        db_session.commit()

        a_only = latest_run_per_rule(db_session, tenant_id=t_a)
        assert r_a.id in a_only
        assert r_b.id not in a_only


class TestRunsForAsset:
    def test_returns_every_run_across_rules(self, db_session: Session) -> None:
        asset_id = uuid.uuid4()
        r1 = create_rule(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=asset_id,
            name="null",
            rule_type="not_null",
        )
        r2 = create_rule(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=asset_id,
            name="unique",
            rule_type="unique",
        )
        db_session.commit()

        record_quality_run(db_session, rule=r1, outcome="pass")
        record_quality_run(db_session, rule=r2, outcome="fail")
        db_session.commit()

        rows = runs_for_asset(db_session, asset_kind=AssetKind.DATATABLE, asset_id=asset_id)
        names = {r.rule_name for r in rows}
        assert names == {"null", "unique"}


class TestOutcomeCounts:
    def test_aggregates(self, db_session: Session) -> None:
        rule = _rule(db_session)
        db_session.commit()
        for _ in range(2):
            record_quality_run(db_session, rule=rule, outcome="pass")
        record_quality_run(db_session, rule=rule, outcome="fail")
        record_quality_run(db_session, rule=rule, outcome="error")
        db_session.commit()

        counts = outcome_counts(db_session)
        assert counts["pass"] == 2
        assert counts["fail"] == 1
        assert counts["error"] == 1

    def test_since_window(self, db_session: Session) -> None:
        rule = _rule(db_session)
        db_session.commit()
        now = datetime.now(timezone.utc)
        record_quality_run(db_session, rule=rule, outcome="pass", ran_at=now - timedelta(days=2))
        record_quality_run(db_session, rule=rule, outcome="pass", ran_at=now)
        db_session.commit()

        counts = outcome_counts(db_session, since=now - timedelta(hours=1))
        assert counts["pass"] == 1
