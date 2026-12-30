"""POST /api/connectors/database-tables: list a database's tables before connecting it."""

from __future__ import annotations

import psycopg2
import pytest
from fastapi.testclient import TestClient

from backend.api.connectors import database_tables
from backend.config import settings
from backend.core.connectors.sources.postgres.errors import PostgresConfigError
from backend.core.connectors.sources.postgres.listing import DatabaseTable
from backend.core.connectors.sources.postgres.session import _reachable_address
from backend.models.projects.projects import Project

PATH = "/api/connectors/database-tables"
SAVED = "saved-password-sentinel"


def _body(project: Project, **overrides: object) -> dict:
    return {
        "project_id": str(project.id),
        "host": "db.example.com",
        "database": "shop",
        "username": "reader",
        "password": "typed",
        **overrides,
    }


@pytest.fixture
def signed_in_with(monkeypatch: pytest.MonkeyPatch) -> list[tuple[dict, str]]:
    calls: list[tuple[dict, str]] = []

    def _list(config: dict, password: str) -> tuple[list[DatabaseTable], bool]:
        calls.append((config, password))
        return [DatabaseTable("public", "orders", 12, ["id"], True)], False

    monkeypatch.setattr(database_tables, "list_tables", _list)
    return calls


def _saved_connection(client: TestClient, project: Project) -> str:
    response = client.post(
        "/api/connectors",
        json={
            "project_id": str(project.id),
            "connector_type": "postgres_readonly",
            "display_name": "Shop",
            "config": {
                "host": "db.example.com",
                "port": 5432,
                "database": "shop",
                "username": "reader",
                "tables": ["orders"],
            },
            "credentials": {"password": SAVED},
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


def test_lists_the_tables(admin_client: TestClient, project: Project, signed_in_with) -> None:
    response = admin_client.post(PATH, json=_body(project))

    assert response.status_code == 200, response.text
    assert response.json() == {
        "tables": [
            {
                "schema_name": "public",
                "name": "orders",
                "rows": 12,
                "columns": ["id"],
                "can_sync": True,
            }
        ],
        "more": False,
    }
    assert signed_in_with[0][1] == "typed"


def test_a_saved_password_goes_only_to_its_own_server(
    admin_client: TestClient, project: Project, signed_in_with
) -> None:
    saved = _saved_connection(admin_client, project)
    reuse = {"password": "", "reuse_credentials_from_connector_id": saved}

    own = admin_client.post(PATH, json=_body(project, **reuse))
    other = admin_client.post(PATH, json=_body(project, host="elsewhere.example.com", **reuse))

    assert own.status_code == 200, own.text
    assert other.status_code == 422, other.text
    assert [password for _, password in signed_in_with] == [SAVED]
    assert SAVED not in own.text + other.text


def test_needs_access_to_the_project(client: TestClient, project: Project, signed_in_with) -> None:
    assert client.post(PATH, json=_body(project)).status_code in (401, 403)
    assert signed_in_with == []


def test_a_refused_sign_in_is_explained_without_the_drivers_text(
    admin_client: TestClient, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _refuse(config: dict, password: str) -> None:
        raise psycopg2.OperationalError(
            'connection to server at "10.0.0.7": password authentication failed for user "reader"'
        )

    monkeypatch.setattr(database_tables, "list_tables", _refuse)

    response = admin_client.post(PATH, json=_body(project))

    assert response.status_code == 422
    assert response.json()["detail"] == "The username or password is not right."


@pytest.mark.parametrize("host", ["127.0.0.1", "10.0.0.7", "169.254.169.254", "/var/run"])
def test_the_hosted_service_never_dials_a_private_address(
    host: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "self_serve_enabled", True)
    with pytest.raises(PostgresConfigError):
        _reachable_address(host)

    monkeypatch.setattr(settings, "self_serve_enabled", False)
    assert _reachable_address(host) is None
