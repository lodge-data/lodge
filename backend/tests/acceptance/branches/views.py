"""Capture what the app shows, through the same HTTP endpoints the app calls.

``capture`` reads every surface of the scenario once, either as the branch (with
``X-Lodge-Branch-Id``) or as Main, and returns ``{surface: response}``.
``normalized`` applies the merge tolerance rules of
``backend.modules.project_branches.merge_views`` (the same rules the
post-merge verification of every real merge applies). ``library_freshness=False``
also drops the Library's ``last_materialized_at`` and ``staleness``, which the
"library freshness" subtest of ``test_merged_main_reads`` pins separately.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi.testclient import TestClient

from backend.modules.project_branches.merge_views import (
    DROPPED_KEYS,
    LIBRARY_FRESHNESS_KEYS,
    Normalizer,
    differences,
)
from backend.tests.acceptance.branches.scenario import Scenario

WINDOW = {"start": "2026-01-01T00:00:00Z", "end": "2026-02-01T00:00:00Z"}


def _get(client: TestClient, path: str, headers: dict[str, str], **params: Any) -> Any:
    lineage = path.endswith("/lineage")
    if lineage:
        # Compare complete graph contents; this is a semantic merge gate,
        # not a benchmark of the UI's one-second default under host load.
        params["max_ms"] = 5000
    response = client.get(path, params=params, headers=headers)
    body = response.json()
    if lineage and response.status_code == 200:
        assert not body["limits"]["time_limit_reached"], "Merge snapshot lineage timed out"
    return {"status": response.status_code, "body": body}


def entity_surfaces(
    client: TestClient, scenario: Scenario, headers: dict[str, str], entity_id: uuid.UUID
) -> dict[str, Any]:
    project = str(scenario.project.id)
    base = f"/api/ontology/entities/{entity_id}"
    return {
        "detail": _get(client, base, headers, project_id=project),
        "relationships": _get(client, f"{base}/relationships", headers, project_id=project),
        "timeseries": _get(client, f"{base}/timeseries", headers, project_id=project),
        "points": _get(client, f"{base}/timeseries/points", headers, project_id=project, **WINDOW),
        "timeline": _get(client, f"{base}/timeline", headers, project_id=project),
        "lineage": _get(
            client, f"/api/assets/entity/{entity_id}/lineage", headers, project_id=project
        ),
    }


def library_surfaces(
    client: TestClient, scenario: Scenario, headers: dict[str, str]
) -> dict[str, Any]:
    project = str(scenario.project.id)
    workspace = f"/api/projects/{project}/workspace"
    quiet = {"include_thumbnails": "false", "include_live": "false"}
    return {
        "workspace": _get(client, workspace, headers, **quiet),
        "workspace_search": _get(client, workspace, headers, q="Scouting", **quiet),
        "workspace_entities": _get(
            client, workspace, headers, kind="entity", sort="updated_at", **quiet
        ),
        "workspace_files": _get(client, workspace, headers, kind="file", **quiet),
        "workspace_files_archived": _get(
            client, workspace, headers, kind="file", include_archived="true", **quiet
        ),
        "entity_facets": _get(client, "/api/ontology/entities/facets", headers, project_id=project),
        "entity_page": _get(
            client,
            "/api/ontology/entities/page",
            headers,
            project_id=project,
            order_by="updated_at:desc",
            include_total="true",
        ),
        "entity_search": _get(
            client,
            "/api/ontology/entities/page",
            headers,
            project_id=project,
            search="Smith",
            include_total="true",
        ),
    }


def asset_surfaces(
    client: TestClient, scenario: Scenario, headers: dict[str, str]
) -> dict[str, Any]:
    project = str(scenario.project.id)
    return {
        "tables": _get(client, "/api/tables", headers, project_id=project),
        "tables_archived": _get(
            client, "/api/tables", headers, project_id=project, include_archived="true"
        ),
        "scouting_table": _get(client, f"/api/tables/{scenario.scouting_table_id}", headers),
        "archived_table": _get(client, f"/api/tables/{scenario.archived_table_id}", headers),
        "box_lineage": _get(
            client,
            f"/api/assets/datatable/{scenario.box_table_id}/lineage",
            headers,
            project_id=project,
        ),
        "file": _get(client, f"/api/projects/{project}/files/{scenario.file_id}", headers),
        "archived_file": _get(
            client, f"/api/projects/{project}/files/{scenario.archived_file_id}", headers
        ),
    }


def capture(client: TestClient, scenario: Scenario, *, branch: bool) -> dict[str, Any]:
    """Every surface's raw response, read as the branch or as Main."""

    headers = scenario.headers if branch else {}
    # The branch shows its working copy where Main shows the row it lands in.
    visible = {main: copy for copy, main in scenario.logical_ids.items()} if branch else {}
    entities = {
        **{f"player:{name}": entity_id for name, entity_id in scenario.players.items()},
        **{f"team:{name}": entity_id for name, entity_id in scenario.teams.items()},
    }
    view: dict[str, Any] = {}
    for label, entity_id in sorted(entities.items()):
        visible_id = visible.get(entity_id, entity_id)
        for surface, value in entity_surfaces(client, scenario, headers, visible_id).items():
            view[f"{label}/{surface}"] = value
    view.update(library_surfaces(client, scenario, headers))
    view.update(asset_surfaces(client, scenario, headers))
    return view


def normalized(
    view: dict[str, Any], scenario: Scenario, *, branch: bool, library_freshness: bool = False
) -> dict[str, Any]:
    dropped = DROPPED_KEYS
    if not library_freshness:
        dropped = dropped | LIBRARY_FRESHNESS_KEYS
    return Normalizer(
        logical_ids={str(copy): str(main) for copy, main in scenario.logical_ids.items()},
        stamped_ids=frozenset(str(main) for main in scenario.logical_ids.values()),
        stamped_types=frozenset(scenario.stamped_types),
        dropped=dropped,
        branch=branch,
    )(view)


__all__ = ["WINDOW", "Normalizer", "capture", "differences", "normalized"]
