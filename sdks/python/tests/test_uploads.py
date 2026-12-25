"""A file uploaded and the object it belongs to, as an integration adds them."""

from __future__ import annotations

import json

import httpx
import pytest
from lodge_sdk import AssetRequestError, LodgeClient
from lodge_sdk.operations import OperationRequestError

PROJECT = "00000000-0000-4000-8000-000000000100"
FILE_ID = "00000000-0000-4000-8000-000000000104"


def client_for(handler) -> LodgeClient:
    return LodgeClient(
        base_url="https://lodge.test",
        api_key="exk_1",
        transport=httpx.MockTransport(handler),
    )


def test_upload_file_posts_the_bytes_to_the_projects_files() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": FILE_ID, "filename": "r.jpg"})

    with client_for(handler) as client:
        record = client.assets(PROJECT).upload_file(
            b"\xff\xd8\xff", filename="r.jpg", content_type="image/jpeg"
        )

    assert record["id"] == FILE_ID
    request = seen[0]
    assert request.method == "POST"
    assert request.url.path == f"/api/projects/{PROJECT}/files/upload"
    assert request.headers["content-type"].startswith("multipart/form-data")
    body = request.read()
    assert b'filename="r.jpg"' in body and b"\xff\xd8\xff" in body


def test_upload_file_refuses_empty_bytes() -> None:
    with client_for(lambda _r: httpx.Response(500)) as client:
        with pytest.raises(AssetRequestError):
            client.assets(PROJECT).upload_file(b"", filename="r.jpg")


def test_create_entity_names_its_project_and_evidence() -> None:
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.read()))
        return httpx.Response(201, json={"id": FILE_ID, "entity_type": "receipt"})

    with client_for(handler) as client:
        client.operations(PROJECT).create_entity(
            entity_type="receipt",
            name="Hardware store",
            properties={"source_channel": "upload"},
            evidence_file_ids=[FILE_ID],
        )

    assert seen == [
        {
            "project_id": PROJECT,
            "entity_type": "receipt",
            "canonical_name": "Hardware store",
            "properties": {"source_channel": "upload"},
            "evidence_file_ids": [FILE_ID],
        }
    ]


def test_create_entity_refuses_a_file_id_that_is_not_one() -> None:
    with client_for(lambda _r: httpx.Response(500)) as client:
        with pytest.raises(OperationRequestError):
            client.operations(PROJECT).create_entity(
                entity_type="receipt", name="R", evidence_file_ids=["r.jpg"]
            )
