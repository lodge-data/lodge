import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy.sql.elements import TextClause

import backend.modules.ontology.identity_resolution.hard_ids.hard_ids as identity_resolution_hard_ids  # noqa: E501
from backend.modules.ontology.identity_resolution.statistics import (
    IDENTITY_RESOLUTION_STATISTICS_REFRESHED_PROJECTS_KEY,
)
from backend.tests.support.recorded_sql import analyze_call, recorded_statement


class _StatsRefreshSession:
    dialect = SimpleNamespace(name="postgresql")

    def __init__(self) -> None:
        self.info: dict[str, object] = {}
        self.statements: list[str] = []

    def execute(self, statement: TextClause, params: object | None = None) -> None:
        self.statements.append(recorded_statement(statement, params))


def test_hard_identifier_statistics_refresh_runs_once_per_project() -> None:
    session = _StatsRefreshSession()
    project_id = uuid.uuid4()

    identity_resolution_hard_ids._refresh_hard_identifier_query_stats(  # type: ignore[arg-type]
        session,
        project_id=project_id,
        min_project_entities=0,
    )
    identity_resolution_hard_ids._refresh_hard_identifier_query_stats(  # type: ignore[arg-type]
        session,
        project_id=project_id,
        min_project_entities=0,
    )

    assert session.statements == [
        analyze_call("entities"),
        analyze_call("entity_identifier_claims"),
    ]


def test_hard_identifier_statistics_refresh_reuses_resolution_refresh() -> None:
    session = _StatsRefreshSession()
    project_id = uuid.uuid4()
    session.info[IDENTITY_RESOLUTION_STATISTICS_REFRESHED_PROJECTS_KEY] = {project_id}

    identity_resolution_hard_ids._refresh_hard_identifier_query_stats(  # type: ignore[arg-type]
        session,
        project_id=project_id,
    )

    assert session.statements == []


def test_hard_identifier_statistics_refresh_skips_small_project(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _StatsRefreshSession()
    project_id = uuid.uuid4()

    monkeypatch.setattr(
        identity_resolution_hard_ids,
        "project_entity_count_meets_threshold",
        lambda *args, **kwargs: False,
    )

    identity_resolution_hard_ids._refresh_hard_identifier_query_stats(  # type: ignore[arg-type]
        session,
        project_id=project_id,
    )
    identity_resolution_hard_ids._refresh_hard_identifier_query_stats(  # type: ignore[arg-type]
        session,
        project_id=project_id,
    )

    assert session.statements == []
