"""Argument parsing for the committed ontology E2E scale harness CLI."""

from __future__ import annotations

import argparse
import uuid

from backend.modules.ontology.e2e_scale.maintenance import (
    DEFAULT_AUDIT_STORAGE_MAINTENANCE_MIN_ROWS,
)


def _parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    project_group = parser.add_mutually_exclusive_group(required=True)
    project_group.add_argument("--project-id", type=uuid.UUID)
    project_group.add_argument(
        "--create-project",
        action="store_true",
        help="Create a disposable harness owner and project before running.",
    )
    parser.add_argument("--batch-tag", default=None)
    parser.add_argument("--author-groups", type=int, default=1_000)
    parser.add_argument("--author-duplicates", type=int, default=3)
    parser.add_argument("--publication-groups", type=int, default=1_000)
    parser.add_argument("--publication-duplicates", type=int, default=2)
    parser.add_argument("--institution-groups", type=int, default=100)
    parser.add_argument("--institution-duplicates", type=int, default=2)
    parser.add_argument("--relationships", type=int, default=5_000)
    parser.add_argument("--derived-mentions", type=int, default=1_000)
    parser.add_argument("--same-name-author-groups", type=int, default=50)
    parser.add_argument(
        "--pseudonym-author-groups",
        type=int,
        default=0,
        help=(
            "Author groups whose duplicate variants carry fully disjoint names and "
            "share only a hard identifier; the fidelity gate requires every such "
            "group to merge to one canonical entity. Requires --author-duplicates "
            "of at most 5."
        ),
    )
    parser.add_argument("--publication-conflict-groups", type=int, default=0)
    parser.add_argument("--semantic-fact-lift-rows", type=int, default=0)
    parser.add_argument("--document-hard-id-groups", type=int, default=0)
    parser.add_argument("--document-ambiguous-groups", type=int, default=0)
    parser.add_argument("--document-duplicates", type=int, default=2)
    parser.add_argument("--document-mentions-per-doc", type=int, default=2)
    parser.add_argument("--document-relationships", type=int, default=0)
    parser.add_argument("--probabilistic-groups", type=int, default=0)
    parser.add_argument("--probabilistic-duplicates", type=int, default=2)
    parser.add_argument("--probabilistic-review-groups", type=int, default=0)
    parser.add_argument(
        "--probabilistic-pseudonym-groups",
        type=int,
        default=0,
        help=(
            "Probabilistic groups whose variants share only a weak identifier and "
            "carry fully disjoint names; the fidelity gate requires these groups "
            "to stay unmerged under name-based scoring. Requires "
            "--probabilistic-duplicates of at most 5."
        ),
    )
    parser.add_argument(
        "--asset-boundary-person-groups",
        type=int,
        default=0,
        help=(
            "Duplicate person groups projected through the REAL tabular asset "
            "path (DataTable -> mapping -> materialization) instead of fixture "
            "SQL; resolution must merge every group."
        ),
    )
    parser.add_argument("--asset-boundary-person-duplicates", type=int, default=2)
    parser.add_argument(
        "--asset-boundary-pseudonym-groups",
        type=int,
        default=0,
        help=(
            "Leading asset-boundary person groups whose variants carry fully "
            "disjoint names. Requires --asset-boundary-person-duplicates of at "
            "most 5."
        ),
    )
    parser.add_argument("--sample-size", type=int, default=5)
    parser.add_argument("--audit-limit", type=int, default=25)
    parser.add_argument("--statement-timeout-ms", type=int, default=3_600_000)
    parser.add_argument("--min-free-disk-mib", type=float, default=None)
    parser.add_argument("--max-database-mib", type=float, default=None)
    parser.add_argument("--max-table-mib", action="append", default=[], metavar="TABLE=MIB")
    parser.add_argument(
        "--max-table-bytes-per-row",
        action="append",
        default=[],
        metavar="TABLE=BYTES",
    )
    parser.add_argument(
        "--max-table-index-to-heap-ratio",
        action="append",
        default=[],
        metavar="TABLE=RATIO",
    )
    parser.add_argument(
        "--max-table-estimated-dead-row-ratio",
        action="append",
        default=[],
        metavar="TABLE=RATIO",
    )
    parser.add_argument("--max-stage-seconds", action="append", default=[], metavar="STAGE=SECONDS")
    parser.add_argument(
        "--max-fixture-sql-stage-seconds",
        action="append",
        default=[],
        metavar="SQL_STAGE=SECONDS",
        help=(
            "Fail the scale gate when a generated fixture SQL substage exceeds "
            "the supplied runtime budget."
        ),
    )
    parser.add_argument(
        "--max-audit-stage-seconds",
        action="append",
        default=[],
        metavar="STAGE=SECONDS",
    )
    parser.add_argument(
        "--max-resolution-stage-seconds",
        action="append",
        default=[],
        metavar="ENTITY_TYPE.STAGE=SECONDS",
    )
    parser.add_argument(
        "--max-projection-stage-seconds",
        action="append",
        default=[],
        metavar="STAGE=SECONDS",
    )
    parser.add_argument(
        "--max-semantic-materialization-stage-seconds",
        action="append",
        default=[],
        metavar="LANE.STAGE=SECONDS",
    )
    parser.add_argument(
        "--min-semantic-edge-materialization-ratio",
        type=_ratio_floor_arg,
        default=None,
    )
    parser.add_argument(
        "--min-semantic-evidence-coverage-ratio",
        type=_ratio_floor_arg,
        default=None,
    )
    parser.add_argument(
        "--document-claim-gap-severity",
        choices=("info", "warning", "error"),
        default="info",
        help=(
            "Severity for document-origin entity-unique claim gaps in the "
            "identity accuracy audit. Use error for unstructured-corpus "
            "production-readiness gates."
        ),
    )
    parser.add_argument("--rollback", action="store_true")
    parser.add_argument(
        "--skip-rollback-storage-maintenance",
        action="store_true",
        help=(
            "Do not run post-rollback VACUUM/REINDEX cleanup. Large rollback "
            "stress runs can leave PostgreSQL table and index bloat even though "
            "fixture rows are not committed."
        ),
    )
    parser.add_argument("--keep-failed", action="store_true")
    parser.add_argument(
        "--audit-storage-maintenance-min-rows",
        type=_non_negative_int_arg,
        default=DEFAULT_AUDIT_STORAGE_MAINTENANCE_MIN_ROWS,
        help=(
            "Run pre-audit ANALYZE for committed harness runs only when the "
            "fixture row estimate is at least this value. Use 0 to force it."
        ),
    )
    parser.add_argument(
        "--vacuum-before-storage-footprint",
        action="store_true",
        help=(
            "Run VACUUM (ANALYZE) on ontology scale tables after committed "
            "audit stages and before collecting storage footprint metrics."
        ),
    )
    parser.add_argument(
        "--progress-jsonl",
        action="store_true",
        help="Emit machine-readable stage progress JSON lines to stderr.",
    )
    parser.add_argument("--json", action="store_true")
    return parser.parse_args(argv)


def _parse_budget_args(values: list[str]) -> dict[str, float]:
    budgets: dict[str, float] = {}
    for value in values:
        table_name, separator, raw_budget = value.partition("=")
        if not separator or not table_name or not raw_budget:
            raise SystemExit(f"invalid budget {value!r}; expected TABLE=NUMBER")
        try:
            budget = float(raw_budget)
        except ValueError as exc:
            raise SystemExit(f"invalid numeric budget {value!r}") from exc
        if budget < 0:
            raise SystemExit(f"invalid negative budget {value!r}")
        budgets[table_name] = budget
    return budgets


def _parse_ratio_budget_args(values: list[str]) -> dict[str, float]:
    budgets = _parse_budget_args(values)
    for table_name, ratio in budgets.items():
        if ratio > 1:
            raise SystemExit(
                f"invalid ratio budget {table_name}={ratio:g}; expected a number between 0 and 1"
            )
    return budgets


def _non_negative_int_arg(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected a non-negative integer") from exc
    if parsed < 0:
        raise argparse.ArgumentTypeError("expected a non-negative integer")
    return parsed


def _ratio_floor_arg(value: str) -> float:
    try:
        ratio = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected a number between 0 and 1") from exc
    if ratio < 0 or ratio > 1:
        raise argparse.ArgumentTypeError("expected a number between 0 and 1")
    return ratio
