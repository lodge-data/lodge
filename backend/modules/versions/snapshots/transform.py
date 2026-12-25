"""Transform version snapshots.

Snapshots a :class:`Transform`'s authored content, scheduling
config, derived output pointer, and transform-test summaries into
the polymorphic ``asset_versions`` table.
Pairs with the editor endpoint to give every change an automatic
version row + a restore-from-version path.

What lands in the snapshot:

- ``display_name``, ``description``: human-readable identity
  fields. Restore reverts these.
- ``kind``: the executor type (sql / python).
  Restoring a sql version onto a row that's now python would
  flip the kind back; the restore endpoint applies this as-is.
- ``operation_kind`` / ``operation_config``: the semantic transform
  type and its UI/runtime options. This keeps geocoding, enrichment,
  and network mapping inside the same Transform model.
- ``source_code``: the body. The most-restored field — operators
  use version history to undo a bad SQL edit.
- ``inputs``: the declared upstream pointers. Restoring brings
  back the prior input declarations + the lineage emit will
  re-emit edges accordingly on next run.
- ``schedule_cron``, ``auto_rerun_on_upstream``: scheduling
  config. Reverting schedule changes via restore is
  the cheapest "stop the runaway scheduler" affordance.
- ``output``: derived output kind/id for version diffs only.
  Restore intentionally ignores it; the next successful run
  stamps the live pointer.
- ``tests``: transform-test names, descriptions, fixture slot
  names, expected row counts, and last outcome. Fixture rows,
  expected rows, actual rows, and errors are intentionally
  excluded so diffs show test contract changes without leaking
  sample data into the version diff surface.

What does NOT land in the snapshot:

- ``last_run_at``: scheduler state, not authored content.
- ``version`` (the optimistic-concurrency counter): always the
  CURRENT row's value, never a restored one.
- ``created_by`` / ``created_at``: row identity, immutable.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any, Optional

from sqlmodel import Session, col, select

from backend.models.assets.versions import AssetVersion
from backend.models.transforms import Transform
from backend.models.transforms.tests import TransformTest
from backend.modules.assets import AssetKind
from backend.modules.versions.core.service import create_version
from backend.modules.versions.snapshots.locking import locked_snapshot_source


class TransformSnapshotError(Exception):
    """Raised when ``snapshot_transform`` cannot proceed."""


def _snapshot_transform_test(test: TransformTest) -> dict[str, Any]:
    """Project a transform test into a diff-safe contract summary."""
    return {
        "name": test.name,
        "description": test.description,
        "fixture_inputs": sorted((test.fixture_inputs or {}).keys()),
        "expected_row_count": len(test.expected_output or []),
        "last_outcome": test.last_outcome,
    }


def build_transform_snapshot(
    transform: Transform,
    *,
    tests: Sequence[TransformTest] = (),
) -> dict[str, Any]:
    """Pure projection of a Transform row into the JSONB
    snapshot shape. No DB calls — the caller passes the loaded
    model instance.

    Returns a stable shape so future ``diff_snapshots`` reads
    can compare versions without a per-PR migration."""
    return {
        "display_name": transform.display_name,
        "description": transform.description,
        "kind": transform.kind,
        "operation_kind": transform.operation_kind,
        "operation_config": dict(transform.operation_config or {}),
        "source_code": transform.source_code,
        "inputs": list(transform.inputs or []),
        "output": {
            "asset_kind": transform.output_asset_kind,
            "asset_id": str(transform.output_asset_id) if transform.output_asset_id else None,
        },
        "schedule_cron": transform.schedule_cron,
        "auto_rerun_on_upstream": bool(transform.auto_rerun_on_upstream),
        "tests": [_snapshot_transform_test(test) for test in sorted(tests, key=lambda t: t.name)],
    }


def snapshot_transform(
    session: Session,
    transform_id: uuid.UUID,
    *,
    label: Optional[str] = None,
    actor_id: Optional[uuid.UUID] = None,
) -> AssetVersion:
    """Persist a snapshot of the transform. Caller owns the
    outer transaction; this function flushes but does not commit.
    """
    transform = locked_snapshot_source(session, Transform, transform_id, AssetKind.TRANSFORM)
    if transform is None:
        raise TransformSnapshotError(f"Transform {transform_id} not found")
    tests = list(
        session.exec(
            select(TransformTest)
            .where(col(TransformTest.transform_id) == transform_id)
            .order_by(col(TransformTest.name))
        )
    )
    snapshot = build_transform_snapshot(transform, tests=tests)
    return create_version(
        session,
        AssetKind.TRANSFORM,
        transform_id,
        snapshot,
        label=label,
        actor_id=actor_id,
    )


__all__ = [
    "TransformSnapshotError",
    "build_transform_snapshot",
    "snapshot_transform",
]
