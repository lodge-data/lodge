"""Reviewed data for the public manifest completeness contract.

Kept apart from the checker so the contract file stays readable: which path
prefixes are agent resource families, which frontend writes stay out of the
public API (each with its reason), which files issue writes through helpers the
scanner cannot follow, and which agent operations the frontend never calls.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from backend.api.public_contract import public_exclusions

#: Resource families an external agent works in. A route belongs to a family when its
#: path equals the prefix or continues it at a segment boundary. Reviewed constant:
#: widening it is a deliberate decision about what the manifest must cover.
AGENT_RESOURCE_FAMILIES: tuple[str, ...] = (
    "/api/ontology",
    "/api/admin/entity-types",
    "/api/admin/relationship-types",
    "/api/documents",
    "/api/projects",
    "/api/files",
    "/api/tables",
    "/api/data-tables",
    "/api/app-workspaces",
    "/api/spreadsheet-workspaces",
    "/api/publications",
    "/api/connectors",
    "/api/resolution",
    "/api/branches",
    "/api/input-requests",
    "/api/setup-requests",
)


def frontend_write_exclusions(
    operations: Iterable[Mapping[str, str]],
) -> dict[tuple[str, str], str]:
    """Project-write view of the shared manifest, not a second exclusion catalog.

    Read-only and platform controls remain reviewed by the global instruction
    contract. This frontend scanner requires calls only for its own write families.
    """
    return {
        (operation["method"].upper(), operation["path"]): operation["reason"]
        for operation in operations
        if operation["method"].upper() in {"POST", "PUT", "PATCH", "DELETE"}
        and any(
            operation["path"] == family or operation["path"].startswith(family + "/")
            for family in AGENT_RESOURCE_FAMILIES
        )
    }


REVIEWED_EXCLUSIONS = frontend_write_exclusions(public_exclusions())


#: Frontend call sites whose path is built by a helper the scanner cannot follow
#: (``apiFetch(path, ...)`` with ``path`` computed elsewhere). Keyed by file relative to
#: ``frontend/src``; the value is every write that file can issue, or ``[]`` when the
#: file only reaches routes outside ``AGENT_RESOURCE_FAMILIES`` (admin, notifications,
#: public embeds, presence). A new unresolvable call site in an unlisted file fails the
#: contract, so it cannot hide a write from review.
REVIEWED_INDIRECT_CALLS: dict[str, list[tuple[str, str]]] = {
    "modules/admin/AdminAssetRestore.tsx": [],
    "modules/admin/AdminTenantConfig.tsx": [],
    "modules/notifications/subscriptionsApi.ts": [],
    "modules/public-graph/PublicGraphExplorer.tsx": [],
    "modules/public-graph/usePublicGraphTelemetry.ts": [],
    "modules/research-agent/workspaces/useNetworkWorkspacePresence.ts": [],
    "modules/app-workspace/appApiBinaryBridge.ts": [
        ("POST", "/api/documents/upload"),
        ("POST", "/api/projects/{param}/files/upload"),
    ],
    "modules/app-workspace/publicAppAccess.ts": [
        ("PUT", "/api/app-workspaces/{param}/publication/access"),
        ("POST", "/api/app-workspaces/{param}/publication/access/test"),
        ("PUT", "/api/projects/{param}/external-apps/{param}/access"),
    ],
    "modules/research-agent/WorkspaceLauncher.tsx": [("POST", "/api/transforms")],
    "modules/workspace/useProjectWorkspaceCreateAction.ts": [("POST", "/api/transforms")],
    "modules/versions/api.ts": [
        ("POST", "/api/tables/{param}/versions"),
        ("POST", "/api/tables/{param}/versions/{param}/restore"),
        ("POST", "/api/documents/{param}/versions"),
        ("POST", "/api/documents/{param}/versions/{param}/restore"),
        ("POST", "/api/document-workspaces/{param}/versions"),
        ("POST", "/api/document-workspaces/{param}/versions/{param}/restore"),
        ("POST", "/api/transforms/{param}/versions"),
        ("POST", "/api/transforms/{param}/versions/{param}/restore"),
    ],
}


# Agent operations the frontend does not call (Lodge's UI removes records through
# the generic asset archive, and edits profiles one at a time), so the frontend
# scan cannot require them. External agents depend on each one.
AGENT_ONLY_OPERATIONS: dict[tuple[str, str], str] = {
    ("DELETE", "/api/ontology/entities/{entity_id}"): "remove an entity created in error",
    ("POST", "/api/ontology/entities/{entity_id}/restore"): "undo an entity removal",
    ("DELETE", "/api/ontology/relationships/{relationship_id}"): "remove one edge or interval",
    (
        "DELETE",
        "/api/ontology/entities/{entity_id}/timeseries/{property_name}/observations/"
        "{observation_id}",
    ): "remove one dated property entry",
    ("DELETE", "/api/ontology/operational-rules/{rule_id}"): "remove a rule",
    ("DELETE", "/api/ontology/operation-types/{operation_type_id}"): "remove an operation type",
    ("DELETE", "/api/documents/{document_id}"): "remove a document",
    ("DELETE", "/api/connectors/{connector_id}"): "disconnect a connector",
    ("DELETE", "/api/spreadsheet-workspaces/{workspace_id}"): "remove a spreadsheet",
    ("DELETE", "/api/admin/entity-types/{type_id}"): "remove a type created in error",
    ("DELETE", "/api/admin/relationship-types/{type_id}"): "remove a type created in error",
    ("POST", "/api/ontology/tabular/mappings/{mapping_id}/retire"): "stop a mapping",
    ("POST", "/api/ontology/entities/profiles/batch"): "edit many profiles in one call",
    ("GET", "/api/app-workspaces/{workspace_id}/files"): "read one app file",
    (
        "PUT",
        "/api/app-workspaces/{workspace_id}/publication/evidence-documents",
    ): "release the documents behind cited values to a published app's viewers",
}
