"""Manifest endpoint tests."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.core.registry import all_workspace_modules
from backend.modules.assets.types import AssetKind

pytestmark = pytest.mark.integration


class TestAssetManifest:
    def test_unauth_is_401(self, client: TestClient) -> None:
        res = client.get("/api/manifest/assets")
        assert res.status_code == 401

    def test_returns_every_registered_kind(self, user_client: TestClient) -> None:
        res = user_client.get("/api/manifest/assets")
        assert res.status_code == 200, res.text
        body = res.json()
        kinds_in_response = {entry["kind"] for entry in body["assets"]}
        assert kinds_in_response == {k.value for k in AssetKind}

    def test_entries_carry_required_fields(self, user_client: TestClient) -> None:
        res = user_client.get("/api/manifest/assets")
        body = res.json()
        for entry in body["assets"]:
            assert isinstance(entry["kind"], str)
            assert isinstance(entry["display_name"], str) and entry["display_name"]
            assert isinstance(entry["display_plural"], str)
            assert isinstance(entry["icon"], str)
            assert "{asset_id}" in entry["route_template"]
            assert isinstance(entry["creatable"], bool)
            assert isinstance(entry["gallery_visible"], bool)
            assert isinstance(entry["is_workspace"], bool)

    def test_no_callables_or_classes_in_payload(self, user_client: TestClient) -> None:
        # Manifest is JSON over the wire; verify the serialized payload
        # is round-trippable (no Python-only objects leak through).
        res = user_client.get("/api/manifest/assets")
        body = res.json()
        for entry in body["assets"]:
            for key, value in entry.items():
                assert isinstance(value, (str, int, bool, list, dict, type(None))), (
                    f"asset {entry['kind']!r} has non-JSON value at {key}"
                )

    def test_network_mapping_routes_to_graph_surface(self, user_client: TestClient) -> None:
        res = user_client.get("/api/manifest/assets")
        body = res.json()
        entry = next(asset for asset in body["assets"] if asset["kind"] == "network_mapping")
        assert entry["route_template"] == (
            "/projects/{project_id}/network?source=mapping&id={asset_id}"
        )


class TestWorkspaceManifest:
    def test_unauth_is_401(self, client: TestClient) -> None:
        res = client.get("/api/manifest/workspaces")
        assert res.status_code == 401

    def test_returns_every_workspace_module(self, user_client: TestClient) -> None:
        res = user_client.get("/api/manifest/workspaces")
        assert res.status_code == 200, res.text
        body = res.json()
        kinds_in_response = {entry["workspace_kind"] for entry in body["workspaces"]}
        assert kinds_in_response == {m.workspace_kind for m in all_workspace_modules()}

    def test_entries_carry_workspace_fields(self, user_client: TestClient) -> None:
        res = user_client.get("/api/manifest/workspaces")
        body = res.json()
        for entry in body["workspaces"]:
            assert isinstance(entry["workspace_kind"], str)
            assert isinstance(entry["workspace_type"], str)
            assert isinstance(entry["hub_page_key"], str)
            assert isinstance(entry["badge_color"], str)
            assert isinstance(entry["chat_seedable"], bool)
            assert isinstance(entry["consumed_asset_kinds"], list)
            assert isinstance(entry["produced_asset_kinds"], list)
            assert entry["is_workspace"] is True

    def test_publication_is_not_creatable(self, user_client: TestClient) -> None:
        res = user_client.get("/api/manifest/workspaces")
        body = res.json()
        pub = next(
            (w for w in body["workspaces"] if w["workspace_kind"] == "publication"),
            None,
        )
        assert pub is not None
        assert pub["creatable"] is False
        # Publications have no agent capability — read-only viewer.
        assert pub["capability_label"] is None

    def test_workspace_kinds_and_types_match(self, user_client: TestClient) -> None:
        res = user_client.get("/api/manifest/workspaces")
        body = res.json()
        assert all(
            workspace["workspace_kind"] == workspace["workspace_type"]
            for workspace in body["workspaces"]
        )
