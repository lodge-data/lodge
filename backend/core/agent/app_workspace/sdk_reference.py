"""Machine-readable contract for the virtual ``@lodge/sdk`` module."""

from __future__ import annotations

import json
import re
from copy import deepcopy
from typing import Any

from backend.core.agent.app_workspace.sdk_components_reference import COMPONENT_REFERENCE
from backend.core.agent.app_workspace.sdk_host_reference import HOST_METHODS
from backend.core.agent.app_workspace.sdk_value_refs_reference import (
    VALUE_REF_METHODS,
    VALUE_REF_RULE,
)
from backend.modules.app_workspaces.capability_names import APP_WORKSPACE_CAPABILITY_NAMES

_APP_CALLABLE = ", ".join(sorted(APP_WORKSPACE_CAPABILITY_NAMES))

_APP_SDK_REFERENCE: dict[str, Any] = {
    "module": "@lodge/sdk",
    "methods": [
        {
            "name": "capabilities",
            "signature": "capabilities()",
            "returns": "[{ name, description, read_only }]",
            "note": (
                "Lists the agent capabilities explicitly exposed to App Workspace. "
                "This uses the same executable Tool catalog and schemas as the agent shell."
            ),
        },
        {
            "name": "describe",
            "signature": "describe(name)",
            "returns": "the capability's complete agent JSON schema",
            "note": "Inspect the schema before calling a discovered capability.",
        },
        {
            "name": "call",
            "signature": "call(name, arguments?)",
            "note": (
                "Invokes an app-approved agent capability in the captured project and "
                "signed-in user scope. Project IDs and caller identity are never accepted "
                f"from app code. Only {_APP_CALLABLE} are callable; every other agent "
                "tool (query_project_sql included) fails with 'App capability not found'. "
                "query_spreadsheet_workspace reads saved workbook data; "
                "inspect its schema and handle errors before showing results. read_state "
                "is a labeled preview. Follow list next_cursor while has_more is true. "
                "list_sheets reports used cell bounds and a revision; "
                "pass expected_revision when paging read_range and compare a final read "
                "revision. Server-backed tables must be read from their source."
            ),
        },
        {
            "name": "getEntities",
            "signature": (
                "getEntities(entityIds, { fields?, view?: 'full'|'summary', includeAll? })"
            ),
            "returns": "EntityRecord[]",
        },
        {
            "name": "resolveEntities",
            "signature": (
                "resolveEntities(entityIds, { fields?, view?: 'full'|'summary', includeAll? })"
            ),
            "returns": (
                "{ items: EntityRecord[], refs: EntityRef[] } with one ref per requested id: "
                "status 'live', 'redirect' (merged away; entityId is the survivor, whose record "
                "is in items), 'tombstone' (deleted; reason, successorId, deletedAt) or "
                "'not_found'"
            ),
        },
        {
            "name": "getOntologyGraph",
            "signature": (
                "getOntologyGraph({ centerEntityIds: 1..32 uuids, compact?, layer?, hops?, "
                "maxNodes?, maxEdges?, relationshipTypes? })"
            ),
        },
        {
            "name": "listEntities",
            "signature": (
                "listEntities({ entityType?, prop?, fields?, limit?: 1..10000, "
                'cursor?, offset?, includeAll?, view?: "full" | "summary" })'
            ),
            "returns": (
                "{ items, limit, requestedLimit, effectiveLimit, offset, hasMore, "
                "nextCursor, nextOffset, total }"
            ),
            "note": (
                'Use view: "summary" for directories and pickers that only need identity, '
                "type, mention count, and avatar_url. Projected and summary pages may request "
                "10,000 rows; effectiveLimit reports any 250,000-cell adjustment. Follow "
                "nextCursor or nextOffset until hasMore is false when completeness matters."
            ),
        },
        {
            "name": "searchEntities",
            "signature": (
                "searchEntities({ query, entityTypes?, limit?: 1..200, offset?, includeAll? })"
            ),
            "returns": "{ items, total, limit, offset, hasMore, nextOffset }",
            "note": (
                "Searches the complete visible ontology by indexed names and aliases. "
                "Page through nextOffset; never replace complete search with one listEntities page."
            ),
        },
        {
            "name": "resolveIdentifiers",
            "signature": (
                "resolveIdentifiers(namespace, values, { entityType? }) with up to 1000 values"
            ),
            "returns": (
                "{ namespace, entityType, items: [{ value, normalizedValue, "
                "status: 'resolved'|'ambiguous'|'unresolved', reason, matches: [{ entityId, "
                "entityType, canonicalName, matchedVia: 'direct'|'merged_member', "
                "mergedMemberIds }] }] }"
            ),
            "note": (
                "Maps source identifiers (a team id, a CRM account id) to the visible entity "
                "that answers to them today. Identity resolution may have merged the entity "
                "that carried an identifier into a survivor that keeps one value per "
                "identifier property, so a record that still names the old id cannot be "
                "matched by a property filter; this follows the merge. Use it to join "
                "records to entities instead of filtering listEntities on the identifier "
                "property. Every value comes back in request order. status 'ambiguous' "
                "means several entities answer to the value and all are in matches; do not "
                "pick one silently. 'unresolved' covers an id nobody claimed and an entity "
                "the caller cannot see. matchedVia 'merged_member' means only an entity "
                "merged into the match carried the id (listed in mergedMemberIds). Answers "
                "come from the namespace's identifier claims, not from raw property values."
            ),
        },
        {
            "name": "listRelationships",
            "signature": ("listRelationships({ relationshipType?, limit?: 1..1000, offset? })"),
            "returns": "{ items, limit, offset, hasMore, nextOffset }",
            "note": (
                "Returns accepted canonical relationships visible in the selected "
                "project branch. Follow nextOffset until hasMore is false. A page of "
                "1000 costs about the same as a page of 50, so read a long list with "
                "limit 1000 instead of many small pages. Rows here "
                "are LEANER than listEntityRelationships (schema RelationshipRow): ids, "
                "type and properties only, with no endpoint briefs and no valid "
                "interval, because this read joins no endpoints. Resolve names and "
                "types with getEntity on the two ids. "
                "Call this with relationshipType first to confirm a relationship kind "
                "exists at all before building a UI on it. An empty result means those "
                "edges were never materialized, which per-entity querying cannot "
                "distinguish from a traversal bug."
            ),
        },
        {
            "name": "listEntityRelationships",
            "signature": (
                "listEntityRelationships(entityId, { relationshipType?, validAt?, validFrom?, "
                "validTo?, "
                "limit?: 1..1000, offset? })"
            ),
            "returns": "{ items, total, limit, offset, hasMore, nextOffset }",
            "note": (
                "Returns only relationships connected to the selected entity. validAt "
                "selects one instant; validFrom and validTo select relationships whose "
                "validity overlaps that closed range. Use either form, not both. Page "
                "through nextOffset for completeness. "
                "Row schema: EntityRelationshipRow. "
                "TRAVERSAL: to reach the entity on the other end, read from_entity / "
                "to_entity, which are always present (null only when that endpoint is "
                "unreadable). The convenience fields entity_id, "
                "entity_type, entity_name and direction describe that other endpoint but "
                "are OMITTED on any row whose far endpoint could not be loaded (deleted or "
                "otherwise unreadable), where the briefs are null on that side too. "
                "Merges do not cause this: a merged-away id resolves to its canonical "
                "entity first, so the projection survives a merge. Filtering on "
                "row.entity_type still returns an empty list on the rows where it is "
                "absent, which is indistinguishable from 'this entity has no such "
                "relationship', so match on both briefs when you need every row."
            ),
        },
        {
            "name": "getEntitiesRelationships",
            "signature": (
                "getEntitiesRelationships(entityIds, { relationshipType?, validAt?, "
                "validFrom?, validTo?, limitPerEntity?: 1..100 })"
            ),
            "returns": (
                "{ validAt, validFrom, validTo, items: [{ entityId, items, total, hasMore }] }"
            ),
            "note": (
                "Reads canonical relationship windows for up to 200 entities in one "
                "ontology query. Range semantics match listEntityRelationships. items "
                "holds one group per requested entity; each group's items are that "
                "entity's relationships, so flatten with items.flatMap((group) => "
                "group.items) to get one list."
            ),
        },
        {
            "name": "traverseRelationships",
            "signature": (
                "traverseRelationships(startEntityIds, { relationshipTypes, direction?: "
                "'out'|'in'|'both', maxDepth?: 1..8, maxEdges?: 1..5000, entityTypes?, "
                "includeEntities?, view?: 'full'|'summary', validAt?, validFrom?, validTo? })"
            ),
            "returns": (
                "{ startEntityIds, edges, entities: [{ id, entityType, canonicalName, depth }], "
                "depthReached, truncated, truncatedReason }"
            ),
            "note": (
                "Walks relationships transitively from the start entities in ONE request, "
                "under the same visibility rules as every relationship read. Use it for "
                "lineage trees, org charts and supply chains instead of one "
                "getEntitiesRelationships call per hop. Each relationship appears once with "
                "the depth that found it; a cycle is walked once. relationshipTypes is a "
                "required allowlist. When truncated is true, truncatedReason says whether "
                "maxEdges or maxDepth stopped the walk; raise the bound or narrow the types."
            ),
        },
        {
            "name": "listOperationalObjects",
            "signature": (
                "listOperationalObjects({ entityType?, query?, limit?: 1..500, offset?, "
                "includeTypeCounts?, includeRelated?, includeLatestRun? })"
            ),
            "returns": "{ items, objectTypes, limit, offset, hasMore, nextOffset, total }",
            "note": (
                "Server-hydrated operational objects with lifecycle state, open and pending "
                "operation counts, latest operation, and linked world entities with avatar "
                "URLs. Pass includeTypeCounts: false, includeRelated: false, or "
                "includeLatestRun: false when unused, and use listEntities({ fields }) "
                "when lifecycle state is not needed. Use this instead of per-row "
                "getEntity/getEntityOperations/avatar fan-out."
            ),
        },
        {
            "name": "getEntity",
            "signature": (
                "getEntity(entityId, { relationshipLimit?, facetDepth?, facetLimit?, "
                "resolvedProjectId? })"
            ),
        },
        *HOST_METHODS,
        {
            "name": "getEntityFacets",
            "signature": "getEntityFacets({ includeAll?, topValuesLimit?: 1..100 })",
        },
        {
            "name": "listPropertyValues",
            "signature": (
                "listPropertyValues({ key, query?, limit?: 1..200, offset? }) "
                "-> { values: [{value, count}], total_values, has_more } — the "
                "COMPLETE paged vocabulary for one property; use for selects "
                "and type-aheads instead of facet top_values, which truncate"
            ),
        },
        {"name": "listEntityTimeSeries", "signature": "listEntityTimeSeries(entityId)"},
        {
            "name": "getEntityTimeSeries",
            "signature": (
                "getEntityTimeSeries(entityId, propertyName, "
                "{ start, end, granularity?, limit?: 1..20000 })"
            ),
        },
        {
            "name": "getEntityTimeSeriesSnapshot",
            "signature": "getEntityTimeSeriesSnapshot(entityId, { asOf })",
            "note": ("Resolves every visible time-series property at one instant in one request."),
        },
        {
            "name": "getEntitiesTimeSeriesSnapshot",
            "signature": (
                "getEntitiesTimeSeriesSnapshot(entityIds, { asOf, propertyNames?, "
                "includeSnapshot?, includeHistory?, historySummary?: { start, end, "
                "anchorProperty, groupBy?, timestampMode?, includeSourceRefs?, "
                "wireFormat?: 'objects'|'compact', valueFields? } })"
            ),
            "note": (
                "Reads up to 500 entity snapshots in one ontology request. Complete "
                "history is bounded to 1-32 named properties and grouped by source. "
                "Summary-only reads can omit scalar values with includeSnapshot=false."
            ),
        },
        {
            "name": "queryEntitiesTimeSeriesSummary",
            "signature": (
                "queryEntitiesTimeSeriesSummary({ entityType, prop?, groupFilters?, fields?, "
                "view?: 'full'|'summary', propertyNames, historySummary, limit?, cursor? })"
            ),
            "returns": "{ items: [{ entity, summaries }], hasMore, nextCursor }",
            "note": (
                "Discovers every visible entity with published observations in the bounded "
                "summary window and aggregates the selected cohort in one governed read. Use "
                "this for complete season, telemetry, or event cohorts instead of listing "
                "entities or relationships and then issuing per-entity reads. groupFilters "
                "must name summary groupBy properties. For large cohorts, set historySummary."
                "wireFormat='compact'; the SDK restores the ordinary lossless result objects. "
                "Set historySummary.valueFields to the aggregate fields the app consumes. "
                "Follow nextCursor when hasMore is true. For churn (which entities changed "
                "group between consecutive windows, and move rates by kind), set "
                "historySummary.projection.transitions = { dimension, sequence?, values, "
                "countBy?, rows?, cursor? } and read summaryTransitions instead of downloading "
                "every entity's rows; follow summaryTransitions.nextCursor while hasMore."
            ),
        },
        {
            "name": "getEntityLifecycle",
            "signature": "getEntityLifecycle(entityId, { historyLimit?: 1..200 })",
        },
        {
            "name": "getEntityDocumentCitations",
            "signature": "getEntityDocumentCitations(entityId)",
        },
        {
            "name": "getEntityComputedValues",
            "signature": "getEntityComputedValues(entityId, { propertyName? })",
            "note": (
                "Values written by an operation run or pipeline writeback: stale, "
                "changedInputs (entityName, properties) and rerun. Re-run an operation_run "
                "with applyOperationById(rerun.operationTypeId, { targetEntityId, parameters })."
            ),
        },
        {
            "name": "createEntity",
            "signature": "createEntity({ entityType, name, properties?, evidenceFileIds? })",
            "note": "Operational types enter their initial state; evidence files reach its agents.",
        },
        {
            "name": "getNetworkGraph",
            "signature": (
                "getNetworkGraph({ includeLabels?, overview?, idsOnly?, "
                "maxNodes?: 1..50000, maxEdges?: 1..100000, space?, bounds?, "
                "colorProperty? })"
            ),
            "returns": (
                "{ status: 'ready', buffer, projectionStatus, currentSignature, etag } "
                "or { status: 'preparing', detail }"
            ),
            "note": (
                "Parse a ready buffer with parseNetworkBinaryGraphPacked from "
                "@lodge/network. The ArrayBuffer is transferred without JSON expansion."
            ),
        },
        {
            "name": "getOntologyDependencies",
            "signature": (
                "getOntologyDependencies({ entityIds: 1..32 uuids, rules: [{ state, "
                "relationshipType, direction: 'inbound'|'outbound', nextState, "
                "entityTypes? }], startState?: 'root', layer?: 'world'|'operational'|'all', "
                "maxNodes?: 1..10000, maxEdges?: 1..20000, maxHops?: 1..32 })"
            ),
            "returns": (
                "{ nodes: [{ id, entity_type }], edges: [{ id, from_entity_id, "
                "to_entity_id, relationship_type }], states, complete: true, "
                "projection_id, signature }"
            ),
            "note": (
                "Walks typed, directional relationships in one request. A budget or "
                "depth limit rejects (413) rather than returning a partial result; a "
                "graph built for another revision rejects (409); projection_fresh is false "
                "when records changed since it was built. Fetch properties with getEntities."
            ),
        },
        {
            "name": "publishContext",
            "signature": (
                "publishContext({ activeEntityId?, selectedEntityIds?, "
                "selectedRelationshipIds?, activeAsset?, timeRange? })"
            ),
            "note": (
                "Publishes bounded structural selection and time context to the Lodge "
                "workspace agent. It does not persist application state."
            ),
        },
        {
            "name": "markReady",
            "signature": "markReady(screen)",
            "note": (
                "Call once a screen shows its data, with a fixed label such as 'Roster' "
                "(letters, digits, spaces, _ . : / -, at most 48 characters; never an id "
                "or a person's name). Lodge records how long that screen took to become "
                "usable for real visitors. Does nothing outside the workspace host."
            ),
        },
        {
            "name": "listOperationTypes",
            "signature": "listOperationTypes({ targetEntityType?, includeArchived? })",
        },
        {"name": "getEntityOperations", "signature": "getEntityOperations(entityId)"},
        {
            "name": "applyOperation",
            "signature": (
                "applyOperation(operationTypeName, { targetEntityId, parameters?, "
                "approval?: 'host'|'app' })"
            ),
            "note": (
                "An auto-approved run is executed; otherwise it returns pending_approval "
                "and Lodge opens its approvals dialog unless approval is 'app' "
                "(see in_app_approval). Show result.not_applied: values a hand edit kept."
            ),
        },
        {
            "name": "applyOperationById",
            "signature": (
                "applyOperationById(operationTypeId, { targetEntityId, parameters?, "
                "approval?: 'host'|'app' })"
            ),
        },
        {
            "name": "listOperationRuns",
            "signature": (
                "listOperationRuns({ status?: 'pending_approval'|'pending_output_review'|..., "
                "targetEntityId?, limit?: 1..500 })"
            ),
            "returns": (
                "runs, newest first: { id, status, operation_display_name, "
                "target_entity_name, parameters, parameter_schema, review_decisions, "
                "can_approve, source_refs, proposed_by_display_name, "
                "approved_by_display_name, output_reviewed_by_display_name, created_at, ... }"
            ),
        },
        {
            "name": "approveOperationRun",
            "signature": "approveOperationRun(runId, { execute?: true })",
            "note": (
                "Approves as the viewing user, then executes unless execute is false; "
                "returns the final run. Same server checks as Lodge's approvals queue; "
                "a 403 means this user may not decide this run."
            ),
        },
        {
            "name": "rejectOperationRun",
            "signature": "rejectOperationRun(runId)",
            "note": "Cancels the run as the viewing user.",
        },
        {
            "name": "requestOperationRunRevision",
            "signature": "requestOperationRunRevision(runId)",
            "note": "Only when the type declares request_revision; target moves to revision.",
        },
        {
            "name": "getOperationRunEvents",
            "signature": "getOperationRunEvents(runId)",
            "returns": "[{ kind, actor_user_id, payload, created_at }] oldest first",
        },
        {
            "name": "updateOperationRunParameters",
            "signature": "updateOperationRunParameters(runId, parameters)",
            "note": (
                "Edits the operator-input parameters on an existing pending-approval run. "
                "Use error.code === 'operation_run_already_open' and "
                "error.details.existingRun.id after a conflicting applyOperation call."
            ),
        },
        {
            "name": "updateOperationRunTargetProperties",
            "signature": "updateOperationRunTargetProperties(runId, properties)",
            "note": (
                "Edits effect-referenced target fields on an existing pending-approval "
                "run. Only fields in getEntityOperations(entityId).runs[].editable_fields "
                "are accepted."
            ),
        },
        *VALUE_REF_METHODS,
    ],
    "canonical_operation_target_option": "targetEntityId",
    "capability_model": {
        "discovery": "capabilities()",
        "schema": "describe(name)",
        "invocation": "call(name, arguments)",
        "security": (
            "Only explicitly allowlisted agent tools enter this catalog. Model inference "
            "is an explicitly allowed mutation; operational writes use governed Actions."
        ),
    },
    **COMPONENT_REFERENCE,
    "operation_example": (
        "await applyOperationById(operationTypeId, "
        "{ targetEntityId: rankingEntityId, parameters: { rank: 4 } })"
    ),
    "rules": [
        (
            "Native App Workspace uploads use uploadFile or uploadDocument as the signed-in "
            "viewer. Published app transports do not expose these uploads or pipeline runs. "
            "After uploading, promoteFile registers a video, and startPipelineRun starts an "
            "explicitly approved trigger with pipeline.run. uploadFile accepts folderId. "
            "Never invent SDK method names, use "
            "browser API keys, or promise a complete ingestion workflow from uploadFile alone."
        ),
        "Use only option names returned by this reference; do not infer aliases.",
        "App SDK options are camelCase. Backend JSON field names are not app SDK options.",
        "The parent supplies project scope and caller identity; app code must not send them.",
        (
            "applyOperation rejects duplicate open runs with a structured Error whose code "
            "is operation_run_already_open and whose details.existingRun contains id and "
            "status. Update that pending run or show its status; do not parse error text."
        ),
        VALUE_REF_RULE,
    ],
}


def app_sdk_reference() -> dict[str, Any]:
    """Return an isolated JSON-safe SDK contract for an agent tool response."""

    return deepcopy(_APP_SDK_REFERENCE)


def find_in_sdk_reference(pattern: str) -> dict[str, Any]:
    """Only the methods whose entry mentions any word of ``pattern``.

    The whole contract is longer than one result can hold, so a lookup by name
    has to be answered with that name's entry and not the document's beginning.
    """

    words = [word for word in re.split(r"[^a-z0-9_]+", pattern.lower()) if word]
    methods = _APP_SDK_REFERENCE["methods"]
    # A name says what was meant; the prose around other methods only mentions it.
    found = [m for m in methods if any(word in m["name"].lower() for word in words)] or [
        m for m in methods if any(word in json.dumps(m).lower() for word in words)
    ]
    result: dict[str, Any] = {
        "module": _APP_SDK_REFERENCE["module"],
        "pattern": pattern,
        "methods": deepcopy(found),
    }
    if not found:
        result["note"] = f"No @lodge/sdk method matches {pattern!r}."
        result["method_names"] = [m["name"] for m in methods]
    return result


__all__ = ["app_sdk_reference", "find_in_sdk_reference"]
