"""Reviewed data for the public-app read parity contract.

Every call the SDK, the App Workspace bridges and the embedded network pane
make (``public_app_read_sources``) must be served to a published app or listed
here with the reason it is not. A reason names what the route is (a write,
the operations plane, source documents, a Lodge member's own records), never
"later". The contract checks this list for rot in both directions.
"""

from __future__ import annotations

_WRITE = "a direct graph or system write; public apps change data through governed operations"
_OPERATIONS = (
    "workflow administration or bulk controls outside the authenticated app operation transport"
)
_SOURCES = (
    "source documents and provenance: visitors see entities, not the project's documents, "
    "files, tables or curation trail (as the entity read withholds its sources)"
)
_MEMBER = "a Lodge member's own records or session; a visitor has no Lodge identity"
_APP_MEMBER = (
    "an App Workspace action taken as the signed-in Lodge member (the route requires "
    "get_current_user); a published app's visitor has no Lodge identity to act as"
)
_AUTHORING = (
    "project authoring for members and agents (ontology catalog, functions, mapping "
    "runs); a published app reads the ontology it was built on, it does not change it"
)
_MAPPING = (
    "a mapping source draws raw table rows outside the ontology's policies, so it has no "
    "public form; a published app's map draws ontology sources"
)

#: (method, path) the SDK, a bridge or the pane calls that no public route serves.
REVIEWED_EXCLUSIONS: dict[tuple[str, str], str] = {
    (
        "GET",
        "/connectors/{param}/credentials",
    ): "native connector credential repair; refused by both frame transports",
    (
        "POST",
        "/connectors/{param}/credentials",
    ): "native connector credential repair; refused by both frame transports",
    (
        "GET",
        "/connectors/accounts/{param}/credentials",
    ): "native account credential repair; refused by both frame transports",
    (
        "POST",
        "/connectors/accounts/{param}/credentials",
    ): "native account credential repair; refused by both frame transports",
    # Writes.
    ("POST", "/ontology/entities"): _WRITE,
    ("POST", "/projects/{param}/files/upload"): _WRITE,
    ("POST", "/documents/upload"): _WRITE,
    ("POST", "/app-workspaces/capabilities"): (
        "capability calls run governed tools as a Lodge member; not a read"
    ),
    ("POST", "/network/graph/projection/recompute"): _WRITE,
    ("POST", "/network/graph/binary/artifact-requests/{param}/retry"): _WRITE,
    ("POST", "/network/geo/space-time-search"): _WRITE + " (starts a durable search run)",
    ("POST", "/network/geo/space-time-search/{param}/cancel"): _WRITE,
    ("GET", "/network/geo/space-time-search/{param}"): (
        "the status of a search run, which only a member can start"
    ),
    ("POST", "/network/geo/spatial-clip"): _WRITE + " (materializes a table)",
    ("POST", "/network/site-models/{param}"): _WRITE,
    ("POST", "/network/site-models/{param}/{param}"): _WRITE,
    ("POST", "/network/site-models/{param}/reconstruction-revisions"): _WRITE,
    ("POST", "/admin/entity-types"): _WRITE,
    ("PATCH", "/admin/entity-types/{param}"): _WRITE,
    ("POST", "/admin/entity-types/{param}/{param}"): _WRITE,
    ("POST", "/admin/entity-types/{param}/place-geometry"): _WRITE,
    ("POST", "/assets/{param}/{param}/avatar"): _WRITE,
    ("DELETE", "/assets/{param}/{param}/avatar"): _WRITE,
    ("PATCH", "/assets/{param}/{param}/name"): _WRITE,
    ("POST", "/assets/{param}/{param}/archive"): _WRITE,
    ("POST", "/assets/model/{param}/archive"): _WRITE,
    ("POST", "/assets/{param}/{param}/restore"): _WRITE,
    ("POST", "/citations"): _WRITE,
    ("PATCH", "/citations/{param}"): _WRITE,
    ("DELETE", "/citations/{param}"): _WRITE,
    ("POST", "/citations/{param}/corrections"): _WRITE,
    ("DELETE", "/publications/{param}"): _WRITE,
    ("POST", "/network/workspaces"): _WRITE,
    ("DELETE", "/network/workspaces/{param}"): _WRITE,
    ("POST", "/realtime/sessions"): _WRITE + " (collaborative editing session)",
    ("POST", "/realtime/documents/{param}/checkpoint"): _WRITE,
    # Workflow administration and bulk controls require the native Lodge surface.
    ("GET", "/ontology/operation-runs/comparison"): _OPERATIONS,
    ("GET", "/ontology/operation-runs/for-pipeline-run"): _OPERATIONS,
    ("GET", "/ontology/operation-runs/pending-count"): _OPERATIONS,
    ("GET", "/ontology/operation-runs/{param}/email-preview"): _OPERATIONS,
    ("GET", "/ontology/operation-runs/{param}/provenance"): _OPERATIONS,
    ("GET", "/ontology/entities/{param}/lifecycle"): (
        _OPERATIONS + " (an entity's lifecycle carries its operation runs)"
    ),
    ("POST", "/ontology/operation-runs/bulk-review"): _OPERATIONS,
    ("POST", "/ontology/operation-runs/{param}"): _OPERATIONS,
    ("POST", "/ontology/operation-runs/{param}/{param}"): _OPERATIONS,
    ("PATCH", "/ontology/operation-runs/{param}"): _OPERATIONS,
    ("PATCH", "/ontology/operation-runs/{param}/connection"): _OPERATIONS,
    # Source documents and provenance.
    ("GET", "/assets/{param}/{param}/lineage"): _SOURCES,
    ("GET", "/assets/{param}/{param}/citations"): _SOURCES,
    ("GET", "/assets/{param}/{param}/upstream-evidence"): _SOURCES,
    ("GET", "/assets/{param}/{param}/dependency-impact"): _SOURCES,
    ("GET", "/assets/{param}/{param}/trace"): _SOURCES,
    ("GET", "/ontology/{param}/{param}/properties/{param}/provenance"): _SOURCES,
    ("GET", "/search/assets"): _SOURCES,
    ("POST", "/documents/{param}/verify-quote"): _SOURCES,
    ("GET", "/tables"): _SOURCES,
    ("GET", "/tables/{param}/preview"): _SOURCES,
    ("GET", "/tables/{param}"): _SOURCES,
    ("GET", "/tables/{param}/source-row"): _SOURCES,
    ("GET", "/tables/{param}/transactions"): _SOURCES,
    ("GET", "/tables/{param}/derived-from"): _SOURCES,
    ("GET", "/ontology/tabular/mappings/{param}"): _MAPPING,
    ("GET", "/projects/{param}/files/{param}/storyboard"): _SOURCES,
    ("GET", "/projects/{param}/files/{param}/storyboard/{param}"): _SOURCES,
    ("GET", "/projects/{param}/videos"): _SOURCES,
    ("GET", "/projects/{param}/videos/{param}"): _SOURCES,
    ("GET", "/publications/{param}"): _SOURCES,
    ("GET", "/publications/{param}/lineage"): _SOURCES,
    ("GET", "/citations/edge-types"): _SOURCES,
    # A member's records.
    ("GET", "/auth/me"): (
        _MEMBER + " (the public host answers the frame's identity probe with no user)"
    ),
    ("GET", "/app-workspaces/{param}"): (
        _MEMBER + " (the workspace record; a published app is its bundle)"
    ),
    ("GET", "/network/workspaces"): _MEMBER + " (saved network views)",
    ("GET", "/network/workspaces/{param}"): _MEMBER + " (saved network views)",
    # App Workspace file uploads and pipeline triggers (sdks/typescript
    # file_uploads.ts, pipelines.ts) run as the signed-in member.
    ("GET", "/projects/{param}/files/upload/limits"): _APP_MEMBER,
    ("GET", "/projects/{param}/files/upload/sessions"): _APP_MEMBER,
    ("POST", "/projects/{param}/files/upload/sessions"): _APP_MEMBER,
    ("GET", "/projects/{param}/files/upload/sessions/{param}"): _APP_MEMBER,
    ("GET", "/projects/{param}/files/upload/sessions/{param}/checksums"): _APP_MEMBER,
    ("POST", "/projects/{param}/files/upload/sessions/{param}/finalize"): _APP_MEMBER,
    ("GET", "/projects/{param}/pipeline-triggers"): _APP_MEMBER,
    ("POST", "/projects/{param}/pipeline-triggers/{param}/{param}/runs"): _APP_MEMBER,
    ("GET", "/projects/{param}/pipeline-runs"): _APP_MEMBER,
    ("GET", "/projects/{param}/pipeline-runs/{param}"): _APP_MEMBER,
    ("POST", "/projects/{param}/pipeline-runs/{param}/cancel"): _APP_MEMBER,
    # Project authoring: the ontology catalog, functions and mapping runs.
    ("GET", "/ontology/catalog"): _AUTHORING,
    ("GET", "/ontology/functions/by-definition/{param}"): _AUTHORING,
    ("PATCH", "/ontology/functions/{param}"): _AUTHORING,
    ("PATCH", "/ontology/functions/{param}/source"): _AUTHORING,
    ("POST", "/ontology/functions/{param}/dry-run"): _AUTHORING,
    ("PATCH", "/ontology/function-package-requests/{param}"): _AUTHORING,
    ("POST", "/ontology/tabular/mappings/{param}/materialize"): _AUTHORING,
    ("POST", "/ontology/tabular/mappings/{param}/purge-runs"): _AUTHORING,
    ("GET", "/ontology/tabular/materialization-runs/{param}"): _AUTHORING,
    ("POST", "/ontology/tabular/materialization-runs/{param}/cancel"): _AUTHORING,
    ("GET", "/ontology/tabular/mapping-purge-runs/{param}"): _AUTHORING,
    ("POST", "/ontology/tabular/mapping-purge-runs/{param}/cancel"): _AUTHORING,
    ("POST", "/ontology/tabular/proposals/{param}/approve"): _AUTHORING,
    ("POST", "/ontology/entities/{param}/properties/{param}/document-evidence"): _WRITE,
    ("POST", "/projects/{param}/files/{param}/promote"): _WRITE,
    ("GET", "/tables/{param}/ontology/aggregation-options"): _SOURCES,
    ("POST", "/tables/{param}/live-source-row"): _SOURCES,
    # Raw table rows.
    ("GET", "/network/mappings/{param}"): _MAPPING,
    ("GET", "/network/mappings/{param}/facets"): _MAPPING,
    ("GET", "/network/mappings/{param}/graph"): _MAPPING,
}

#: Calls whose path the scanner cannot follow (built by a helper in another
#: module, or taken from a response), per file, as the routes they reach. A file
#: listed with no routes issues calls the workspace host never forwards to a frame.
REVIEWED_INDIRECT_CALLS: dict[str, tuple[tuple[str, str], ...]] = {
    # OperationReviewCard imports native connection repair. Neither the
    # workspace nor published network frame forwards these credential calls.
    "modules/connections/ConnectionCredentialsDialog.tsx": (
        ("GET", "/connectors/{param}/credentials"),
        ("POST", "/connectors/{param}/credentials"),
        ("GET", "/connectors/accounts/{param}/credentials"),
        ("POST", "/connectors/accounts/{param}/credentials"),
    ),
    # The legacy embed uses its token status URL; published apps forward the
    # same signed viewer-owned cancellation through the catalog control route.
    "modules/network-analysis/NetworkAnalysisProgress.tsx": (
        ("POST", "/network/graph/binary/artifact-requests/{param}/cancel"),
    ),
    "app_client.ts": (),  # request(ctx, {...init}): the client's own transport
    "client.ts": (),  # request(ctx, {path: `/api${path}`}): the client's own transport
    "ontology_timeseries_reads.ts": (
        ("GET", "/ontology/entities/{param}/timeseries"),
        ("GET", "/ontology/entities/{param}/timeseries/{param}"),
    ),
    "components/shared/AssetPickerInput.tsx": (),
    "hooks/useActiveProject.ts": (),
    "modules/admin/connectors/connectorSetup/ConnectionManager.tsx": (),
    "modules/admin/connectors/connectorSetup/ResourceBrowser.tsx": (),
    # Conversation tabs (/research/...) belong to the chat beside the app; the
    # embedded pane imports the hook but neither frame forwards /research.
    "hooks/workspaceTabTransport.ts": (),
    # Not in the App Workspace sandbox (appSdkModule never loads it): access
    # drafts are made by members and agents, never by an app.
    "access.ts": (),
    "file_uploads.ts": (
        ("GET", "/projects/{param}/files/upload/limits"),
        ("GET", "/projects/{param}/files/upload/sessions"),
        ("POST", "/projects/{param}/files/upload/sessions"),
        ("GET", "/projects/{param}/files/upload/sessions/{param}"),
        ("GET", "/projects/{param}/files/upload/sessions/{param}/checksums"),
        ("POST", "/projects/{param}/files/upload/sessions/{param}/finalize"),
    ),
    "pipelines.ts": (
        ("GET", "/projects/{param}/pipeline-triggers"),
        ("POST", "/projects/{param}/pipeline-triggers/{param}/{param}/runs"),
        ("GET", "/projects/{param}/pipeline-runs"),
        ("GET", "/projects/{param}/pipeline-runs/{param}"),
        ("POST", "/projects/{param}/pipeline-runs/{param}/cancel"),
    ),
    "modules/network-analysis/entityDetailReads.ts": (("GET", "/network/entity/{param}"),),
    "modules/network-analysis/geo/geoOverlays.ts": (("GET", "/network/geo/overlays/{param}"),),
    "modules/research-agent/preview/filePreview.ts": (),
    "modules/network-analysis/entityReadCache.ts": (
        ("GET", "/network/entity/{param}"),
        ("GET", "/network/entity/{param}/brief"),
    ),
    "modules/network-analysis/geo/geoMapStyle.ts": (
        ("GET", "/network/basemap/{param}/{param}/{param}/style/{param}"),
    ),
    "modules/network-analysis/spatial/SiteModelCanvas.tsx": (
        ("GET", "/network/site-models/{param}/{param}/assets/{param}"),
        ("GET", "/network/site-models/{param}/{param}/entity-geometries/{param}/content"),
    ),
    "modules/workspace/AssetAvatar.tsx": (("GET", "/assets/entity/{param}/avatar"),),
    "modules/workspace/useWorkspaceEntityFacets.ts": (("GET", "/ontology/entities/facets"),),
}
