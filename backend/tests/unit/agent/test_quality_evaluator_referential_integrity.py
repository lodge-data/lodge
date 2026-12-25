"""Tests for the rule evaluator dispatch + per-type handlers."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.unit.agent.quality_evaluator_helpers import *  # noqa: F403


class TestReferentialIntegrityHandler:
    def _table(
        self,
        session: Session,
        project_id: uuid.UUID,
        *,
        column: str,
        tenant_id: uuid.UUID | None = None,
    ) -> DataTable:
        table = DataTable(
            project_id=project_id,
            tenant_id=tenant_id,
            display_name=f"ri-{column}",
            pg_table_name=f"t_{uuid.uuid4().hex[:6]}",
            columns=[{"name": column, "type": "TEXT"}],
            row_count=3,
        )
        session.add(table)
        session.commit()
        session.refresh(table)
        return table

    def _rule(
        self, *, config: dict, asset_kind: AssetKind = AssetKind.DATATABLE
    ) -> DataQualityRule:
        return create_rule_model(
            asset_kind=asset_kind,
            rule_type="referential_integrity",
            config=config,
        )

    def test_pass_when_source_values_exist_in_target(
        self, db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source = self._table(db_session, project.id, column="customer_id")
        target = self._table(db_session, project.id, column="id")
        rule = self._rule(
            config={
                "column": "customer_id",
                "target_table_id": str(target.id),
                "target_column": "id",
            }
        )

        import backend.modules.quality.evaluator as ev_mod

        def _stats(session, source_datatable, source_column, target_datatable, target_column):  # noqa: ARG001
            return ReferentialIntegrityStatistics(
                source_column=source_column,
                target_column=target_column,
                source_data_source="transaction",
                target_data_source="transaction",
                checked_row_count=3,
                missing_row_count=0,
                missing_distinct_count=0,
                missing_value_sample=[],
            )

        monkeypatch.setattr(ev_mod, "compute_referential_integrity_statistics", _stats)

        result = ev_mod._eval_referential_integrity(db_session, rule, source)  # noqa: SLF001

        assert result.outcome == "pass"
        assert result.metric is not None
        assert result.metric["target_table_id"] == str(target.id)
        assert result.metric["missing_row_count"] == 0

    def test_fail_when_source_values_are_missing_from_target(
        self, db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        source = self._table(db_session, project.id, column="customer_id")
        target = self._table(db_session, project.id, column="id")
        rule = self._rule(
            config={
                "column": "customer_id",
                "target_table_id": str(target.id),
                "target_column": "id",
            }
        )

        import backend.modules.quality.evaluator as ev_mod

        def _stats(session, source_datatable, source_column, target_datatable, target_column):  # noqa: ARG001
            return ReferentialIntegrityStatistics(
                source_column=source_column,
                target_column=target_column,
                source_data_source="archive",
                target_data_source="transaction",
                checked_row_count=4,
                missing_row_count=2,
                missing_distinct_count=1,
                missing_value_sample=["missing-customer"],
            )

        monkeypatch.setattr(ev_mod, "compute_referential_integrity_statistics", _stats)

        result = ev_mod._eval_referential_integrity(db_session, rule, source)  # noqa: SLF001

        assert result.outcome == "fail"
        assert result.metric is not None
        assert result.metric["source_data_source"] == "archive"
        assert result.metric["missing_value_sample"] == ["missing-customer"]
        assert "missing from target column" in (result.message or "")

    def test_missing_target_config_errors(self, db_session: Session, project: Project) -> None:
        source = self._table(db_session, project.id, column="customer_id")
        rule = self._rule(config={"column": "customer_id", "target_column": "id"})

        import backend.modules.quality.evaluator as ev_mod

        result = ev_mod._eval_referential_integrity(db_session, rule, source)  # noqa: SLF001

        assert result.outcome == "error"
        assert "target_table_id" in (result.message or "")

    def test_cross_project_target_errors(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        other_project = Project(name=f"other-{uuid.uuid4()}", owner_id=admin_user.id)
        db_session.add(other_project)
        db_session.commit()
        db_session.refresh(other_project)
        source = self._table(db_session, project.id, column="customer_id")
        target = self._table(db_session, other_project.id, column="id")
        rule = self._rule(
            config={
                "column": "customer_id",
                "target_table_id": str(target.id),
                "target_column": "id",
            }
        )

        import backend.modules.quality.evaluator as ev_mod

        result = ev_mod._eval_referential_integrity(db_session, rule, source)  # noqa: SLF001

        assert result.outcome == "error"
        assert "same project" in (result.message or "")

    def test_cross_tenant_target_errors(self, db_session: Session, project: Project) -> None:
        source = self._table(
            db_session,
            project.id,
            column="customer_id",
            tenant_id=uuid.uuid4(),
        )
        target = self._table(db_session, project.id, column="id", tenant_id=uuid.uuid4())
        rule = self._rule(
            config={
                "column": "customer_id",
                "target_table_id": str(target.id),
                "target_column": "id",
            }
        )

        import backend.modules.quality.evaluator as ev_mod

        result = ev_mod._eval_referential_integrity(db_session, rule, source)  # noqa: SLF001

        assert result.outcome == "error"
        assert "same tenant" in (result.message or "")

    def test_wrong_kind_errors(self, db_session: Session, project: Project) -> None:
        target = self._table(db_session, project.id, column="id")
        rule = self._rule(
            asset_kind=AssetKind.DOCUMENT,
            config={
                "column": "customer_id",
                "target_table_id": str(target.id),
                "target_column": "id",
            },
        )

        import backend.modules.quality.evaluator as ev_mod

        result = ev_mod._eval_referential_integrity(db_session, rule, object())  # noqa: SLF001

        assert result.outcome == "error"
        assert "only applies to datatables" in (result.message or "")
