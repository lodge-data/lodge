from starlette.requests import Request

from backend.core.middleware.project_branch_context import (
    _allows_branch_query,
    _is_branch_lifecycle_path,
)


def _request(path: str, *, method: str = "GET") -> Request:
    return Request({"type": "http", "method": method, "path": path, "headers": []})


def test_held_branch_control_plane_remains_reachable() -> None:
    for path in (
        "/api/admin/pipelines/branches",
        "/api/admin/pipelines/branches/switch-lock",
        "/api/admin/pipelines/branches/stop-agents",
        "/api/admin/pipelines/branches/00000000-0000-0000-0000-000000000001/changes",
        "/api/admin/pipelines/branch-runs/00000000-0000-0000-0000-000000000002",
        "/api/admin/pipelines/branch-runs/00000000-0000-0000-0000-000000000002/cancel",
    ):
        assert _is_branch_lifecycle_path(path), path


def test_held_branch_catalog_exemption_is_read_only() -> None:
    path = "/api/admin/pipelines/branches"
    assert _is_branch_lifecycle_path(path, "HEAD")
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert not _is_branch_lifecycle_path(path, method)


def test_held_branch_data_and_mutation_paths_remain_closed() -> None:
    for path in (
        "/api/projects/00000000-0000-0000-0000-000000000001/entities",
        "/api/admin/pipelines/branches/00000000-0000-0000-0000-000000000001/changes/"
        "00000000-0000-0000-0000-000000000002",
    ):
        assert not _is_branch_lifecycle_path(path), path


def test_branch_query_is_limited_to_safe_native_file_reads() -> None:
    path = (
        "/api/projects/00000000-0000-0000-0000-000000000001/files/"
        "00000000-0000-0000-0000-000000000002/content"
    )
    assert _allows_branch_query(_request(path))
    assert _allows_branch_query(_request(path, method="HEAD"))
    assert not _allows_branch_query(_request(path, method="POST"))
    assert not _allows_branch_query(_request(path.removesuffix("/content")))
