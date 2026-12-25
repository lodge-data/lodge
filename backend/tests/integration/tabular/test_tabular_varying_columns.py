"""A spreadsheet column that changes between rows of one record must say what it is."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import duckdb
import pytest
from sqlmodel import Session

import backend.modules.ontology.tabular_mapping.validation.identity_quality as identity_quality
from backend.models.projects.projects import Project
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    MappingValidationError,
    _columns,
    _datatable,
    _proposal,
    _seed_ontology,
    approve_tabular_ontology_proposal,
    schema_fingerprint,
)

ROWS = [
    {"athlete_id": "1", "name": "Ada", "team": "Badgers", "hometown": "Madison", "season": "2024"},
    {"athlete_id": "1", "name": "Ada", "team": "Hawks", "hometown": "Madison", "season": "2025"},
    {"athlete_id": "2", "name": "Bo", "team": "Badgers", "hometown": None, "season": "2024"},
    {"athlete_id": "2", "name": "Bo", "team": "Badgers", "hometown": "Ames", "season": "2025"},
    {"athlete_id": "3", "name": "Cy", "team": "Lions", "hometown": "Joliet", "season": "2025"},
]


@pytest.fixture
def table_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    """Answer the table's SQL from the rows above, in a real DuckDB."""

    def query(session: Any, datatable: Any, sql: str) -> SimpleNamespace:
        connection = duckdb.connect()
        columns = list(ROWS[0])
        connection.execute("CREATE TABLE dt (" + ", ".join(f'"{c}" VARCHAR' for c in columns) + ")")
        connection.executemany(
            f"INSERT INTO dt VALUES ({', '.join('?' for _ in columns)})",
            [[row[c] for c in columns] for row in ROWS],
        )
        cursor = connection.execute(sql)
        names = [d[0] for d in cursor.description]
        return SimpleNamespace(rows=[dict(zip(names, r, strict=True)) for r in cursor.fetchall()])

    monkeypatch.setattr(identity_quality, "query_datatable", query)


def _config(table: Any, **extra: Any) -> dict[str, Any]:
    return {
        "entity_type": "athlete",
        "display_name": "Athletes",
        "identity_columns": ["athlete_id"],
        "name_column": "name",
        "property_mappings": [
            {"property": "team", "column": "team", "type": "string"},
            {"property": "hometown", "column": "hometown", "type": "string"},
        ],
        "schema_fingerprint": schema_fingerprint(table),
        **extra,
    }


def _approve(session: Session, project: Project, table: Any, config: dict[str, Any]):
    return approve_tabular_ontology_proposal(
        session,
        proposal=_proposal(session, table, config),
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )


def _table(session: Session, project: Project) -> Any:
    _seed_ontology(
        session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["athlete"]
    )
    return _datatable(
        session,
        project,
        name="Rosters",
        columns=_columns(*ROWS[0]),
        row_count=len(ROWS),
    )


def test_a_column_that_varies_within_a_record_is_counted(
    db_session: Session, project: Project, table_rows: None
) -> None:
    table = _table(db_session, project)
    varying = identity_quality.varying_columns_by_identity(
        db_session,
        datatable=table,
        identity_columns=["athlete_id"],
        columns=["team", "hometown", "name"],
    )
    # Ada changed teams; Bo's blank hometown is not a different value.
    assert varying == {"team": 1}


def test_approval_refuses_a_varying_column_until_the_mapping_says_what_it_is(
    db_session: Session, project: Project, table_rows: None
) -> None:
    table = _table(db_session, project)
    with pytest.raises(MappingValidationError) as refused:
        _approve(db_session, project, table, _config(table))
    message = str(refused.value)
    assert "'team' (1 record)" in message and "hometown" not in message
    assert "time_series_properties" in message and "latest_per_identity" in message
    assert '"temporal": false' in message

    config = _config(table)
    config["property_mappings"][0]["temporal"] = False
    mapping = _approve(db_session, project, table, config)
    assert mapping.status == "active"


def test_a_mapping_that_already_chose_how_rows_combine_is_not_asked(
    db_session: Session, project: Project, table_rows: None
) -> None:
    table = _table(db_session, project)
    mapping = _approve(
        db_session,
        project,
        table,
        _config(table, aggregation="latest_per_identity", latest_recency_column="season"),
    )
    assert mapping.status == "active"


def test_a_non_boolean_temporal_flag_is_refused(
    db_session: Session, project: Project, table_rows: None
) -> None:
    table = _table(db_session, project)
    config = _config(table)
    config["property_mappings"][0]["temporal"] = "no"
    with pytest.raises(MappingValidationError, match="temporal must be true or false"):
        _approve(db_session, project, table, config)
