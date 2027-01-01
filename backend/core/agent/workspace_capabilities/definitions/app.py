"""React application workspace capability."""

from backend.core.agent.app_workspace.building_rules import (
    APP_FRAME_RULE,
    COMPANION_OBJECT_RULE,
    DATA_RULES,
    DURABLE_STATE_RULE,
    FINISH_CHECKLIST,
    LAYOUT_RULES,
    NATIVE_VIEWS_RULE,
    NONFUNCTIONAL_CONTENT,
    NONFUNCTIONAL_CONTENT_RULE,
    STARTER_APP_RULE,
)
from backend.core.agent.app_workspace.patch_reference import SOURCE_CONVENTIONS
from backend.core.agent.workspace_capabilities.contracts import WorkspaceCapability
from backend.core.agent.workspace_capabilities.factories import _create_default_app_workspace


def _summarize(state: dict) -> str:
    active = state.get("active_file")
    return f"editing {active}" if isinstance(active, str) and active else "React app workspace"


APP_WORKSPACE_CAPABILITY = WorkspaceCapability(
    workspace_type="app",
    workspace_kind="app",
    label="App",
    query_tool_names=("query_app_workspace", "query_ontology"),
    control_tool_names=("control_app_workspace",),
    context_keys=("workspace_id", "workspaceId", "active_file", "activeFile", "active_tab"),
    query_guidance=(
        "Use query_app_workspace list_tree, grep, and read_file to inspect the complete React "
        "filesystem, dependencies, "
        "revision, and saved version history before editing. Use query_ontology with "
        "include_operations=true to inspect live objects, their existing durable properties, "
        "and the governed actions available to the app. Before importing or calling "
        "@lodge/sdk, call query_app_workspace with action=read_sdk_reference and use only the "
        "returned method signatures and option names. " + NATIVE_VIEWS_RULE
    ),
    control_guidance=(
        "Use control_app_workspace to write normal React/TypeScript source, passing the "
        "guide_key from query_app_workspace action=read_building_guide. Before coding, "
        "separate transient view state from durable business state. Keep transient selection, "
        "filters, and open panels in React state. "
        + STARTER_APP_RULE
        + " "
        + DURABLE_STATE_RULE
        + " "
        + APP_FRAME_RULE
        + " If the needed operational object/property/action is "
        "missing, call "
        "build_workspace_asset for workspace_kind=ontology to create or update the operational "
        "model before writing the app. "
        + COMPANION_OBJECT_RULE
        + ' Use @lodge/sdk listEntities with view: "summary" for paged world '
        "directories and pickers that only need identity, type, mention count, and avatar; each "
        "row includes its stored avatar URL. Use the full view only when the app renders its "
        "additional detail. Use listOperationalObjects for operational queues, world "
        "profiles with linked work, action status, and avatars; it performs the state/action/"
        "relationship joins on the server and must replace per-row getEntity, "
        "getEntityOperations, or avatar fan-out. "
        + " ".join(DATA_RULES)
        + " Prefer type-specific requests so each page is bounded and relevant. "
        "Use searchEntities for user-facing search across the complete ontology; never "
        "search only the first listEntities page or "
        "download the whole ontology into browser state. Load accepted branch-visible graph "
        "links in bulk with listRelationships using the same offset/nextOffset pagination; do "
        "not issue getEntity once per row just to reconstruct relationship endpoints. For one "
        "profile, use listEntityRelationships with validAt and pagination instead of loading "
        "every project relationship. Use getEntityTimeSeriesSnapshot for all temporal properties "
        "at one instant rather than per-property fan-out. Use "
        "queryEntitiesTimeSeriesSummary for complete bounded cohorts such as a season or telemetry "
        "window instead of discovering members through relationship or per-entity fan-out. "
        "Identical reads are reused briefly and "
        "mutations clear that cache; call refreshData before reloading changes made by another "
        "client. Read the "
        "stored image for a single visible person or organization on demand with getEntityAvatar; "
        "revoke the returned blob URL when the component unmounts. Read the "
        "current revision first, then "
        "prefer apply_patch for every edit to a file that already exists: it sends only the "
        "changed lines, so a focused edit costs a few lines instead of a whole file and leaves "
        "the surrounding formatting untouched. Use update_files with "
        "files_upsert, "
        "directories_upsert, and "
        "delete_paths to create files or rewrite one outright, or "
        "replace_dependencies with exact semantic versions. Include expected_revision so "
        "concurrent edits fail instead of being overwritten. For governed actions, the "
        "canonical call is applyOperationById(operationTypeId, { targetEntityId, parameters }) "
        "or applyOperation(operationTypeName, { targetEntityId, parameters }); never infer an "
        "option name from backend snake_case fields or from an error message. The full patch "
        "grammar is carried in the control_app_workspace tool description; follow it exactly "
        "rather than inventing a diff format. Publish only structural selection/time state "
        "with publishContext when the agent needs to follow the operator; it is not "
        "persistence.\n\n" + SOURCE_CONVENTIONS
    ),
    command_shape=(
        "control_app_workspace accepts action=apply_patch with workspace_id, expected_revision, "
        "and a complete Codex-style *** Begin Patch payload; action=update_files with "
        "workspace_id, expected_revision, "
        "files_upsert, directories_upsert, and delete_paths; delete_paths removes files or "
        "complete directory subtrees. action=replace_dependencies with workspace_id, "
        "expected_revision, and dependencies pinned to exact semantic versions; or action=rename "
        "with name and/or description; or action=run_preview with workspace_id and the current "
        "expected_revision. run_preview is operator-gated because mounting app code can invoke "
        "governed actions. src/main.tsx must always exist."
    ),
    completion_guidance=(
        "After an edit, query the workspace again and confirm the returned revision and full "
        "source match the requested application. For any app with durable interactions, verify "
        "the operational object and operation type exist and verify the source calls "
        "@lodge/sdk applyOperation rather than browser storage. Re-read the SDK reference and "
        "compare every SDK call against its returned signature before claiming a runtime fix. "
        "Then see it run: send run_after with the edit, or control_app_workspace "
        "action=run_preview for the current revision. Either answers with what the app showed; "
        "only when it says no page had the app open, call query_app_workspace "
        "action=wait_for_diagnostics. Do not claim runtime success "
        "unless reported_revision matches the current revision. Runs happen only in a "
        "browser that has the app workspace open; if runtime.state is no_browser_attached, "
        "do not request run_preview again or keep waiting: finish the work, link the app, and "
        "say you have not seen it on screen. Resolve what diagnostics "
        "reports: a custom class name no CSS rule defines means that element "
        "renders unstyled, and a stylesheet nothing imports never reaches the page. "
        "Tailwind utilities are generated automatically; verify that constructed or "
        "conditional utility names appear as complete static strings in source. "
        "Neither is a build error, so a clean build is not evidence the app looks "
        "right. Resolve diagnostics for missing entry points, collapsed source, files over "
        "300 lines, and nontrivial apps left entirely in App.tsx. Before completion, grep "
        "the source and rendered diagnostics for "
        + NONFUNCTIONAL_CONTENT
        + ". "
        + NONFUNCTIONAL_CONTENT_RULE
        + " "
        + " ".join(LAYOUT_RULES)
        + " "
        + FINISH_CHECKLIST
        + " Start from the active Lodge light/dark and tenant theme for every new app. "
        "Raw colors, gradients, custom fonts, token overrides, or other purposeful visual "
        "choices are allowed when the operator or app concept calls for them; theme "
        "inheritance is the default, not a prohibition on custom design. Confirm the chosen "
        "direction from diagnostics. When the operator has run the preview, "
        "read_diagnostics also "
        "returns its console output, runtime errors, what actually rendered, and "
        "a screenshot; inspect them rather than assuming the app works."
    ),
    cautions=(
        "Never put Lodge credentials or API keys in source files.",
        (
            "Begin generated apps with Lodge and tenant theme tokens. Keep a deliberate "
            "custom visual direction when the operator or app concept calls for one."
        ),
        (
            "The browser's own fetch() cannot leave the preview frame. Use @lodge/sdk "
            "fetchUrl, which Lodge brokers against the project's allowed hosts. A "
            "refusal names the host and is an operator setting to change, so report it "
            "rather than routing around it."
        ),
        "The preview has an opaque origin; browser persistence APIs are unavailable by design.",
        "Do not mutate world facts to store UI state; use linked operational objects and actions.",
        "Do not replace complete source_files without first reading the current revision.",
    ),
    test_marker="backend/tests/core/agent/test_app_workspace_tools.py",
    summarize=_summarize,
    create_default_workspace=_create_default_app_workspace,
)

__all__ = ["APP_WORKSPACE_CAPABILITY"]
