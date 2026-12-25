"""Sacred contract: every read a published app can make has a public serving path.

A published app runs the same SDK and the same embedded network pane as the
App Workspace preview, but its reads go to ``/api/public-apps/{token}/...``,
which serves only what ``backend.api.public_apps.catalog`` declares. When the
SDK, the workspace bridges or the pane gained a read the catalog did not, the
app worked inside Lodge and broke in public ("This read is not available in a
public app", a map that never connected).

So every call those three make (extracted statically, see
``public_app_read_sources``) must match a public read, method included, or be
in ``REVIEWED_EXCLUSIONS`` with a reason. Removing a public read, or adding an
SDK or pane read without one, fails here. The exclusion list and the reviewed
indirect calls are checked for rot in both directions.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable, Mapping
from pathlib import Path

import pytest
from fastapi.routing import APIRoute

sys.path.insert(0, str(Path(__file__).parent))
from public_app_read_sources import (  # noqa: E402
    PLACEHOLDER,
    bridge_calls,
    embed_calls,
    sdk_calls,
)
from public_app_reviewed_reads import (  # noqa: E402
    REVIEWED_EXCLUSIONS,
    REVIEWED_INDIRECT_CALLS,
)

from backend.api.public_apps import public_router  # noqa: E402
from backend.api.public_apps.catalog import public_read_routes  # noqa: E402
from backend.api.public_apps.operations import operation_routes  # noqa: E402

pytestmark = pytest.mark.contract

Call = tuple[str, str]


def _route_pattern(source_path: str) -> re.Pattern[str]:
    parts = []
    for segment in source_path.strip("/").split("/"):
        if segment == "{run_id}":
            # The run handler accepts UUIDs. Its detail route cannot serve
            # static workflow controls such as comparison or pending-count.
            parts.append(r"(?:[0-9a-fA-F-]{36}|\{param\})")
        elif re.fullmatch(r"\{[a-z_]+:path\}", segment):
            parts.append(".+")
        else:
            parts.append(
                "".join(
                    "[^/]+" if re.fullmatch(r"\{[a-z_]+\}", piece) else re.escape(piece)
                    for piece in re.split(r"(\{[a-z_]+\})", segment)
                    if piece
                )
            )
    return re.compile("/" + "/".join(parts))


def find_gaps(
    calls: Iterable[Call],
    routes: Iterable[Mapping[str, str]],
    exclusions: Mapping[Call, str],
) -> dict[str, list[str]]:
    """Pure checker: calls with no public route, and exclusions that rotted."""

    served = [(route["method"], _route_pattern(route["source_path"])) for route in routes]

    def is_served(method: str, path: str) -> bool:
        return any(m == method and pattern.fullmatch(path) for m, pattern in served)

    called = set(calls)
    missing = sorted(
        f"{method} {path}"
        for method, path in called
        if not is_served(method, path) and (method, path) not in exclusions
    )
    stale = []
    for (method, path), reason in sorted(exclusions.items()):
        if (method, path) not in called:
            stale.append(f"{method} {path}: nothing calls it any more, drop the exclusion")
        elif is_served(method, path):
            stale.append(f"{method} {path}: now served publicly, drop the exclusion")
        elif not reason.strip():
            stale.append(f"{method} {path}: exclusion has no reason")
    return {"missing": missing, "stale_exclusions": stale}


def _unresolved_key(description: str) -> str:
    return description.split(": ", 1)[0]


def _all_calls() -> tuple[set[Call], list[str]]:
    sdk, sdk_unresolved = sdk_calls()
    embed, embed_unresolved = embed_calls()
    calls = sdk | bridge_calls() | embed
    problems = []
    unresolved_keys = {_unresolved_key(item) for item in [*sdk_unresolved, *embed_unresolved]}
    for item in [*sdk_unresolved, *embed_unresolved]:
        if _unresolved_key(item) not in REVIEWED_INDIRECT_CALLS:
            problems.append(f"unreviewed indirect call {item!r}")
    for key, routes in REVIEWED_INDIRECT_CALLS.items():
        if key not in unresolved_keys:
            problems.append(f"{key}: no indirect call left, drop it from REVIEWED_INDIRECT_CALLS")
        calls |= set(routes)
    return calls, problems


def test_every_sdk_bridge_and_embed_read_has_a_public_serving_path() -> None:
    calls, problems = _all_calls()
    gaps = find_gaps(calls, public_read_routes() + operation_routes(), REVIEWED_EXCLUSIONS)
    report = [
        *problems,
        *(f"no public serving path: {item}" for item in gaps["missing"]),
        *gaps["stale_exclusions"],
    ]
    assert not report, (
        "Serve each read from backend/api/public_apps (ontology.py / network.py), or add it "
        "to public_app_reviewed_reads.REVIEWED_EXCLUSIONS with the reason a visitor may "
        "not make it:\n" + "\n".join(report)
    )


def test_extraction_sees_the_reads_this_contract_exists_for() -> None:
    """A scanner that silently found nothing would pass every other test."""

    calls, _ = _all_calls()
    for expected in (
        ("GET", "/network/entity-scores"),
        ("GET", "/network/entity/{param}/brief"),
        ("GET", "/network/graph/binary"),
        ("GET", "/realtime/projects/{param}/operational-map/events"),
        ("POST", "/network/geo/object-states"),
        ("POST", "/ontology/entities/page"),
        ("GET", "/admin/entity-types"),
    ):
        assert expected in calls, expected


def test_removing_a_public_read_opens_a_gap() -> None:
    routes = public_read_routes()
    without = [r for r in routes if r["source_path"] != "/network/entity-scores"]
    assert len(without) == len(routes) - 1
    gaps = find_gaps({("GET", "/network/entity-scores")}, without, {})
    assert gaps["missing"] == ["GET /network/entity-scores"]
    # A read served only as a GET does not cover the POST form of the same path.
    assert find_gaps({("POST", "/network/entity-scores")}, routes, {})["missing"]


def test_exclusions_rot_in_both_directions() -> None:
    routes = public_read_routes()
    served_call = ("GET", "/network/search")
    gaps = find_gaps({served_call}, routes, {served_call: "reason"})
    assert gaps["stale_exclusions"] == [
        "GET /network/search: now served publicly, drop the exclusion"
    ]
    gone = ("GET", "/no/longer/called")
    assert find_gaps(set(), routes, {gone: "reason"})["stale_exclusions"]


def test_single_run_detail_does_not_cover_unpublished_workflow_controls() -> None:
    routes = operation_routes()
    assert find_gaps({("GET", "/ontology/operation-runs/{param}")}, routes, {})["missing"] == []
    assert find_gaps({("GET", "/ontology/operation-runs/pending-count")}, routes, {})["missing"]


def test_every_manifest_route_is_registered_on_the_public_router() -> None:
    registered = {
        (method, route.path)
        for route in public_router.routes
        if isinstance(route, APIRoute)
        for method in route.methods
    }
    for route in public_read_routes() + operation_routes():
        assert (route["method"], f"/public-apps/{{token}}{route['path']}") in registered, route
        assert PLACEHOLDER not in route["source_path"], route
