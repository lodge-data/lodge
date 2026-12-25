"""``documented`` changes the OpenAPI schema and nothing about the response.

The point of documenting instead of declaring ``response_model=Model`` is
that the payload the handler built is served exactly as before. These tests
pin that: absent optional keys stay absent, undeclared keys survive, and
datetimes and UUIDs encode the same way as the plain ``dict`` field they
replace -- while OpenAPI names the model as a reusable component.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.response_docs import OpenResponse, documented, documented_list
from backend.tests.support.response_contracts import check_documented_response

_ROW = {
    "id": uuid.UUID("a0000115-0000-4000-9000-000000000115"),
    "observed_at": datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
    "undeclared": {"kept": True},
}


class Leaf(OpenResponse):
    value: int


class Row(OpenResponse):
    id: uuid.UUID
    observed_at: datetime
    note: str | None = None
    leaf: Leaf | None = None


def _app() -> FastAPI:
    app = FastAPI()

    @app.get("/plain")
    def plain() -> dict[str, Any]:
        return dict(_ROW)

    @app.get("/documented", response_model=documented(Row))
    def one() -> dict[str, Any]:
        return dict(_ROW)

    @app.get("/documented-list", response_model=documented_list(Row))
    def many() -> list[dict[str, Any]]:
        return [dict(_ROW)]

    @app.get("/flat", response_model=documented(Leaf))
    def flat() -> dict[str, Any]:
        return {"value": 1}

    return app


def test_documented_response_is_served_byte_for_byte_like_a_plain_dict() -> None:
    client = TestClient(_app())
    plain = client.get("/plain")
    documented_one = client.get("/documented")

    assert documented_one.content == plain.content
    assert client.get("/documented-list").json() == [plain.json()]
    body = documented_one.json()
    assert "note" not in body, "an absent optional key must not become null"
    assert body["undeclared"] == {"kept": True}


def test_documented_models_are_named_components() -> None:
    spec = _app().openapi()
    responses = {
        path: spec["paths"][path]["get"]["responses"]["200"]["content"]["application/json"]
        for path in ("/documented", "/documented-list", "/flat")
    }
    assert responses["/documented"]["schema"] == {"$ref": "#/components/schemas/Row"}
    assert responses["/documented-list"]["schema"]["items"] == {"$ref": "#/components/schemas/Row"}
    # A model without nested models is still a component, not an inline object.
    assert responses["/flat"]["schema"] == {"$ref": "#/components/schemas/Leaf"}
    row = spec["components"]["schemas"]["Row"]
    assert row["additionalProperties"] is True
    assert set(row["required"]) == {"id", "observed_at"}


def test_contract_check_reports_undeclared_keys_at_any_depth() -> None:
    payload = {"id": str(_ROW["id"]), "observed_at": "2026-01-02T03:04:05Z", "leaf": {"value": 1}}
    check_documented_response(Row, payload, label="ok")

    with pytest.raises(AssertionError, match=r"\$\.leaf\.surprise"):
        check_documented_response(
            Row, {**payload, "leaf": {"value": 1, "surprise": 2}}, label="nested"
        )
    with pytest.raises(AssertionError, match="does not match"):
        check_documented_response(Row, {"observed_at": "2026-01-02T03:04:05Z"}, label="missing")
