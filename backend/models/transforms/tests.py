"""Transform test fixtures.

A :class:`TransformTest` is a named test attached to a
:class:`Transform`. It carries:

- ``fixture_inputs``: a dict ``{input_name: [{...row}, ...]}``.
  At run time, each slot's row array is materialized as a
  pandas DataFrame and passed to the executor in place of the
  production DataTable read. Operators write tests against
  fixture data so a transform's behavior can be pinned without
  touching live project tables.
- ``expected_output``: the row array the transform's output
  must equal (order-independent) for the test to pass.

The test runner uses the same sandbox as production (subprocess
+ RLIMIT + unshare --net) so a green test
reflects the actual execution path real data will hit, not a
stripped-down test-only mode.

What's intentionally NOT modeled here:

- Run history. The model carries last_outcome / last_run_at /
  last_error so the list endpoint renders status badges
  without re-running. Multi-run history (a la quality_runs)
  is a follow-on if operators ask for it.
- Numeric tolerance / approximate match. Comparison is
  strict-type + order-independent rows for v1. A future flag
  (``compare_mode``) can opt into pandas.testing tolerance
  semantics.
- Cross-transform fixtures. Each test is scoped to one
  transform. Sharing fixtures across transforms is a
  fixtures-library follow-on.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from pydantic import field_validator
from sqlalchemy import CheckConstraint, Column, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel, UniqueConstraint

from backend.core.security.sql_safety import PG_IDENT_RE
from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin

# Per-test caps on fixture + expected size. Each test row is a
# dict that round-trips through JSONB; the runner builds a
# pandas DataFrame from each input slot. Without a cap, an
# accidentally-pasted 1M-row fixture would peak the API
# server's memory at write time AND the runner's memory at
# every test run.
MAX_FIXTURE_ROWS = 10_000
MAX_EXPECTED_ROWS = 10_000

# Cap on the number of input slots per test. The per-slot row
# cap above bounds rows-per-slot; without a slot cap, an
# operator could ship 10_000 slots × 10_000 rows in one POST
# and peak the API-server memory in the staging path (each
# slot is materialized as a pandas DataFrame BEFORE the
# subprocess sandbox applies). 50 slots is generous (real
# transforms rarely exceed 5 input DataTables) and keeps peak
# staging memory bounded.
MAX_FIXTURE_SLOTS = 50


class TransformTest(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """One named fixture-based test attached to a transform."""

    __tablename__ = "transform_tests"
    __table_args__ = (
        UniqueConstraint(
            "tenant_id",
            "transform_id",
            "name",
            "project_branch_id",
            name="uq_transform_test_name",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "last_outcome IN ('pass', 'fail', 'error') OR last_outcome IS NULL",
            name="ck_transform_test_outcome",
        ),
    )

    transform_id: uuid.UUID = Field(
        foreign_key="transforms.id",
        index=True,
        ondelete="CASCADE",
        sa_column_kwargs={"nullable": False},
    )
    name: str = Field(max_length=256)
    description: Optional[str] = Field(default=None, sa_column=Column(Text))
    fixture_inputs: dict[str, list[dict[str, Any]]] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    expected_output: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    # Last-run snapshot — not a substitute for full run history,
    # just enough state for the list endpoint to render status
    # without re-running every test on every render.
    last_outcome: Optional[str] = Field(default=None, max_length=16)
    last_run_at: Optional[datetime] = Field(default=None)
    last_error: Optional[str] = Field(default=None, sa_column=Column(Text))
    last_actual_output: Optional[list[dict[str, Any]]] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="users.id",
        ondelete="SET NULL",
        index=True,
    )


# ---------------------------------------------------------------------------
# Pydantic schemas
# ---------------------------------------------------------------------------


def _validate_fixture_inputs(
    value: dict[str, list[dict[str, Any]]],
) -> dict[str, list[dict[str, Any]]]:
    if not isinstance(value, dict):
        raise ValueError("fixture_inputs must be a dict mapping input names to row arrays")
    if len(value) > MAX_FIXTURE_SLOTS:
        raise ValueError(f"fixture_inputs has {len(value)} slots; max is {MAX_FIXTURE_SLOTS}")
    for name, rows in value.items():
        if not isinstance(name, str) or not name:
            raise ValueError("each fixture_inputs key must be a non-empty string")
        # Slot names flow into on-disk parquet filenames in the
        # tmpdir. Without an identifier-shape constraint, a key
        # like ``"../source"`` would let the staging path land
        # outside the tmpdir or clobber the runner's source.py.
        # The same regex that gates ``transform.inputs[].name``
        # in production — keeps the surface symmetric.
        if not PG_IDENT_RE.fullmatch(name):
            raise ValueError(
                f"fixture_inputs key {name!r} must match {PG_IDENT_RE.pattern} "
                f"(same shape as transform.inputs[].name)"
            )
        if not isinstance(rows, list):
            raise ValueError(f"fixture_inputs[{name!r}] must be a list of row dicts")
        if len(rows) > MAX_FIXTURE_ROWS:
            raise ValueError(
                f"fixture_inputs[{name!r}] has {len(rows)} rows; max is {MAX_FIXTURE_ROWS}"
            )
        for i, row in enumerate(rows):
            if not isinstance(row, dict):
                raise ValueError(
                    f"fixture_inputs[{name!r}][{i}] must be a dict (row), got {type(row).__name__}"
                )
    return value


def _validate_expected_output(
    value: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise ValueError("expected_output must be a list of row dicts")
    if len(value) > MAX_EXPECTED_ROWS:
        raise ValueError(f"expected_output has {len(value)} rows; max is {MAX_EXPECTED_ROWS}")
    for i, row in enumerate(value):
        if not isinstance(row, dict):
            raise ValueError(f"expected_output[{i}] must be a dict (row), got {type(row).__name__}")
    return value


class TransformTestCreate(SQLModel):
    name: str = Field(min_length=1, max_length=256)
    description: Optional[str] = Field(default=None, max_length=4096)
    fixture_inputs: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
    expected_output: list[dict[str, Any]] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def _normalize_name(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("name must not be empty")
        return trimmed

    @field_validator("description")
    @classmethod
    def _normalize_description(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed or None

    @field_validator("fixture_inputs")
    @classmethod
    def _check_fixture_inputs(
        cls, value: dict[str, list[dict[str, Any]]]
    ) -> dict[str, list[dict[str, Any]]]:
        return _validate_fixture_inputs(value)

    @field_validator("expected_output")
    @classmethod
    def _check_expected_output(cls, value: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return _validate_expected_output(value)


class TransformTestUpdate(SQLModel):
    """PATCH body — every field optional. A field absent from
    the payload is left unchanged; passing ``None`` for
    ``description`` is the explicit "clear" signal."""

    name: Optional[str] = Field(default=None, min_length=1, max_length=256)
    description: Optional[str] = Field(default=None, max_length=4096)
    fixture_inputs: Optional[dict[str, list[dict[str, Any]]]] = None
    expected_output: Optional[list[dict[str, Any]]] = None

    @field_validator("name")
    @classmethod
    def _normalize_name(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("name must not be empty")
        return trimmed

    @field_validator("description")
    @classmethod
    def _normalize_description(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        trimmed = value.strip()
        return trimmed or None

    @field_validator("fixture_inputs")
    @classmethod
    def _check_fixture_inputs(
        cls, value: Optional[dict[str, list[dict[str, Any]]]]
    ) -> Optional[dict[str, list[dict[str, Any]]]]:
        if value is None:
            return None
        return _validate_fixture_inputs(value)

    @field_validator("expected_output")
    @classmethod
    def _check_expected_output(
        cls, value: Optional[list[dict[str, Any]]]
    ) -> Optional[list[dict[str, Any]]]:
        if value is None:
            return None
        return _validate_expected_output(value)


class TransformTestRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    transform_id: uuid.UUID
    name: str
    description: Optional[str]
    fixture_inputs: dict[str, list[dict[str, Any]]]
    expected_output: list[dict[str, Any]]
    last_outcome: Optional[str]
    last_run_at: Optional[datetime]
    last_error: Optional[str]
    last_actual_output: Optional[list[dict[str, Any]]]
    created_by: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime


class TransformTestSummary(SQLModel):
    """List-shape: omits the bulky fixture/expected/actual JSONB
    so a long test list doesn't blow the response. Clients
    fetch full payload via the detail endpoint.

    ``fixture_input_count`` + ``expected_row_count`` are NOT
    ORM-mapped — they're computed at projection time by the API
    handler. Required (no default) so a future caller who
    accidentally builds a Summary via ``model_validate(orm_row)``
    crashes loudly instead of silently shipping ``0`` to the UI.
    """

    model_config = {"from_attributes": True}

    id: uuid.UUID
    transform_id: uuid.UUID
    name: str
    description: Optional[str]
    last_outcome: Optional[str]
    last_run_at: Optional[datetime]
    fixture_input_count: int
    expected_row_count: int


__all__ = [
    "MAX_EXPECTED_ROWS",
    "MAX_FIXTURE_ROWS",
    "MAX_FIXTURE_SLOTS",
    "TransformTest",
    "TransformTestCreate",
    "TransformTestRead",
    "TransformTestSummary",
    "TransformTestUpdate",
]
