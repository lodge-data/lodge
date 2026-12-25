"""Connector API tests."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.tests.api.pipelines.connectors_helpers import *  # noqa: F403


class TestOAuthNextRedirect:
    """Regression test for the open-redirect surface on the `next` query
    param of connector OAuth authorize. The backslash variant is the
    classic bypass that was explicitly called out by the security review."""

    @pytest.mark.parametrize(
        "next_value",
        [
            "//evil.com",
            "/\\evil.com",
            "https://evil.com/steal",
        ],
        ids=["protocol_relative", "backslash_bypass", "absolute_url"],
    )
    def test_malicious_next_rejected(self, admin_client: TestClient, project, next_value: str):
        response = admin_client.get(
            "/api/connectors/oauth/google_drive/authorize",
            params={"project_id": str(project.id), "next": next_value},
            follow_redirects=False,
        )
        assert response.status_code == 400

    def test_valid_relative_next_accepted(self, admin_client: TestClient, project):
        # Without Drive OAuth creds the valid-next path either 307s into
        # Google's auth URL (happy path, creds stubbed) or 503s (creds
        # missing). Both prove validation passed; what matters is the
        # next wasn't rejected with 400.
        response = admin_client.get(
            "/api/connectors/oauth/google_drive/authorize",
            params={"project_id": str(project.id), "next": "/admin/connectors"},
            follow_redirects=False,
        )
        assert response.status_code in (307, 503), (
            f"Valid next produced unexpected status: {response.status_code} {response.text}"
        )

    def test_non_oauth_source_rejected_by_registry(
        self,
        admin_client: TestClient,
        project: Project,
    ):
        response = admin_client.get(
            "/api/connectors/oauth/s3/authorize",
            params={"project_id": str(project.id), "next": "/admin/connectors"},
            follow_redirects=False,
        )
        assert response.status_code == 400
        assert "does not support OAuth" in response.json()["detail"]
