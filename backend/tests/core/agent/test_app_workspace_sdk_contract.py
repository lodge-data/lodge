from backend.core.agent.app_workspace.sdk_reference import app_sdk_reference
from backend.core.agent.workspace_capabilities.definitions.app import APP_WORKSPACE_CAPABILITY
from backend.modules.app_workspaces.service import (
    DEFAULT_DEPENDENCIES,
    DEFAULT_SOURCE_DIRECTORIES,
    DEFAULT_SOURCE_FILES,
)


def test_default_app_is_live_data_react_source() -> None:
    assert set(DEFAULT_SOURCE_FILES) == {
        "package.json",
        "src/main.tsx",
        "src/App.tsx",
        "src/styles.css",
        "src/components/RecordDialog.tsx",
        "src/components/RecordList.tsx",
        "src/components/ui.tsx",
        "src/lib/everyType.ts",
        "src/lib/format.ts",
        "src/lib/records.ts",
    }
    assert '"react": "19.2.5"' in DEFAULT_SOURCE_FILES["package.json"]
    records = DEFAULT_SOURCE_FILES["src/lib/records.ts"]
    assert "@lodge/sdk" in records
    assert "listEntityTypes" in DEFAULT_SOURCE_FILES["src/lib/everyType.ts"]
    assert "if (!page.hasMore" in records
    assert "neutral workbench theme is inherited" in DEFAULT_SOURCE_FILES["src/styles.css"]
    assert DEFAULT_DEPENDENCIES == {
        "lucide-react": "0.468.0",
        "react": "19.2.5",
        "react-dom": "19.2.5",
    }
    assert DEFAULT_SOURCE_DIRECTORIES == ["src", "src/components", "src/lib"]
    assert "@lodge/sdk" not in DEFAULT_DEPENDENCIES


def test_app_agent_guidance_pins_the_entity_pagination_contract() -> None:
    guidance = APP_WORKSPACE_CAPABILITY.control_guidance
    assert "capped at 200 rows" in guidance
    assert "up to 10,000 rows and 250,000 cells" in guidance
    assert "nextCursor or nextOffset until hasMore is false" in guidance
    assert 'view: "summary"' in guidance
    assert "refreshData" in guidance
    assert "Start from Lodge by default" in guidance
    assert "strictly functional work surfaces, never marketing pages" in guidance
    assert "Never use fake icons: no emoji, Unicode glyphs" in guidance
    assert "Every control must work as labeled" in guidance
    assert "theme inheritance is the default, not a prohibition" in (
        APP_WORKSPACE_CAPABILITY.completion_guidance or ""
    )


def test_app_sdk_reference_exposes_canonical_operation_target_contract() -> None:
    reference = app_sdk_reference()
    assert reference["canonical_operation_target_option"] == "targetEntityId"
    assert "targetEntityId" in reference["operation_example"]
    assert "target_entity_id" not in reference["operation_example"]
    assert any(
        method["signature"]
        == (
            "applyOperationById(operationTypeId, { targetEntityId, parameters?, "
            "approval?: 'host'|'app' })"
        )
        for method in reference["methods"]
    )
    signatures = {method["name"]: method["signature"] for method in reference["methods"]}
    assert "getNetworkGraph" in signatures
    assert signatures["listRelationships"] == (
        "listRelationships({ relationshipType?, limit?: 1..1000, offset? })"
    )
    assert signatures["searchEntities"] == (
        "searchEntities({ query, entityTypes?, limit?: 1..200, offset?, includeAll? })"
    )
    assert signatures["listEntityRelationships"] == (
        "listEntityRelationships(entityId, { relationshipType?, validAt?, validFrom?, "
        "validTo?, "
        "limit?: 1..1000, offset? })"
    )
    assert signatures["getEntitiesRelationships"] == (
        "getEntitiesRelationships(entityIds, { relationshipType?, validAt?, "
        "validFrom?, validTo?, limitPerEntity?: 1..100 })"
    )
    assert signatures["traverseRelationships"] == (
        "traverseRelationships(startEntityIds, { relationshipTypes, direction?: "
        "'out'|'in'|'both', maxDepth?: 1..8, maxEdges?: 1..5000, entityTypes?, "
        "includeEntities?, view?: 'full'|'summary', validAt?, validFrom?, validTo? })"
    )
    assert signatures["resolveEntities"] == (
        "resolveEntities(entityIds, { fields?, view?: 'full'|'summary', includeAll? })"
    )
    assert signatures["resolveIdentifiers"] == (
        "resolveIdentifiers(namespace, values, { entityType? }) with up to 1000 values"
    )
    assert signatures["getEntityTimeSeriesSnapshot"] == (
        "getEntityTimeSeriesSnapshot(entityId, { asOf })"
    )
    assert signatures["getEntitiesTimeSeriesSnapshot"] == (
        "getEntitiesTimeSeriesSnapshot(entityIds, { asOf, propertyNames?, includeSnapshot?, "
        "includeHistory?, historySummary?: { start, end, anchorProperty, groupBy?, "
        "timestampMode?, includeSourceRefs?, wireFormat?: 'objects'|'compact', valueFields? } })"
    )
    assert signatures["queryEntitiesTimeSeriesSummary"] == (
        "queryEntitiesTimeSeriesSummary({ entityType, prop?, groupFilters?, fields?, "
        "view?: 'full'|'summary', propertyNames, historySummary, limit?, cursor? })"
    )
    assert signatures["refreshData"] == "refreshData()"
    assert "publishContext" in signatures
    assert "getAssetLineage" in signatures
    assert "getEntityAvatar" in signatures
    assert signatures["updateOperationRunParameters"] == (
        "updateOperationRunParameters(runId, parameters)"
    )
    assert signatures["updateOperationRunTargetProperties"] == (
        "updateOperationRunTargetProperties(runId, properties)"
    )
    assert signatures["approveOperationRun"] == "approveOperationRun(runId, { execute?: true })"
    for name in ("listOperationRuns", "rejectOperationRun", "getOperationRunEvents"):
        assert name in signatures
    assert any("approval: 'app'" in step for step in reference["in_app_approval"])
    assert any("operation_run_already_open" in rule for rule in reference["rules"])
    assert reference["network_module"]["module"] == "@lodge/network"
    assert "EmbeddedNetworkWorkspace" in reference["network_module"]["exports"]
    assert "EmbeddedNetworkPane" in reference["network_module"]["exports"]
    embedded = reference["network_module"]["embedded_workspace"]
    assert "view: 'geographic'" in embedded["initial_view"]
    assert "geo_map_mode: 'clusters'" in embedded["initial_view"]
    assert "pane_states[0] wins" in embedded["initial_view"]
    assert "Do not wrap" in embedded["initial_view"]
    assert "duplicate mount-time command" in embedded["note"]
    assert reference["network_module"]["embedded_workspace"]["ref"] == ("{ id, command(command) }")
    note = reference["network_module"]["embedded_workspace"]["note"]
    assert "whenever the operator asks to embed" in note
    assert "explicitly requests a bespoke visualization" in note


def test_sdk_reference_teaches_video_review_through_video_pane() -> None:
    reference = app_sdk_reference()
    video = reference["video_module"]
    signatures = {
        entry["name"]: entry["signature"]
        for entry in reference["methods"]
        if isinstance(entry, dict) and "signature" in entry
    }

    assert video["module"] == "@lodge/video"
    assert "VideoPane" in video["exports"]
    pane = video["video_pane"]
    assert "fileId? videoId?" in pane["signature"]
    assert "onFrame?" in pane["signature"]
    assert "0..1 coordinates of the video" in pane["overlays"]
    assert "never fetch media bytes with getFileUrl" in pane["note"]
    assert signatures["getMediaUrl"] == "getMediaUrl(fileId)"
    assert signatures["getVideo"] == "getVideo(videoId)"


def test_sdk_reference_teaches_value_tags_instead_of_source_text() -> None:
    reference = app_sdk_reference()
    methods = {method["name"]: method for method in reference["methods"]}
    for name in (
        "lodgeRef",
        "lodgeRelationshipRef",
        "lodgeDerivedRef",
        "derivedCount",
        "derivedAverage",
        "derivedCompleteness",
        "derivedValue",
        "valueRef",
        "openValueMenu",
    ):
        assert name in methods, name
    assert "untagged elements keep the browser menu" in methods["lodgeRef"]["note"]
    assert any("Never write the source into the UI as text" in rule for rule in reference["rules"])


def test_batch_relationship_reference_matches_the_sdks_grouped_items() -> None:
    """getEntitiesRelationships answers one group per entity, not a flat list.

    Documented as a bare ``items``, a built app treated the groups as
    relationships, filtered every one out, and showed no coach schools.
    """
    import re
    from pathlib import Path

    methods = {method["name"]: method for method in app_sdk_reference()["methods"]}
    batch = methods["getEntitiesRelationships"]
    assert "items: [{ entityId, items, total, hasMore }]" in batch["returns"]
    assert "flatMap" in batch["note"]

    sdk = Path(__file__).resolve().parents[4] / "sdks" / "typescript" / "src" / "ontology.ts"
    body = sdk.read_text(encoding="utf-8").split("async getEntitiesRelationships(", 1)[1]
    body = body.split("\n    async ", 1)[0]
    group = body.split("items: items.map(", 1)[1].split("return {", 1)[1].split("};", 1)[0]
    group_keys = re.findall(r"^\s*(\w+):", group, flags=re.MULTILINE)
    assert group_keys == ["entityId", "items", "total", "hasMore"]
