"""Hand-written-core smoke tests for the Python SDK.

Exercises the LodgeClient/ApiError shape against a mock httpx
transport. The generated layer is operator-side and out of scope
here; the contract test in
``backend/tests/unit/admin/test_openapi_generation.py`` pins the
spec that drives both SDKs.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from lodge_sdk import ApiError, LodgeClient, LodgeWarning


def _transport(handler) -> httpx.MockTransport:
    return httpx.MockTransport(handler)


class TestClientConstruction:
    def test_strips_trailing_slash(self) -> None:
        with LodgeClient(base_url="https://lodge.test/") as client:
            assert client.base_url == "https://lodge.test"

    def test_requires_base_url(self) -> None:
        with pytest.raises(ValueError):
            LodgeClient(base_url="")

    def test_sends_api_key_header(self) -> None:
        captured: dict[str, str] = {}

        def handler(req: httpx.Request) -> httpx.Response:
            captured.update(dict(req.headers))
            return httpx.Response(200, json={"ok": True})

        with LodgeClient(
            base_url="https://lodge.test",
            api_key="exk_abc",
            transport=_transport(handler),
        ) as client:
            client.get("/api/me")
        assert captured["authorization"] == "Bearer exk_abc"

    def test_sends_tenant_header(self) -> None:
        captured: dict[str, str] = {}

        def handler(req: httpx.Request) -> httpx.Response:
            captured.update(dict(req.headers))
            return httpx.Response(200, json={"ok": True})

        with LodgeClient(
            base_url="https://lodge.test",
            tenant_id="acme",
            transport=_transport(handler),
        ) as client:
            client.get("/api/me")
        assert captured["x-tenant-id"] == "acme"

    def test_sends_project_branch_header(self) -> None:
        captured: dict[str, str] = {}

        def handler(req: httpx.Request) -> httpx.Response:
            captured.update(dict(req.headers))
            return httpx.Response(200, json={"ok": True})

        with LodgeClient(
            base_url="https://lodge.test",
            project_branch_id="branch-1",
            transport=_transport(handler),
        ) as client:
            client.get("/api/me")
        assert captured["x-lodge-branch-id"] == "branch-1"


class TestRequestVerbs:
    def test_get_returns_parsed_json(self) -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            assert req.url.path == "/api/projects"
            return httpx.Response(200, json={"projects": [{"id": "p1"}]})

        with LodgeClient(base_url="https://lodge.test", transport=_transport(handler)) as client:
            body = client.get("/api/projects")
        assert body == {"projects": [{"id": "p1"}]}

    def test_post_sends_json_body(self) -> None:
        seen_body: dict | None = None

        def handler(req: httpx.Request) -> httpx.Response:
            nonlocal seen_body
            seen_body = json.loads(req.content)
            return httpx.Response(201, json={"id": "x"})

        with LodgeClient(base_url="https://lodge.test", transport=_transport(handler)) as client:
            client.post("/api/projects", json_body={"name": "test"})
        assert seen_body == {"name": "test"}

    def test_204_returns_none(self) -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(204)

        with LodgeClient(base_url="https://lodge.test", transport=_transport(handler)) as client:
            assert client.delete("/api/projects/x") is None

    def test_query_params_drop_none(self) -> None:
        captured: dict[str, str] = {}

        def handler(req: httpx.Request) -> httpx.Response:
            captured.update(dict(req.url.params))
            return httpx.Response(200, json={})

        with LodgeClient(base_url="https://lodge.test", transport=_transport(handler)) as client:
            client.get(
                "/api/users",
                params={"limit": 50, "filter": None, "active": True},
            )
        assert "filter" not in captured
        assert captured.get("limit") == "50"
        # httpx lowercases booleans on serialize.
        assert captured.get("active", "").lower() == "true"


class TestErrorHandling:
    def test_4xx_raises_api_error_with_body(self) -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(404, json={"detail": "not found"})

        with LodgeClient(base_url="https://lodge.test", transport=_transport(handler)) as client:
            with pytest.raises(ApiError) as exc_info:
                client.get("/api/projects/missing")
        err = exc_info.value
        assert err.status == 404
        assert err.body == {"detail": "not found"}

    def test_5xx_raises_api_error(self) -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            return httpx.Response(500, text="internal")

        with LodgeClient(base_url="https://lodge.test", transport=_transport(handler)) as client:
            with pytest.raises(ApiError) as exc_info:
                client.get("/api/projects")
        # Non-JSON content-type returned as raw text body.
        assert exc_info.value.status == 500
        assert exc_info.value.body == "internal"

    def test_timeout_surfaces_as_504_api_error(self) -> None:
        def handler(req: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("simulated timeout")

        with LodgeClient(
            base_url="https://lodge.test",
            transport=_transport(handler),
            timeout_seconds=0.1,
        ) as client:
            with pytest.raises(ApiError) as exc_info:
                client.get("/api/projects")
        assert exc_info.value.status == 504


class TestSpatialReconstruction:
    def test_uploads_geometry_and_creates_revision(self, tmp_path: Path) -> None:
        geometry = tmp_path / "cabinet.glb"
        geometry.write_bytes(b"glTF")
        requests: list[httpx.Request] = []

        def handler(req: httpx.Request) -> httpx.Response:
            requests.append(req)
            if req.url.path.endswith("/files/upload"):
                return httpx.Response(200, json={"id": "file-1"})
            return httpx.Response(200, json={"id": "revision-1"})

        with LodgeClient(base_url="https://lodge.test", transport=_transport(handler)) as client:
            uploaded = client.upload_project_file("project-1", geometry)
            revision = client.create_spatial_reconstruction(
                "model-1",
                revision_name="Measured kitchen",
                entities=[
                    {
                        "entity_id": "entity-1",
                        "geometry_file_id": uploaded["id"],
                    }
                ],
            )

        assert revision == {"id": "revision-1"}
        assert requests[0].url.path == "/api/projects/project-1/files/upload"
        assert b'filename="cabinet.glb"' in requests[0].content
        assert requests[1].url.path == ("/api/network/site-models/model-1/reconstruction-revisions")
        assert json.loads(requests[1].content)["entities"][0]["geometry_file_id"] == "file-1"

    def test_materializes_ontology_entities_through_governed_routes(self) -> None:
        requests: list[httpx.Request] = []

        def handler(req: httpx.Request) -> httpx.Response:
            requests.append(req)
            return httpx.Response(200, json={"id": "created", "items": []})

        with LodgeClient(base_url="https://lodge.test", transport=_transport(handler)) as client:
            client.create_ontology_type(
                "project-1",
                name="chair",
                display_name="Chair",
                description="A physical chair.",
            )
            client.create_ontology_entity(
                "project-1",
                entity_type="chair",
                canonical_name="Dining chair west",
                context_summary="Measured from the source scan.",
            )
            client.list_ontology_entities("project-1", entity_type="chair")

        assert requests[0].url.path == "/api/admin/entity-types"
        assert requests[1].url.path == "/api/ontology/entities"
        assert requests[2].url.path == "/api/ontology/entities/page"
        assert requests[2].url.params["view"] == "summary"

    def test_writes_temporal_relationships_and_sparse_observations(self) -> None:
        requests: list[httpx.Request] = []

        def handler(req: httpx.Request) -> httpx.Response:
            requests.append(req)
            return httpx.Response(201, json={"ok": True})

        with LodgeClient(base_url="https://lodge.test", transport=_transport(handler)) as client:
            client.create_ontology_relationship(
                "project-1",
                from_entity_id="person-1",
                to_entity_id="org-1",
                relationship_type="affiliated_with",
                valid_from="2022",
                valid_to="2024",
            )
            client.insert_entity_timeseries_observations(
                "project-1",
                entity_id="person-1",
                property_name="location",
                observations=[
                    {
                        "observed_at": "2026-08-31T12:00:00Z",
                        "valid_from": "2024-01-01T00:00:00Z",
                        "value": "Austin",
                        "value_type": "string",
                        "evidence": "Opened profile.",
                    }
                ],
            )

        relationship = json.loads(requests[0].content)
        assert requests[0].url.path == "/api/ontology/relationships"
        assert relationship["valid_from"] == "2022"
        assert relationship["valid_to"] == "2024"
        assert requests[1].url.path.endswith("/timeseries/location/observations")
        assert json.loads(requests[1].content)["observations"][0]["value"] == "Austin"

    def test_rejects_json_and_multipart_together(self) -> None:
        with LodgeClient(base_url="https://lodge.test") as client:
            with pytest.raises(ValueError, match="cannot be combined"):
                client.post(
                    "/upload",
                    json_body={"x": 1},
                    files={"file": ("x.glb", b"glTF", "model/gltf-binary")},
                )


class TestApiErrorRepr:
    def test_includes_status(self) -> None:
        err = ApiError(404, "not found", {"detail": "x"})
        text = repr(err)
        assert "404" in text
        assert "not found" in text


class TestTransformWarnings:
    def test_a_transform_saved_with_a_problem_warns_the_author(self) -> None:
        body = {"id": "t-1", "warnings": ["SOURCES WILL NOT BE TRACEABLE"]}
        with LodgeClient(
            base_url="https://lodge.test",
            transport=_transport(lambda _: httpx.Response(201, json=body)),
        ) as client:
            with pytest.warns(LodgeWarning, match="NOT BE TRACEABLE"):
                assert client.post("/api/transforms", json_body={}) == body
