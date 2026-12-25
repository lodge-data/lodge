"""The health upsert's conflict target must be the real constraint.

Two defects shipped together here and the second hid behind the first.

``record_health`` built its row without ``project_branch_id``. An embedded
``pg_insert(...).values(...)`` compiles the row into the statement, so the
ambient branch hook cannot stamp it on the way past and the DML guard refuses
an insert that names no branch. Every health write raised
BranchScopeViolation. The scheduled task swallows that per asset and keeps
going, so a run over many assets turned into many minutes of logged failures inside
the scheduler's single shared tick, and no connector dispatched for the whole
of it. A feed going stale is a long way from a health metric, which is why
this one took a while to find.

``_DEDUP_KEYS`` also listed four columns while the constraint has five. ON
CONFLICT resolves its target by matching an index, so a shorter list does not
dedup more loosely, it fails to name the constraint at all.
"""

from sqlalchemy import UniqueConstraint

from backend.models.assets.health import AssetHealth
from backend.modules.health.service import _DEDUP_KEYS


def _unique_constraint_columns(model, name: str) -> list[str]:
    for arg in model.__table_args__:
        if isinstance(arg, UniqueConstraint) and arg.name == name:
            return sorted(column.name for column in arg.columns)
    raise AssertionError(f"{name} is not declared on {model.__tablename__}")


def test_dedup_keys_match_the_unique_constraint_exactly():
    declared = _unique_constraint_columns(AssetHealth, "uq_asset_health_asset_metric")
    assert sorted(_DEDUP_KEYS) == declared


def test_the_branch_column_is_part_of_the_conflict_target():
    # Named on its own because this is the column whose absence broke the
    # write, and a future edit that drops it should fail loudly here.
    assert "project_branch_id" in _DEDUP_KEYS


def test_the_model_still_carries_a_branch_column():
    assert hasattr(AssetHealth, "project_branch_id")
