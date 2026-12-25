"""Sacred contract: the public API manifest covers every agent-relevant write the UI makes.

MCP tools and the SDKs are generated from ``backend/api/public_api_manifest.json``.
An external agent can therefore do only what the manifest lists. The product's own
frontend is the ground truth for what a user can do to project data, so any
project-data write route the frontend calls must be either in the manifest or in
``REVIEWED_EXCLUSIONS`` with a real reason (admin-only, session-only by design,
UI-only state). The exclusion list is checked for rot in both directions.

Frontend calls are extracted statically (see ``extract_frontend_calls``). The
checker itself (``find_gaps``) is a pure function over its inputs.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract

_REPO = Path(__file__).resolve().parents[4]
_FRONTEND_SRC = _REPO / "frontend" / "src"
WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE")
_PLACEHOLDER = "{param}"

sys.path.insert(0, str(Path(__file__).parent))
from public_manifest_frontend_calls import (  # noqa: E402
    extract_calls_from_source,
    extract_frontend_calls,
)
from public_manifest_reviewed_routes import (  # noqa: E402
    AGENT_ONLY_OPERATIONS,
    AGENT_RESOURCE_FAMILIES,
    REVIEWED_EXCLUSIONS,
)


def _normalise_route(path: str) -> str:
    return re.sub(r"\{[^{}]+\}", _PLACEHOLDER, path)


def in_family(path: str) -> bool:
    return any(path == f or path.startswith(f + "/") for f in AGENT_RESOURCE_FAMILIES)


# ---------------------------------------------------------------------------
# Frontend extraction
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Route matching and the checker
# ---------------------------------------------------------------------------


def _segment_matches(mine: str, theirs: str, previous_was_placeholder: bool) -> int:
    """Score one path segment: 2 exact, 1 param, 0 loose dynamic-to-literal, -1 no match."""
    if mine == theirs:
        return 2
    if theirs.startswith("{") and theirs.endswith("}"):
        return 1
    if _PLACEHOLDER not in mine:
        return -1
    if mine == _PLACEHOLDER:
        # ``/x/${id}/${action}``: the trailing dynamic segment names a sibling literal route.
        return 0 if previous_was_placeholder else -1
    pattern = "".join(
        ".+" if part == _PLACEHOLDER else re.escape(part)
        for part in re.split(r"(\{param\})", mine)
        if part
    )
    return 0 if re.fullmatch(pattern, theirs) else -1


def resolve_call_to_routes(
    method: str, path: str, routes: Iterable[tuple[str, str]]
) -> list[tuple[str, str]]:
    """Every declared route a normalised frontend call can reach, best match tier only."""
    segments = path.strip("/").split("/")
    best_score: tuple[int, int] | None = None
    best: list[tuple[str, str]] = []
    for route_method, route_path in routes:
        if route_method != method:
            continue
        route_segments = route_path.strip("/").split("/")
        if len(route_segments) != len(segments):
            continue
        scores = []
        previous_placeholder = False
        for mine, theirs in zip(segments, route_segments, strict=True):
            scores.append(_segment_matches(mine, theirs, previous_placeholder))
            previous_placeholder = mine == _PLACEHOLDER
        if min(scores) < 0:
            continue
        rank = (min(scores), sum(scores))
        if best_score is None or rank > best_score:
            best_score, best = rank, [(route_method, route_path)]
        elif rank == best_score:
            best.append((route_method, route_path))
    return best


def resolve_call_to_route(
    method: str, path: str, routes: Iterable[tuple[str, str]]
) -> tuple[str, str] | None:
    found = resolve_call_to_routes(method, path, routes)
    return found[0] if found else None


def find_gaps(
    frontend_calls: Iterable[tuple[str, str]],
    app_routes: Iterable[tuple[str, str]],
    manifest: Iterable[tuple[str, str]],
    exclusions: Mapping[tuple[str, str], str],
) -> dict[str, list[str]]:
    """Pure checker. Returns problem lists keyed by kind (all empty means the contract holds)."""
    routes = sorted({(m.upper(), p) for m, p in app_routes if m.upper() in WRITE_METHODS})
    manifest_keys = {(m.upper(), _normalise_route(p)) for m, p in manifest}
    route_set = set(routes)
    called: set[tuple[str, str]] = set()
    for method, path in frontend_calls:
        called.update(resolve_call_to_routes(method, path, routes))
    missing = sorted(
        route
        for route in called
        if in_family(route[1])
        and (route[0], _normalise_route(route[1])) not in manifest_keys
        and route not in exclusions
    )
    stale = []
    for key, reason in sorted(exclusions.items()):
        if key not in route_set:
            stale.append(f"{key[0]} {key[1]}: route no longer exists ({reason})")
        elif (key[0], _normalise_route(key[1])) in manifest_keys:
            stale.append(f"{key[0]} {key[1]}: now in the manifest, drop the exclusion")
        elif key not in called:
            stale.append(f"{key[0]} {key[1]}: frontend no longer calls it, drop the exclusion")
        elif not in_family(key[1]):
            stale.append(f"{key[0]} {key[1]}: outside AGENT_RESOURCE_FAMILIES, drop the exclusion")
        elif not reason.strip():
            stale.append(f"{key[0]} {key[1]}: exclusion has no reason")
    return {
        "missing": [f"{m} {p}" for m, p in missing],
        "stale_exclusions": stale,
    }


def _app_write_routes() -> list[tuple[str, str]]:
    from fastapi.routing import APIRoute

    from backend.main import app

    return [
        (method, route.path)
        for route in app.routes
        if isinstance(route, APIRoute)
        for method in route.methods
        if method in WRITE_METHODS
    ]


def _manifest_operations() -> list[tuple[str, str]]:
    from backend.api.public_contract import public_operations

    return [(op["method"], op["path"]) for op in public_operations()]


def _report(gaps: dict[str, list[str]]) -> str:
    lines = []
    if gaps["missing"]:
        lines.append(
            "Write routes the Lodge frontend calls but external agents cannot reach.\n"
            "Add each to backend/api/public_api_manifest.json (with scopes), or add it to\n"
            "REVIEWED_EXCLUSIONS with a real reason:"
        )
        lines += [f"  {item}" for item in gaps["missing"]]
    if gaps["stale_exclusions"]:
        lines.append("Stale REVIEWED_EXCLUSIONS entries:")
        lines += [f"  {item}" for item in gaps["stale_exclusions"]]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


def test_every_frontend_project_write_is_in_the_public_manifest_or_reviewed() -> None:
    calls, _ = extract_frontend_calls()
    gaps = find_gaps(calls, _app_write_routes(), _manifest_operations(), REVIEWED_EXCLUSIONS)
    assert not any(gaps.values()), "\n" + _report(gaps)


def test_agent_only_operations_stay_in_the_manifest() -> None:
    manifest = {(method.upper(), path) for method, path in _manifest_operations()}
    missing = sorted(set(AGENT_ONLY_OPERATIONS) - manifest)
    assert not missing, f"agent operations left the public manifest: {missing}"


def test_extractor_sees_the_frontend() -> None:
    """A broken scanner would make the contract vacuously green."""
    calls, unresolved = extract_frontend_calls()
    routes = _app_write_routes()
    resolved = {r for m, p in calls for r in resolve_call_to_routes(m, p, routes)}
    assert ("POST", "/api/ontology/entities") in resolved
    assert len(resolved) > 150, len(resolved)
    assert len(unresolved) < 60, "\n".join(unresolved)


def test_removing_a_manifest_entry_is_reported() -> None:
    calls, _ = extract_frontend_calls()
    routes = _app_write_routes()
    manifest = _manifest_operations()
    target = ("POST", "/api/ontology/entities")
    assert target in {(m.upper(), p) for m, p in manifest}, "fixture route left the manifest"
    reduced = [(m, p) for m, p in manifest if (m.upper(), p) != target]
    before = find_gaps(calls, routes, manifest, REVIEWED_EXCLUSIONS)
    after = find_gaps(calls, routes, reduced, REVIEWED_EXCLUSIONS)
    assert "POST /api/ontology/entities" not in before["missing"]
    assert "POST /api/ontology/entities" in after["missing"]


def test_stale_exclusions_are_reported() -> None:
    routes = [("POST", "/api/ontology/entities"), ("DELETE", "/api/projects/{project_id}")]
    calls = {("DELETE", "/api/projects/{param}")}
    manifest = [("POST", "/api/ontology/entities")]
    exclusions = {
        ("DELETE", "/api/projects/{project_id}"): "reason",
        ("POST", "/api/ontology/entities"): "now in manifest",
        ("POST", "/api/ontology/gone"): "route removed",
    }
    gaps = find_gaps(calls, routes, manifest, exclusions)
    assert gaps["missing"] == []
    joined = "\n".join(gaps["stale_exclusions"])
    assert "now in the manifest" in joined
    assert "no longer exists" in joined
    assert "DELETE /api/projects" not in joined


def test_extractor_handles_template_literals_and_helpers() -> None:
    source = """
    const base = `/projects/${pid}/files`;
    apiFetch(`/ontology/entities/${id}`, { method: "DELETE" });
    apiFetch<Foo>(
      `/ontology/entities/${id}/restore?force=${f}`,
      { method: "POST", body: "{}" },
    );
    apiFetch(`${base}/${fid}`, { method: "PATCH" });
    apiFetch("/ontology/entities", { headers: {} });
    """
    calls, unresolved = extract_calls_from_source(source)
    assert calls == {
        ("DELETE", "/api/ontology/entities/{param}"),
        ("POST", "/api/ontology/entities/{param}/restore"),
        ("PATCH", "/api/projects/{param}/files/{param}"),
    }
    assert unresolved == []


def test_extractor_follows_same_file_request_init_helpers() -> None:
    """``apiFetch(path, json(body))`` writes are checked like literal ``method`` calls."""
    source = """
    const base = (projectId: string) => `/projects/${projectId}/library`;
    const json = (body: unknown): RequestInit => ({
      method: "POST",
      body: JSON.stringify(body),
    });
    function put(body: unknown): RequestInit {
      return { method: "PUT", body: JSON.stringify(body) };
    }
    apiFetch(`${base(pid)}/folders`, json({ name }));
    apiFetch(`${base(pid)}/folders/paths`, { ...json({ paths }), signal });
    apiFetch(`/settings/${id}`, put(value));
    apiFetch(`${base(pid)}/tree`, { signal });
    apiFetch(`/reports/${id}`).then((res) => res.json());
    """
    calls, unresolved = extract_calls_from_source(source)
    assert calls == {
        ("POST", "/api/projects/{param}/library/folders"),
        ("POST", "/api/projects/{param}/library/folders/paths"),
        ("PUT", "/api/settings/{param}"),
    }
    assert unresolved == []


def test_library_helper_writes_are_visible_to_the_contract() -> None:
    calls, _ = extract_frontend_calls()
    routes = _app_write_routes()
    resolved = {r for m, p in calls for r in resolve_call_to_routes(m, p, routes)}
    for route in (
        ("POST", "/api/projects/{project_id}/library/folders"),
        ("POST", "/api/projects/{project_id}/library/move"),
        ("POST", "/api/projects/{project_id}/library/trash"),
        ("POST", "/api/projects/{project_id}/library/stars"),
        ("POST", "/api/projects/{project_id}/library/transfers"),
    ):
        assert route in resolved, route


def test_extractor_follows_named_request_init():
    calls, unresolved = extract_calls_from_source("""
    const init: RequestInit = { method: "POST", body: JSON.stringify({keys}) };
    apiFetch(`/projects/${id}/activity/run-health/attention/dismiss`, init);
    apiFetch(`/projects/${id}/activity/run-health/attention/restore`, init);
    apiFetch(`/projects/${id}/activity/run-health`);
    """)
    assert calls == {
        ("POST", "/api/projects/{param}/activity/run-health/attention/dismiss"),
        ("POST", "/api/projects/{param}/activity/run-health/attention/restore"),
    }
    assert unresolved == []
