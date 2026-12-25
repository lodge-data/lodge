"""Tests for the rule evaluator dispatch + per-type handlers."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.unit.agent.quality_evaluator_helpers import *  # noqa: F403


class TestNotNullHandler:
    def test_pass_when_size_positive(self, db_session: Session, project: Project) -> None:
        doc = _doc(db_session, project, chunks=3)
        rule = create_rule(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=doc.id,
            name="nn",
            rule_type="not_null",
        )
        db_session.commit()

        run = evaluate_rule(db_session, rule)
        db_session.commit()
        assert run.outcome == "pass"
        assert run.metric == {"size": 3}

    def test_fail_when_size_zero(self, db_session: Session, project: Project) -> None:
        doc = _doc(db_session, project, chunks=0)
        rule = create_rule(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=doc.id,
            name="nn",
            rule_type="not_null",
        )
        db_session.commit()

        run = evaluate_rule(db_session, rule)
        db_session.commit()
        assert run.outcome == "fail"
        assert run.metric == {"size": 0}

    def test_error_when_kind_has_no_size(self, db_session: Session, project: Project) -> None:
        """Transforms have no size column, so the handler
        errors rather than silently passing."""
        from backend.models.transforms import Transform

        transform = Transform(
            project_id=project.id,
            display_name="No size signal",
            kind="sql",
            source_code="select 1",
            inputs=[],
        )
        db_session.add(transform)
        db_session.commit()
        db_session.refresh(transform)

        rule = create_rule(
            db_session,
            asset_kind=AssetKind.TRANSFORM,
            asset_id=transform.id,
            name="nn",
            rule_type="not_null",
        )
        db_session.commit()

        run = evaluate_rule(db_session, rule)
        db_session.commit()
        assert run.outcome == "error"
        assert "no size signal" in (run.message or "")

    def test_asset_deletion_errors_cleanly(self, db_session: Session, project: Project) -> None:
        """If the asset is hard-deleted between rule creation and
        evaluation, emit error — not crash the run loop."""
        doc = _doc(db_session, project)
        rule = create_rule(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=doc.id,
            name="nn",
            rule_type="not_null",
        )
        db_session.commit()

        db_session.delete(doc)
        db_session.commit()

        run = evaluate_rule(db_session, rule)
        db_session.commit()
        assert run.outcome == "error"
        assert "asset missing" in (run.message or "")


class TestFreshnessHandler:
    def test_pass_when_fresh(self, db_session: Session, project: Project) -> None:
        doc = _doc(db_session, project)
        # updated_at just got stamped by the insert.
        rule = create_rule(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=doc.id,
            name="fresh",
            rule_type="freshness",
            config={"max_age_hours": 24},
        )
        db_session.commit()

        run = evaluate_rule(db_session, rule)
        db_session.commit()
        assert run.outcome == "pass"

    def test_fail_when_stale(self, db_session: Session, project: Project) -> None:
        doc = _doc(db_session, project)
        # Force an old updated_at.
        doc.updated_at = datetime.now(timezone.utc) - timedelta(hours=48)
        db_session.add(doc)
        db_session.commit()

        rule = create_rule(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=doc.id,
            name="stale",
            rule_type="freshness",
            config={"max_age_hours": 24},
        )
        db_session.commit()

        run = evaluate_rule(db_session, rule)
        db_session.commit()
        assert run.outcome == "fail"
        assert run.metric is not None
        assert run.metric["age_hours"] >= 48

    def test_missing_config_errors(self, db_session: Session, project: Project) -> None:
        doc = _doc(db_session, project)
        rule = create_rule(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=doc.id,
            name="noconf",
            rule_type="freshness",
            config={},
        )
        db_session.commit()

        run = evaluate_rule(db_session, rule)
        db_session.commit()
        assert run.outcome == "error"
        assert "max_age_hours" in (run.message or "")

    def test_negative_config_errors(self, db_session: Session, project: Project) -> None:
        doc = _doc(db_session, project)
        rule = create_rule(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=doc.id,
            name="negative",
            rule_type="freshness",
            config={"max_age_hours": -1},
        )
        db_session.commit()

        run = evaluate_rule(db_session, rule)
        db_session.commit()
        assert run.outcome == "error"


class TestRowCountDeltaHandler:
    def test_pass_inside_bounds(self, db_session: Session, project: Project) -> None:
        t = _table(db_session, project, rows=100)
        rule = create_rule(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=t.id,
            name="bounded",
            rule_type="row_count_delta",
            config={"min": 10, "max": 1000},
        )
        db_session.commit()

        run = evaluate_rule(db_session, rule)
        db_session.commit()
        assert run.outcome == "pass"

    def test_fail_below_min(self, db_session: Session, project: Project) -> None:
        t = _table(db_session, project, rows=0)
        rule = create_rule(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=t.id,
            name="too-small",
            rule_type="row_count_delta",
            config={"min": 10},
        )
        db_session.commit()

        run = evaluate_rule(db_session, rule)
        db_session.commit()
        assert run.outcome == "fail"
        assert "< min" in (run.message or "")

    def test_fail_above_max(self, db_session: Session, project: Project) -> None:
        t = _table(db_session, project, rows=5000)
        rule = create_rule(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=t.id,
            name="too-big",
            rule_type="row_count_delta",
            config={"max": 1000},
        )
        db_session.commit()

        run = evaluate_rule(db_session, rule)
        db_session.commit()
        assert run.outcome == "fail"
        assert "> max" in (run.message or "")

    def test_wrong_kind_errors(self, db_session: Session, project: Project) -> None:
        doc = _doc(db_session, project)
        rule = create_rule(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=doc.id,
            name="wrong-kind",
            rule_type="row_count_delta",
            config={"min": 1},
        )
        db_session.commit()

        run = evaluate_rule(db_session, rule)
        db_session.commit()
        assert run.outcome == "error"
        assert "only applies to datatables" in (run.message or "")

    def test_no_bounds_errors(self, db_session: Session, project: Project) -> None:
        t = _table(db_session, project)
        rule = create_rule(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=t.id,
            name="empty",
            rule_type="row_count_delta",
            config={},
        )
        db_session.commit()

        run = evaluate_rule(db_session, rule)
        db_session.commit()
        assert run.outcome == "error"
