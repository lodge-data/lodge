"""Copy-on-write edits of every non-graph kind land in their Main rows.

``build_cow_kinds_fixture`` edits one Main row of every kind the merge promotes
per change. A golden pins (``LODGE_UPDATE_MAIN_STATE_GOLDEN=1`` records) the
Main-visible state per datatable storage format. A merge that fails after
promoting every kind must leave Main, the branch and the datatable's storage
exactly as before.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import uuid
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.config import settings
from backend.core.project_branches.merge_classes import LAYERED_TABLES, RELABEL_AT_MERGE_TABLES
from backend.core.tables.duckdb import read_datatable_arrow
from backend.core.tables.iceberg import table_identifier
from backend.core.tables.iceberg.catalog_pointers import catalog_pointer
from backend.core.tables.ingestion.core import INTERNAL_ROW_ID_COLUMN
from backend.core.tables.transactions import commit_append
from backend.models.access.users import User
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.project_branches import merge_layered_flip
from backend.modules.project_branches.adoption_triggers import install_adoption_triggers
from backend.modules.project_branches.branch_resource_integrity import NAMED_MODELS
from backend.modules.project_branches.foreign_target_triggers import (
    install_foreign_target_triggers,
)
from backend.modules.project_branches.merge_run_results import fail_branch_run
from backend.tests.support.branch_worker import branch_worker_scope
from backend.tests.support.isolated_reader_fixtures import (
    db_session as db_session,
)
from backend.tests.support.isolated_reader_fixtures import (
    engine as engine,
)
from backend.tests.support.isolated_reader_fixtures import (
    owner_engine as owner_engine,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_template as reader_database_template,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_url as reader_database_url,
)
from backend.tests.support.layered_merge_cow_kinds import (
    BRANCH_ROWS,
    EDITS,
    MAIN_ROWS,
    OWN_FORK,
    build_cow_kinds_fixture,
)
from backend.tests.support.layered_merge_fixture import claim_merge, run_merge
from backend.tests.support.layered_merge_rows import LayeredMergeFixture
from backend.tests.support.main_visible_state import GENERATED, main_visible_state
from backend.tests.support.owner_privileges import schema_owner

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin", "app")]

GOLDENS = Path(__file__).parents[2] / "support" / "golden"
_HEX = re.compile(r"(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f])")
_BRANCH_ROWS = "project_branch_id IN (SELECT id FROM project_branches WHERE project_id = :project)"
_SHA256 = re.compile(r"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])")


@pytest.fixture(params=["native", "iceberg"])
def storage(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(settings, "iceberg_enabled", request.param == "iceberg")
    monkeypatch.setattr(settings, "new_table_storage_format", request.param)
    # Each test has its own database, so its catalog is its own too.
    monkeypatch.setattr("backend.core.tables.iceberg.catalog._cached_catalog", None)
    # Iceberg file IO meters and gauges storage on sessions of its own; the test
    # session factory hands out the test session, which they would commit.
    for name in ("resource_operation", "storage_capacity", "storage_release"):
        monkeypatch.setattr(
            f"backend.core.tables.iceberg.metered_fileio.{name}",
            lambda *_args, **_kwargs: contextlib.nullcontext(),
        )
    return str(request.param)


@pytest.fixture
def triggers(db_session: Session) -> None:
    with schema_owner(db_session):
        install_foreign_target_triggers(db_session)
    with schema_owner(db_session):
        install_adoption_triggers(db_session)


def _state(session: Session, fixture: LayeredMergeFixture) -> dict[str, Any]:
    """Main-visible state with Iceberg identities (hex ids, snapshot ids) named too."""

    project, labels = fixture.project, fixture.labels
    by_hex = {key.hex: name for key, name in labels.items() if isinstance(key, uuid.UUID)}
    state = main_visible_state(
        session, project_id=project.id, tenant_id=project.tenant_id, labels=labels
    )
    raw = _HEX.sub(lambda match: by_hex.get(match.group(0), GENERATED), json.dumps(state))
    # Physical names embed the project id's first eight hex digits.
    raw = raw.replace(f"data_{project.id.hex[:8]}_", "data_<project>_")
    raw = raw.replace(f"_{fixture.branch.id.hex[:12]}", "_<branch>")
    # Change fingerprints hash generated ids.
    raw = _SHA256.sub("<sha256>", raw)
    canonical = json.loads(raw)
    for row in canonical.get("connector_configs", []):
        row["credentials_encrypted"] = "<encrypted>"
    for row in canonical.get("data_table_transactions", []):
        if row.get("iceberg_snapshot_id") is not None:
            row["iceberg_snapshot_id"] = "<snapshot>"
    return canonical


def _rows(session: Session, table: DataTable) -> list[tuple[str, int]]:
    frame = read_datatable_arrow(session, table).to_pandas()
    return sorted(zip(frame["team"], frame["height"].astype(int), strict=True))


def _expected(frame: pd.DataFrame) -> list[tuple[str, int]]:
    return sorted(zip(frame["team"], frame["height"].astype(int), strict=True))


def test_the_fixture_edits_every_non_graph_kind() -> None:
    assert set(EDITS) | OWN_FORK == set(NAMED_MODELS) - {"entity", "relationship"}


def test_copy_on_write_edits_of_every_kind_merge_into_main(
    db_session: Session,
    project: Project,
    admin_user: User,
    triggers: None,
    storage: str,
) -> None:
    fixture, main = build_cow_kinds_fixture(db_session, project, admin_user.id)
    table_name, working_name = main["pg_table_names"]
    with branch_worker_scope(db_session):
        run_merge(db_session, fixture)

    for kind, (column, value) in EDITS.items():
        row = db_session.get(type(main[kind]), main[kind].id)
        assert getattr(row, column) == value, kind
        assert row.project_branch_id is None, kind
        if kind in {"file", "document"}:
            assert row.extra_metadata == {"source": "main"}, kind
    table = db_session.get(DataTable, main["datatable"].id)
    assert (table.pg_table_name, table.project_branch_id) == (table_name, None)
    assert table.pg_table_name != working_name
    assert _rows(db_session, table) == _expected(BRANCH_ROWS)
    state = _state(db_session, fixture)
    functions = {row["name"] for row in state["functions"]}
    assert functions == {"score", "rank"}, "the workflow's branch function did not merge"

    path = GOLDENS / f"layered_merge_cow_kinds_{storage}.json"
    if os.environ.get("LODGE_UPDATE_MAIN_STATE_GOLDEN") == "1":
        path.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n")
    golden = json.loads(path.read_text())
    for name in sorted(set(golden) | set(state)):
        assert state.get(name) == golden.get(name), name


def _project_rows(session: Session, project: Project) -> dict[str, list[str]]:
    """Every row of the project in the merge's tables and the ledger, raw."""

    rows: dict[str, list[str]] = {}
    for table in sorted({*LAYERED_TABLES, *RELABEL_AT_MERGE_TABLES, "project_branch_changes"}):
        columns = set(
            session.execute(
                text("SELECT column_name FROM information_schema.columns WHERE table_name = :t"),
                {"t": table},
            ).scalars()
        )
        if "project_id" in columns:
            scope = "project_id = :project"
        elif "tenant_id" in columns:
            scope = "tenant_id = :tenant"
        else:
            scope = _BRANCH_ROWS
        rows[table] = sorted(
            json.dumps(dict(row._mapping), default=str, sort_keys=True)
            for row in session.execute(
                text(f"SELECT * FROM {table} WHERE {scope}"),
                {"project": project.id, "tenant": project.tenant_id},
            )
        )
    return rows


class _Failed(Exception):
    pass


def _fail(*_args: Any, **_kwargs: Any) -> Any:
    raise _Failed("the merge failed after promoting every kind")


def test_a_merge_failing_after_every_promotion_leaves_everything_as_before(
    db_session: Session,
    project: Project,
    admin_user: User,
    triggers: None,
    storage: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Including Main's Iceberg table, which the promotion commits to outside the transaction."""

    fixture, main = build_cow_kinds_fixture(db_session, project, admin_user.id)
    table = main["datatable"]
    identifier = table_identifier(project.id, table.id, tenant_id=project.tenant_id)
    before_pointer = catalog_pointer(*identifier) if storage == "iceberg" else None
    before_rows = _project_rows(db_session, project)
    before_state = _state(db_session, fixture)
    monkeypatch.setattr(merge_layered_flip, "_delete_tombstoned", _fail)
    run = claim_merge(db_session, fixture)
    with pytest.raises(_Failed), branch_worker_scope(db_session):
        run_merge(db_session, fixture, run=run)
    db_session.rollback()
    fail_branch_run(db_session, run=run, lease_token=run.lease_token, message="failed")
    db_session.expire_all()

    assert db_session.get(ProjectBranch, fixture.branch.id).status == "active"
    after_state = _state(db_session, fixture)
    for name in sorted(set(before_state) | set(after_state)):
        assert after_state.get(name) == before_state.get(name), name
    after_rows = _project_rows(db_session, project)
    for name in before_rows:
        assert after_rows[name] == before_rows[name], name
    table = db_session.get(DataTable, table.id)
    assert _rows(db_session, table) == _expected(MAIN_ROWS)
    if storage == "iceberg":
        assert catalog_pointer(*identifier) == before_pointer
    # A later write on Main builds on Main's rows, not on the failed merge's.
    added = pd.DataFrame({"team": ["d"], "height": [80], INTERNAL_ROW_ID_COLUMN: ["row-d"]})
    commit_append(
        db_session,
        datatable_id=table.id,
        df=added,
        schema_snapshot=table.columns,
        idempotency_key="after-failed-merge",
    )
    db_session.commit()
    table = db_session.get(DataTable, table.id)
    assert _rows(db_session, table) == _expected(pd.concat([MAIN_ROWS, added]))
