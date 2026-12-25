"""A create request naming an unusable folder is a 404, not a server error."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import ProgrammingError

from backend.api.library.destination_errors import register_destination_refusal


class _PgError(Exception):
    def __init__(self, message: str, pgcode: str) -> None:
        super().__init__(message)
        self.pgcode = pgcode


def _app(error: Exception) -> FastAPI:
    app = FastAPI()
    register_destination_refusal(app)

    @app.post("/create")
    def create():
        raise ProgrammingError("COMMIT", {}, error)

    return app


def test_a_refused_destination_answers_not_found() -> None:
    client = TestClient(_app(_PgError("Destination folder not found", "42501")))
    response = client.post("/create")
    assert response.status_code == 404
    assert response.json() == {"detail": "Destination folder not found"}


def test_a_write_needing_key_authority_answers_forbidden_with_the_reason() -> None:
    reason = "Changing protected access inputs requires current authority or an approved source"
    client = TestClient(_app(_PgError(f"{reason}\nCONTEXT:  PL/pgSQL function guard", "42501")))
    response = client.post("/create")
    assert response.status_code == 403
    assert response.json() == {"detail": reason}


@pytest.mark.parametrize(
    "error",
    [
        _PgError("permission denied for table x", "42501"),
        _PgError("Destination folder not found", "23505"),
    ],
)
def test_other_database_errors_still_fail_as_server_errors(error: Exception) -> None:
    client = TestClient(_app(error), raise_server_exceptions=False)
    assert client.post("/create").status_code == 500
