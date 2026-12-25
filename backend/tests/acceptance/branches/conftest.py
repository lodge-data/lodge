"""Sacred branch acceptance suite: fixtures, marker and the no-silent-skip rule.

Every test under this directory is marked ``sacred`` and ``integration``. A
sacred test may pass or be a strict xfail naming an open bug; it may never be
skipped. A skip (a missing fixture, an ``importorskip``, a ``pytest.skip`` in a
helper) turns into a failure here, and so does a fixture error under an xfail
mark (pytest would otherwise report it as the expected failure), so the gate
cannot go quiet.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import duckdb
import pyarrow as pa
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend
from backend.tests.acceptance.branches import scenario as fixture_scenario
from backend.tests.acceptance.branches.views import capture, normalized
from backend.tests.integration.operations.test_transaction_changes import ledger  # noqa: F401

_HERE = __file__.rsplit("/", 1)[0]


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    for item in items:
        if str(item.fspath).startswith(_HERE):
            item.add_marker(pytest.mark.sacred)
            item.add_marker(pytest.mark.integration)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[Any]) -> Iterator[None]:
    outcome = yield
    report = outcome.get_result()
    if not str(item.fspath).startswith(_HERE):
        return
    if report.skipped and not hasattr(report, "wasxfail"):
        report.outcome = "failed"
        report.longrepr = (
            f"sacred test {item.nodeid} was skipped ({report.longrepr!r}); "
            "the branch release gate may not skip. Fix the environment or the test."
        )
    elif report.when == "setup" and hasattr(report, "wasxfail") and call.excinfo is not None:
        # An xfail names a product bug the test body shows. A fixture that
        # fails to build the scenario is a broken gate, never an expected bug.
        report.outcome = "failed"
        del report.wasxfail
        report.longrepr = f"sacred fixture failed under an xfail mark: {call.excinfo.exconly()}"


@pytest.fixture
def datatable_rows(monkeypatch: pytest.MonkeyPatch) -> dict[Any, list[dict[str, Any]]]:
    """Answer the time-series DuckDB read from the scenario's rows.

    The compiled SQL (timestamp casts, identity filters, ordering, merged refs)
    runs unchanged in DuckDB over the rows the datatable holds; only the parquet
    download is replaced.
    """

    rows: dict[Any, list[dict[str, Any]]] = {}

    def query(_session: Session, datatable: Any, sql: str, *, params: list[Any], **_: Any):
        columns = [str(column["name"]) for column in datatable.columns or []]
        connection = duckdb.connect()
        try:
            connection.execute(
                "CREATE TABLE dt (" + ", ".join(f'"{name}" VARCHAR' for name in columns) + ")"
            )
            data = rows.get(datatable.id, [])
            if data:
                connection.executemany(
                    "INSERT INTO dt VALUES (" + ", ".join("?" for _ in columns) + ")",
                    [[row.get(name) for name in columns] for row in data],
                )
            cursor = connection.execute(sql, params)
            names = [description[0] for description in cursor.description]
            return SimpleNamespace(rows=[dict(zip(names, row)) for row in cursor.fetchall()])
        finally:
            connection.close()

    @contextmanager
    def mapped_source(
        _session: Any,
        datatable: Any,
        *,
        columns: list[str],
        identity_columns: list[str] | None = None,
        progress=None,
    ):
        data = rows.get(datatable.id, [])
        if identity_columns:
            data = [
                row
                for _, row in sorted(
                    enumerate(data),
                    key=lambda indexed: (
                        tuple(
                            (indexed[1].get(name) is None, indexed[1].get(name) or "")
                            for name in identity_columns
                        ),
                        indexed[0],
                    ),
                )
            ]
        yield pa.table(
            {name: pa.array([row.get(name) for row in data], pa.string()) for name in columns}
        )

    monkeypatch.setattr("backend.modules.ontology.timeseries.query.query_datatable", query)
    for module in ("cache_source", "cache_normalized"):
        monkeypatch.setattr(
            f"backend.modules.ontology.timeseries.{module}.mapped_source", mapped_source
        )
    return rows


@pytest.fixture
def main_state(
    db_session: Session,
    project: Project,
    ledger,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    datatable_rows: dict[Any, list[dict[str, Any]]],
    async_redis: Any,
) -> fixture_scenario.Scenario:
    scenario = fixture_scenario.build_main(db_session, project, ledger, monkeypatch)
    # The same lists the materializer reads: a test that appends to a source
    # table changes what both ingest and the time-series reads see.
    datatable_rows.update(scenario.rows)
    return scenario


@pytest.fixture
def variant() -> dict[str, Any]:
    """``build_branch`` options; a test module overrides it (or parametrizes it)."""

    return {}


@pytest.fixture
def branch_built(
    admin_client: TestClient,
    db_session: Session,
    main_state: fixture_scenario.Scenario,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    variant: dict[str, Any],
) -> fixture_scenario.Scenario:
    from backend.core.db import session as db_session_module

    # Building Main imports worker actors, whose module registration installs
    # worker pools. HTTP fixture requests must still see this test's savepoint.
    monkeypatch.setattr(
        db_session_module, "_control_session_factory", db_session_module.get_session
    )
    storage = TenantScopedBackend(
        LocalFilesystemBackend(tmp_path / "objects", signing_secret="sacred-branch-suite")
    )
    monkeypatch.setattr("backend.core.files.persistence.get_object_storage", lambda: storage)
    monkeypatch.setattr("backend.api.files.common.get_object_storage", lambda: storage)
    monkeypatch.setattr(
        "backend.api.managed_pipelines.project_branches.run_project_branch_actor.send",
        lambda *_args, **_kwargs: None,
    )
    return fixture_scenario.build_branch(db_session, admin_client, main_state, **variant)


@pytest.fixture
def views(
    admin_client: TestClient,
    db_session: Session,
    branch_built: fixture_scenario.Scenario,
) -> SimpleNamespace:
    """The branch view before the merge and the Main view after it.

    ``branch``/``main`` are normalized (``views.normalized``); ``raw_branch`` and
    ``raw_main`` are the responses as the app returned them.
    """

    # Every request reads the database, not objects the fixture left in the
    # shared session's identity map (production requests have fresh sessions).
    db_session.expire_all()
    raw_branch = capture(admin_client, branch_built, branch=True)
    fixture_scenario.merge(admin_client, db_session, branch_built)
    raw_main = capture(admin_client, branch_built, branch=False)
    return SimpleNamespace(
        raw_branch=raw_branch,
        raw_main=raw_main,
        branch=normalized(raw_branch, branch_built, branch=True),
        main=normalized(raw_main, branch_built, branch=False),
        scenario=branch_built,
    )


@pytest.fixture
def merged(
    admin_client: TestClient,
    db_session: Session,
    branch_built: fixture_scenario.Scenario,
) -> fixture_scenario.Scenario:
    """The scenario merged, without capturing views."""

    fixture_scenario.merge(admin_client, db_session, branch_built)
    return branch_built


@pytest.fixture(autouse=True)
def operator_repair_role(monkeypatch: pytest.MonkeyPatch) -> None:
    """The repair CLI uses an operator connection, separate from HTTP readers."""
    from functools import wraps

    from backend.scripts.repairs import repair_merged_branch_history as repair
    from backend.tests.support.branch_worker import operator_role

    original = repair.run_repair

    @wraps(original)
    def run(session, *args, **kwargs):
        with operator_role(session):
            try:
                return original(session, *args, **kwargs)
            except BaseException:
                session.rollback()
                raise

    monkeypatch.setattr(repair, "run_repair", run)
