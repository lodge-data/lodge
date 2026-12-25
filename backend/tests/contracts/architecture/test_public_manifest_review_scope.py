"""The frontend write scanner and global MCP catalog have different scopes."""

import pytest

from backend.api.public_contract import public_exclusions
from backend.tests.contracts.architecture.public_manifest_reviewed_routes import (
    REVIEWED_EXCLUSIONS,
    frontend_write_exclusions,
)
from backend.tests.contracts.architecture.test_public_manifest_completeness_contract import (
    find_gaps,
)

pytestmark = pytest.mark.contract


def test_frontend_scope_keeps_project_writes_without_requiring_platform_or_read_calls():
    operations = [
        {"method": method, "path": path, "reason": reason}
        for method, path, reason in [
            ("post", "/api/projects", "Project creation control"),
            ("delete", "/api/projects/{project_id}", "Project deletion control"),
            ("get", "/api/projects/{project_id}", "Read control"),
            ("post", "/api/admin/platform/model-qualifications", "Platform control"),
            ("post", "/api/projects-other", "Different resource family"),
        ]
    ]
    assert frontend_write_exclusions(operations) == {
        ("POST", "/api/projects"): "Project creation control",
        ("DELETE", "/api/projects/{project_id}"): "Project deletion control",
    }


def test_platform_certification_exclusions_remain_in_the_canonical_mcp_manifest():
    operations = public_exclusions()
    platform = {
        (operation["method"].upper(), operation["path"])
        for operation in operations
        if operation["path"].startswith("/api/admin/platform/model-")
    }
    assert ("POST", "/api/admin/platform/model-qualifications") in platform
    assert ("GET", "/api/admin/platform/model-qualifications/{job_id}") in platform
    assert all(operation["reason"].strip() for operation in operations)
    assert platform.isdisjoint(REVIEWED_EXCLUSIONS)
    assert REVIEWED_EXCLUSIONS == frontend_write_exclusions(operations)


def test_uncalled_project_write_exclusions_still_fail_the_stale_guard():
    exclusions = frontend_write_exclusions(
        [
            {"method": "post", "path": "/api/projects/{id}/unused", "reason": "Retired control"},
        ]
    )
    gaps = find_gaps([], [("POST", "/api/projects/{id}/unused")], [], exclusions)
    assert gaps["missing"] == []
    assert "frontend no longer calls it" in gaps["stale_exclusions"][0]
