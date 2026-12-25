"""Data quality rules + runs.

The :class:`DataQualityRule` table holds the canonical rule set.
The evaluator iterates enabled rules and writes outcomes to
``quality_runs``. This module exposes the read/write helpers
shared between admin CRUD endpoints, the evaluator, and the
dashboard.
"""

# ruff: noqa: I001

from backend.modules.quality.column_stats import (
    DEFAULT_SAMPLE_LIMIT,
    ColumnDataSource,
    ColumnStatistics,
    ColumnStatsError,
    ReferentialIntegrityStatistics,
    compute_column_statistics,
    compute_referential_integrity_statistics,
)
from backend.modules.quality.status import (
    QualityStatus,
    failing_required_quality_rules,
    normalize_quality_statuses,
    quality_status_for_assets,
)
from backend.modules.quality.rules import (
    RULE_TYPES,
    ValidRuleType,
    create_rule,
    delete_rule,
    list_due_rules_for_tenant,
    list_rules_for_asset,
    list_rules_for_tenant,
    update_rule,
)
from backend.modules.quality.runs import (
    VALID_OUTCOMES,
    InvalidOutcomeError,
    Outcome,
    latest_run_per_rule,
    outcome_counts,
    record_quality_run,
    runs_for_asset,
    runs_for_rule,
)
from backend.modules.quality.evaluator import (
    HANDLERS,
    EvaluationResult,
    evaluate_rule,
)

__all__ = [
    "ColumnDataSource",
    "ColumnStatistics",
    "ColumnStatsError",
    "DEFAULT_SAMPLE_LIMIT",
    "HANDLERS",
    "ReferentialIntegrityStatistics",
    "RULE_TYPES",
    "VALID_OUTCOMES",
    "EvaluationResult",
    "InvalidOutcomeError",
    "Outcome",
    "QualityStatus",
    "ValidRuleType",
    "compute_column_statistics",
    "compute_referential_integrity_statistics",
    "create_rule",
    "delete_rule",
    "evaluate_rule",
    "failing_required_quality_rules",
    "latest_run_per_rule",
    "list_due_rules_for_tenant",
    "list_rules_for_asset",
    "list_rules_for_tenant",
    "normalize_quality_statuses",
    "outcome_counts",
    "quality_status_for_assets",
    "record_quality_run",
    "runs_for_asset",
    "runs_for_rule",
    "update_rule",
]
