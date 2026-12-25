"""Operations, assets and network: the Python twins of the TypeScript
modules, checked against the same behaviors their counterparts assert."""

from __future__ import annotations

import json
from urllib.parse import parse_qs

import httpx
import pytest
from lodge_sdk import AccessRequestError, AssetRequestError, LodgeClient, NetworkRequestError
from lodge_sdk.operations import OperationRequestError

PROJECT = "00000000-0000-4000-8000-000000000100"
ENTITY = "00000000-0000-4000-8000-000000000101"
TYPE_ID = "00000000-0000-4000-8000-000000000102"
RUN_ID = "00000000-0000-4000-8000-000000000103"


def client_for(handler) -> LodgeClient:
    return LodgeClient(
        base_url="https://lodge.test",
        api_key="exk_1",
        transport=httpx.MockTransport(handler),
    )


class TestOperations:
    def test_resolves_a_name_and_executes_only_an_auto_approved_run(self) -> None:
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(f"{request.method} {request.url.path}")
            if request.url.path.endswith("/operation-types"):
                return httpx.Response(
                    200, json=[{"id": TYPE_ID, "name": "dispatch", "status": "active"}]
                )
            if request.url.path.endswith("/execute"):
                return httpx.Response(200, json={"id": RUN_ID, "status": "succeeded"})
            return httpx.Response(200, json={"id": RUN_ID, "status": "approved"})

        with client_for(handler) as client:
            run = client.operations(PROJECT).apply_operation(
                "dispatch", target_entity_id=ENTITY, parameters={"berth": 4}
            )

        assert run["status"] == "succeeded"
        assert seen == [
            "GET /api/ontology/operation-types",
            "POST /api/ontology/operation-runs",
            f"POST /api/ontology/operation-runs/{RUN_ID}/execute",
        ]

    def test_returns_approval_gated_runs_without_executing(self) -> None:
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request.url.path)
            if request.url.path.endswith("/operation-types"):
                return httpx.Response(
                    200, json=[{"id": TYPE_ID, "name": "dispatch", "status": "active"}]
                )
            return httpx.Response(200, json={"id": RUN_ID, "status": "pending_approval"})

        with client_for(handler) as client:
            run = client.operations(PROJECT).apply_operation("dispatch", target_entity_id=ENTITY)

        assert run["status"] == "pending_approval"
        assert not any(path.endswith("/execute") for path in seen)

    def test_refuses_an_archived_type_rather_than_failing_late(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200, json=[{"id": TYPE_ID, "name": "dispatch", "status": "archived"}]
            )

        with client_for(handler) as client:
            with pytest.raises(OperationRequestError, match="Operation type not found"):
                client.operations(PROJECT).apply_operation("dispatch", target_entity_id=ENTITY)

    def test_rejects_a_bad_target_before_spending_a_request(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200, json=[{"id": TYPE_ID, "name": "dispatch", "status": "active"}]
            )

        with client_for(handler) as client:
            with pytest.raises(OperationRequestError, match="target_entity_id"):
                client.operations(PROJECT).apply_operation("dispatch", target_entity_id="nope")

    def test_reads_run_history_under_the_caller_project(self) -> None:
        seen: list[tuple[str, dict]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append((request.url.path, parse_qs(request.url.query.decode())))
            return httpx.Response(200, json={"runs": []})

        with client_for(handler) as client:
            client.operations(PROJECT).get_entity_operations(ENTITY)

        # The route enforces project_id, so one scoped read is enough: an
        # entity id from another project reads as not found server-side.
        assert len(seen) == 1
        assert seen[0][0] == f"/api/ontology/entities/{ENTITY}/operations"
        assert seen[0][1]["project_id"] == [PROJECT]

    def test_patches_parameters_and_target_properties(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, json={"id": RUN_ID, "status": "pending_approval"})

        with client_for(handler) as client:
            operations = client.operations(PROJECT)
            operations.update_operation_run_parameters(RUN_ID, {"berth": 5})
            operations.update_operation_run_target_properties(RUN_ID, {"s": "docked"})

        assert seen[0].method == "PATCH"
        assert seen[0].url.path == f"/api/ontology/operation-runs/{RUN_ID}/parameters"
        assert json.loads(seen[0].content) == {"parameters": {"berth": 5}}
        assert seen[1].url.path.endswith("/target-properties")
        assert json.loads(seen[1].content) == {"properties": {"s": "docked"}}

    def test_lists_a_whole_review_queue_in_one_request(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, json=[{"id": RUN_ID, "status": "pending_output_review"}])

        with client_for(handler) as client:
            runs = client.operations(PROJECT).list_operation_runs(
                status=["pending_approval", "pending_output_review"]
            )

        assert runs[0]["status"] == "pending_output_review"
        assert seen[0].url.params["status"] == "pending_approval,pending_output_review"

    def test_lists_pending_runs_rejects_and_reads_events_under_the_project(self) -> None:
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(f"{request.method} {request.url.path}?{request.url.query.decode()}")
            if request.url.path.endswith("/operation-runs"):
                return httpx.Response(200, json=[{"id": RUN_ID, "status": "pending_approval"}])
            if request.url.path.endswith("/events"):
                return httpx.Response(200, json=[{"id": "e1", "kind": "created"}])
            return httpx.Response(200, json={"id": RUN_ID, "status": "cancelled"})

        with client_for(handler) as client:
            operations = client.operations(PROJECT)
            pending = operations.list_operation_runs(status="pending_approval", limit=5)
            rejected = operations.reject_operation_run(RUN_ID)
            events = operations.get_operation_run_events(RUN_ID)

        assert pending[0]["id"] == RUN_ID
        assert rejected["status"] == "cancelled"
        assert events[0]["kind"] == "created"
        runs = f"/api/ontology/operation-runs/{RUN_ID}"
        assert [entry.split("?")[0] for entry in seen] == [
            "GET /api/ontology/operation-runs",
            f"POST {runs}/cancel",
            f"GET {runs}/events",
        ]
        assert all(f"project_id={PROJECT}" in entry for entry in seen)
        assert "status=pending_approval" in seen[0] and "limit=5" in seen[0]
        with pytest.raises(OperationRequestError):
            operations.reject_operation_run("not-a-uuid")
        with pytest.raises(OperationRequestError):
            operations.list_operation_runs(limit=0)
        with pytest.raises(OperationRequestError):
            operations.list_operation_runs(status=["pending_approval", "a,b"])
        # API keys cannot make reviewer decisions, so there is no helper for one.
        assert not hasattr(operations, "approve_operation_run")


class TestAssets:
    def test_bounds_lineage_options_before_the_request(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise AssertionError("should not reach the server")

        with client_for(handler) as client:
            with pytest.raises(AssetRequestError, match="depth must be between"):
                client.assets(PROJECT).get_asset_lineage("entity", ENTITY, depth=50)

    def test_reads_an_avatar_and_sniffs_its_type(self) -> None:
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=png)

        with client_for(handler) as client:
            avatar = client.assets(PROJECT).get_entity_avatar(ENTITY)

        assert avatar is not None
        assert avatar["content_type"] == "image/png"
        assert avatar["content"] == png

    def test_a_missing_avatar_is_none_not_an_error(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(404, content=b"")

        with client_for(handler) as client:
            assert client.assets(PROJECT).get_entity_avatar(ENTITY) is None

    def test_search_sends_offset_as_from(self) -> None:
        seen: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen.update(parse_qs(request.url.query.decode()))
            return httpx.Response(200, json={"hits": []})

        with client_for(handler) as client:
            client.assets(PROJECT).search_assets("dock", kinds=["entity"], offset=20)

        assert seen["q"] == ["dock"]
        assert seen["kind"] == ["entity"]
        assert seen["from"] == ["20"]
        assert seen["project_id"] == [PROJECT]

    def test_rejects_a_kind_that_would_introduce_a_path_segment(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise AssertionError("should not reach the server")

        with client_for(handler) as client:
            with pytest.raises(AssetRequestError, match="not a valid asset kind"):
                client.assets(PROJECT).get_asset_upstream_evidence("../admin", ENTITY)


class TestNetwork:
    def test_reports_a_building_projection_as_preparing(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(202, content=json.dumps({"pct": 10}).encode())

        with client_for(handler) as client:
            result = client.network(PROJECT).get_network_graph()

        assert result == {"status": "preparing", "detail": {"pct": 10}}

    def test_a_non_json_202_body_degrades_to_no_detail(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(202, content=b"\x00\x01not json")

        with client_for(handler) as client:
            result = client.network(PROJECT).get_network_graph()

        assert result == {"status": "preparing", "detail": None}

    def test_returns_the_packed_graph_with_its_headers(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                content=b"LDGNGP1\x00",
                headers={
                    "ETag": '"graph-1"',
                    "X-Lodge-Network-Graph-Projection-Status": "fresh",
                },
            )

        with client_for(handler) as client:
            result = client.network(PROJECT).get_network_graph(max_nodes=1000)

        assert result["status"] == "ready"
        assert result["content"] == b"LDGNGP1\x00"
        assert result["etag"] == '"graph-1"'
        assert result["projection_status"] == "fresh"

    def test_bounds_require_lnglat_space(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise AssertionError("should not reach the server")

        with client_for(handler) as client:
            with pytest.raises(NetworkRequestError, match="only valid when space"):
                client.network(PROJECT).get_network_graph(
                    bounds={"min_x": 0, "min_y": 0, "max_x": 1, "max_y": 1}
                )


class TestAccess:
    CHANGE = "00000000-0000-4000-8000-000000000104"
    JOB = "00000000-0000-4000-8000-000000000105"

    def test_reads_drafts_and_checks_through_admin_access_routes(self) -> None:
        seen: list[tuple[str, str, str]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append((request.method, request.url.path, request.url.query.decode()))
            return httpx.Response(200, json={"id": self.CHANGE, "status": "pending"})

        draft = {"title": "Coach access", "operations": [{"op": "delete_rule", "rule_id": RUN_ID}]}
        with client_for(handler) as client:
            access = client.access(PROJECT)
            access.get_setup()
            access.validate_change(draft)
            access.draft_change(draft)
            access.list_changes(status="pending")
            access.get_change(self.CHANGE)
            access.explain_change_for_person(self.CHANGE, "user", "u-1", limit=5)
            access.explain_change_for_record(self.CHANGE, ENTITY)

        base = f"/api/admin/access/projects/{PROJECT}"
        assert [(method, path) for method, path, _ in seen] == [
            ("GET", f"{base}/setup"),
            ("POST", f"{base}/change-sets/validate"),
            ("POST", f"{base}/change-sets"),
            ("GET", f"{base}/change-sets"),
            ("GET", f"{base}/change-sets/{self.CHANGE}"),
            ("GET", f"{base}/change-sets/{self.CHANGE}/people/user/u-1"),
            ("GET", f"{base}/change-sets/{self.CHANGE}/records/{ENTITY}"),
        ]
        assert parse_qs(seen[3][2]) == {"status": ["pending"]}
        assert parse_qs(seen[5][2]) == {"limit": ["5"]}

    def test_who_sees_what_waits_for_the_live_read(self) -> None:
        bodies: list[dict] = []
        polls = {"count": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            if request.method == "POST":
                bodies.append(json.loads(request.content))
                return httpx.Response(202, json={"job_id": self.JOB})
            polls["count"] += 1
            status = "running" if polls["count"] < 2 else "succeeded"
            return httpx.Response(200, json={"job_id": self.JOB, "status": status})

        with client_for(handler) as client:
            job = client.access(PROJECT).who_sees_what(
                change_set_id=self.CHANGE, poll_seconds=0.001
            )

        assert job["status"] == "succeeded"
        assert bodies == [{"view": "summary", "change_set_id": self.CHANGE}]
        assert polls["count"] == 2

    def test_refuses_malformed_identifiers_before_sending(self) -> None:
        with client_for(lambda request: httpx.Response(500)) as client:
            with pytest.raises(AccessRequestError):
                client.access(PROJECT).get_change("not-a-uuid")
