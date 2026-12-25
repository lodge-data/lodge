"""Tests for the rule evaluator dispatch + per-type handlers."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.unit.agent.quality_evaluator_helpers import *  # noqa: F403


class TestUniqueHandler:
    def test_pass_when_column_has_no_duplicate_non_null_values(
        self, db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        t = _table(db_session, project)
        t.columns = [{"name": "external_id", "type": "TEXT"}]
        db_session.add(t)
        db_session.commit()
        rule = create_rule(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=t.id,
            name="unique-external-id",
            rule_type="unique",
            config={"column": "external_id"},
        )
        db_session.commit()

        import backend.modules.quality.evaluator as ev_mod

        def _stats(session, datatable, column_name):  # noqa: ARG001
            return ColumnStatistics(
                column_name=column_name,
                data_source="transaction",
                row_count=3,
                non_null_count=2,
                null_count=1,
                distinct_non_null_count=2,
                duplicate_non_null_count=0,
                min_value="A",
                max_value="B",
                sample_values=["A", "B"],
                duplicate_value_sample=[],
            )

        monkeypatch.setattr(ev_mod, "compute_column_statistics", _stats)

        run = evaluate_rule(db_session, rule)
        db_session.commit()
        assert run.outcome == "pass"
        assert run.metric is not None
        assert run.metric["column"] == "external_id"
        assert run.metric["duplicate_non_null_count"] == 0

    def test_fail_when_column_has_duplicate_non_null_values(
        self, db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        t = _table(db_session, project)
        t.columns = [{"name": "external_id", "type": "TEXT"}]
        db_session.add(t)
        db_session.commit()
        rule = create_rule(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=t.id,
            name="unique-external-id",
            rule_type="unique",
            config={"column": "external_id"},
        )
        db_session.commit()

        import backend.modules.quality.evaluator as ev_mod

        def _stats(session, datatable, column_name):  # noqa: ARG001
            return ColumnStatistics(
                column_name=column_name,
                data_source="archive",
                row_count=4,
                non_null_count=4,
                null_count=0,
                distinct_non_null_count=2,
                duplicate_non_null_count=2,
                min_value="A",
                max_value="B",
                sample_values=["A", "B"],
                duplicate_value_sample=["A"],
            )

        monkeypatch.setattr(ev_mod, "compute_column_statistics", _stats)

        run = evaluate_rule(db_session, rule)
        db_session.commit()
        assert run.outcome == "fail"
        assert run.metric is not None
        assert run.metric["data_source"] == "archive"
        assert run.metric["duplicate_value_sample"] == ["A"]
        assert "duplicate non-null values" in (run.message or "")

    def test_missing_column_config_errors(self, db_session: Session, project: Project) -> None:
        t = _table(db_session, project)
        rule = create_rule(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=t.id,
            name="unique-missing",
            rule_type="unique",
            config={},
        )
        db_session.commit()

        run = evaluate_rule(db_session, rule)
        db_session.commit()
        assert run.outcome == "error"
        assert "config.column" in (run.message or "")

    def test_wrong_kind_errors(self, db_session: Session, project: Project) -> None:
        doc = _doc(db_session, project)
        rule = create_rule(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=doc.id,
            name="unique-wrong-kind",
            rule_type="unique",
            config={"column": "title"},
        )
        db_session.commit()

        run = evaluate_rule(db_session, rule)
        db_session.commit()
        assert run.outcome == "error"
        assert "only applies to datatables" in (run.message or "")


class TestRangeHandler:
    def _table_with_column(self, column: str, column_type: str) -> DataTable:
        table = DataTable(
            id=uuid.uuid4(),
            project_id=uuid.uuid4(),
            display_name="range-table",
            pg_table_name=f"t_{uuid.uuid4().hex[:6]}",
            columns=[{"name": column, "type": column_type}],
            row_count=3,
        )
        return table

    def _rule(
        self, *, config: dict, asset_kind: AssetKind = AssetKind.DATATABLE
    ) -> DataQualityRule:
        return create_rule_model(asset_kind=asset_kind, rule_type="range", config=config)

    def test_pass_when_numeric_column_stays_inside_bounds(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        table = self._table_with_column("score", "DOUBLE PRECISION")
        rule = self._rule(config={"column": "score", "min": 0, "max": 100})

        import backend.modules.quality.evaluator as ev_mod

        def _stats(session, datatable, column_name):  # noqa: ARG001
            return column_stats(column_name=column_name, min_value=12.5, max_value=88.1)

        monkeypatch.setattr(ev_mod, "compute_column_statistics", _stats)

        result = ev_mod._eval_range(None, rule, table)  # noqa: SLF001

        assert result.outcome == "pass"
        assert result.metric is not None
        assert result.metric["range_family"] == "numeric"
        assert result.metric["observed_min"] == "12.5"
        assert result.metric["allowed_max"] == "100"

    def test_fail_when_date_column_falls_below_min(self, monkeypatch: pytest.MonkeyPatch) -> None:
        table = self._table_with_column("submitted_on", "DATE")
        rule = self._rule(config={"column": "submitted_on", "min": "2024-01-01"})

        import backend.modules.quality.evaluator as ev_mod

        def _stats(session, datatable, column_name):  # noqa: ARG001
            return column_stats(
                column_name=column_name,
                data_source="archive",
                min_value="2023-12-31",
                max_value="2024-02-01",
            )

        monkeypatch.setattr(ev_mod, "compute_column_statistics", _stats)

        result = ev_mod._eval_range(None, rule, table)  # noqa: SLF001

        assert result.outcome == "fail"
        assert result.metric is not None
        assert result.metric["range_family"] == "date"
        assert "below config.min" in (result.message or "")

    def test_fail_when_timestamp_column_exceeds_max(self, monkeypatch: pytest.MonkeyPatch) -> None:
        table = self._table_with_column("finished_at", "TIMESTAMP")
        rule = self._rule(config={"column": "finished_at", "max": "2024-01-01T00:00:00Z"})

        import backend.modules.quality.evaluator as ev_mod

        def _stats(session, datatable, column_name):  # noqa: ARG001
            return column_stats(
                column_name=column_name,
                min_value="2023-12-31T23:00:00",
                max_value="2024-01-01T00:00:01",
            )

        monkeypatch.setattr(ev_mod, "compute_column_statistics", _stats)

        result = ev_mod._eval_range(None, rule, table)  # noqa: SLF001

        assert result.outcome == "fail"
        assert result.metric is not None
        assert result.metric["range_family"] == "timestamp"
        assert "above config.max" in (result.message or "")

    def test_missing_range_bounds_error(self) -> None:
        table = self._table_with_column("score", "INTEGER")
        rule = self._rule(config={"column": "score"})

        import backend.modules.quality.evaluator as ev_mod

        result = ev_mod._eval_range(None, rule, table)  # noqa: SLF001

        assert result.outcome == "error"
        assert "config.min or config.max" in (result.message or "")

    def test_text_column_errors(self) -> None:
        table = self._table_with_column("status", "TEXT")
        rule = self._rule(config={"column": "status", "min": "A", "max": "Z"})

        import backend.modules.quality.evaluator as ev_mod

        result = ev_mod._eval_range(None, rule, table)  # noqa: SLF001

        assert result.outcome == "error"
        assert "numeric, date, and timestamp" in (result.message or "")

    def test_wrong_kind_errors(self) -> None:
        rule = self._rule(
            asset_kind=AssetKind.DOCUMENT,
            config={"column": "updated_at", "min": "2024-01-01T00:00:00"},
        )

        import backend.modules.quality.evaluator as ev_mod

        result = ev_mod._eval_range(None, rule, object())  # noqa: SLF001

        assert result.outcome == "error"
        assert "only applies to datatables" in (result.message or "")


class TestRegexHandler:
    def _table_with_column(self, column: str, column_type: str) -> DataTable:
        return DataTable(
            id=uuid.uuid4(),
            project_id=uuid.uuid4(),
            display_name="regex-table",
            pg_table_name=f"t_{uuid.uuid4().hex[:6]}",
            columns=[{"name": column, "type": column_type}],
            row_count=3,
        )

    def _rule(
        self, *, config: dict, asset_kind: AssetKind = AssetKind.DATATABLE
    ) -> DataQualityRule:
        return create_rule_model(asset_kind=asset_kind, rule_type="regex", config=config)

    def test_pass_when_sampled_values_match_pattern(self, monkeypatch: pytest.MonkeyPatch) -> None:
        table = self._table_with_column("email", "TEXT")
        rule = self._rule(config={"column": "email", "pattern": r"[^@]+@[^@]+\.[^@]+"})

        import backend.modules.quality.evaluator as ev_mod

        def _stats(session, datatable, column_name):  # noqa: ARG001
            return column_stats(
                column_name=column_name,
                sample_values=["a@example.com", "b@example.org"],
            )

        monkeypatch.setattr(ev_mod, "compute_column_statistics", _stats)

        result = ev_mod._eval_regex(None, rule, table)  # noqa: SLF001

        assert result.outcome == "pass"
        assert result.metric is not None
        assert result.metric["sample_count"] == 2
        assert result.metric["violation_sample"] == []

    def test_fail_when_sampled_values_do_not_match_pattern(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        table = self._table_with_column("email", "VARCHAR")
        rule = self._rule(config={"column": "email", "pattern": r"[^@]+@[^@]+\.[^@]+"})

        import backend.modules.quality.evaluator as ev_mod

        def _stats(session, datatable, column_name):  # noqa: ARG001
            return column_stats(
                column_name=column_name,
                data_source="archive",
                sample_values=["a@example.com", "not-an-email"],
            )

        monkeypatch.setattr(ev_mod, "compute_column_statistics", _stats)

        result = ev_mod._eval_regex(None, rule, table)  # noqa: SLF001

        assert result.outcome == "fail"
        assert result.metric is not None
        assert result.metric["data_source"] == "archive"
        assert result.metric["violation_sample"] == ["not-an-email"]
        assert "sampled values" in (result.message or "")

    def test_missing_column_config_errors(self) -> None:
        table = self._table_with_column("email", "TEXT")
        rule = self._rule(config={"pattern": r".+"})

        import backend.modules.quality.evaluator as ev_mod

        result = ev_mod._eval_regex(None, rule, table)  # noqa: SLF001

        assert result.outcome == "error"
        assert "config.column" in (result.message or "")

    def test_invalid_pattern_errors(self) -> None:
        table = self._table_with_column("email", "TEXT")
        rule = self._rule(config={"column": "email", "pattern": "["})

        import backend.modules.quality.evaluator as ev_mod

        result = ev_mod._eval_regex(None, rule, table)  # noqa: SLF001

        assert result.outcome == "error"
        assert "pattern is invalid" in (result.message or "")

    def test_nested_quantifier_pattern_errors(self) -> None:
        table = self._table_with_column("email", "TEXT")
        rule = self._rule(config={"column": "email", "pattern": r"(a+)+"})

        import backend.modules.quality.evaluator as ev_mod

        result = ev_mod._eval_regex(None, rule, table)  # noqa: SLF001

        assert result.outcome == "error"
        assert "nested quantifiers" in (result.message or "")

    def test_non_text_column_errors(self) -> None:
        table = self._table_with_column("score", "INTEGER")
        rule = self._rule(config={"column": "score", "pattern": r"\d+"})

        import backend.modules.quality.evaluator as ev_mod

        result = ev_mod._eval_regex(None, rule, table)  # noqa: SLF001

        assert result.outcome == "error"
        assert "text-like columns" in (result.message or "")

    def test_wrong_kind_errors(self) -> None:
        rule = self._rule(
            asset_kind=AssetKind.DOCUMENT,
            config={"column": "title", "pattern": r".+"},
        )

        import backend.modules.quality.evaluator as ev_mod

        result = ev_mod._eval_regex(None, rule, object())  # noqa: SLF001

        assert result.outcome == "error"
        assert "only applies to datatables" in (result.message or "")
