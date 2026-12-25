/**
 * Cross-registry consistency checks for workspace kinds.
 *
 * Lodge's frontend keeps several parallel allowlists (see
 * ``docs/architecture/workspace-modules.md``) — most are
 * ``Record<...>`` types so the TypeScript compiler catches drift,
 * but a few are hand-maintained arrays. This test fails CI when
 * one of those arrays is out of sync with the canonical
 * ``WorkspaceType`` union.
 *
 * What this catches:
 *  - A new ``WorkspaceType`` literal with no entry in
 *    ``hooks/workspaceRegistry.ts``. Symptom in the wild:
 *    the standalone-page dispatcher returns "Unknown workspace"
 *    for the new kind.
 *  - A new ``WorkspaceType`` literal with no entry in
 *    ``CREATE_REGISTRY``. Symptom: the kind is missing from the
 *    artifacts gallery's "+ New" dropdown AND the chat-pane
 *    "Open a workspace" picker.
 *
 * What this does NOT catch (still need to be checked manually
 * or via browser E2E):
 *  - A missing ``Route`` in ``App.tsx`` for the hub page.
 *  - A missing ``META_FETCHERS`` entry — but ``HubKind`` is a
 *    ``Record<...>`` so the compiler catches it; the test would
 *    be redundant.
 *  - The backend manifest's ``creatable=True`` flag matching the
 *    frontend's ``CREATE_REGISTRY`` membership — would require a
 *    live API at test time.
 *
 * Adding a new exempt kind: extend ``PLACEHOLDER_KINDS`` below.
 * Adding a new real kind: tick the boxes in
 * ``docs/architecture/workspace-modules.md`` AND extend
 * ``ALL_WORKSPACE_TYPES`` here so this test continues to validate
 * it.
 */

import { describe, expect, it } from "vitest";
import type { WorkspaceType } from "@/hooks/useWorkspaceTabs";
import { getWorkspaceRegistry } from "@/hooks/workspaceRegistry";
import type {
  PublicationSourceType,
  WorkspaceKind,
} from "@/modules/publishing/api";
import type { AssetKind } from "@/modules/workspace/api";
import { CREATE_REGISTRY } from "@/modules/workspace/createKindRegistry";
import { PROJECT_WORKSPACE_CREATE_SPECS } from "@/modules/workspace/projectWorkspaceCreateActions";
import {
  ASSET_KIND_LOGOS,
  PUBLICATION_SOURCE_LOGOS,
  WORKSPACE_KIND_LOGOS,
} from "@/modules/workspace/runtimeLogos";

/**
 * Mirror of ``WorkspaceType`` (minus ``null``). Compile-time
 * exhaustiveness is enforced via the ``_Exhaustive`` type below —
 * if a new kind lands in the union without being added here,
 * ``tsc`` fails with "Type 'X' is not assignable to type 'never'".
 */
const ALL_WORKSPACE_TYPES = [
  "network",
  "document_workspace",
  "transform",
  "spreadsheet",
  "workflow_automation",
  "ontology",
  "app",
  "model_studio",
  "video",
] as const;

type WorkspaceTypeLiteral = (typeof ALL_WORKSPACE_TYPES)[number];

// Compile-time exhaustiveness check: if the array is missing any
// ``WorkspaceType`` value, ``Missing`` resolves to that string
// instead of ``never``, and ``_Exhaustive`` becomes ``false``,
// which fails to assign to the ``true`` type. Forces the array to
// stay in sync with the union.
type Missing = Exclude<NonNullable<WorkspaceType>, WorkspaceTypeLiteral>;
const _Exhaustive: [Missing] extends [never] ? true : false = true;
void _Exhaustive;

/**
 * Workspace types that are intentionally NOT in
 * ``CREATE_REGISTRY``. These render a ``ComingSoon`` placeholder
 * in ``WORKSPACE_RENDERERS`` and are never user-creatable today.
 * If you turn one into a real workspace, remove it from here and
 * add it to ``CREATE_REGISTRY``.
 */
const PLACEHOLDER_KINDS = new Set<WorkspaceTypeLiteral>();

/**
 * Workspace types that are creatable via paths OTHER than
 * ``CREATE_REGISTRY``.
 */
const REGISTRY_ALIAS: Partial<Record<WorkspaceTypeLiteral, string>> = {
  model_studio: "model",
};

// Source-bound workspaces are opened from their governed source asset. They
// cannot be created blank from the shared New-workspace walkthrough.
const SOURCE_BOUND_KINDS = new Set<WorkspaceTypeLiteral>(["video"]);
// Studio is inherent in the project, opened from navigation without an asset create action.
const PROJECT_TOOL_KINDS = new Set<WorkspaceTypeLiteral>(["ontology"]);

const USER_FACING_ASSET_KINDS = [
  "entity",
  "ontology_operation",
  "connector",
  "datatable",
  "document",
  "file",
  "video",
  "video_workspace",
  "document_workspace",
  "network_mapping",
  "network_workspace",
  "published_dataset",
  "transform",
  "spreadsheet_workspace",
  "ontology_workspace",
  "ontology_studio",
  "workflow_automation",
  "tabular_ontology_mapping",
  "app_workspace",
  "model",
] as const satisfies readonly AssetKind[];

const ALL_WORKSPACE_KINDS = [
  "network",
  "document_workspace",
  "transform",
  "spreadsheet",
  "publication",
  "workflow_automation",
  "ontology",
  "app",
  "model",
  "video",
] as const satisfies readonly WorkspaceKind[];

const ALL_PUBLICATION_SOURCE_TYPES = [
  "network",
  "document_workspace",
  "spreadsheet",
  "transform",
] as const satisfies readonly PublicationSourceType[];

describe("workspace-kind registry consistency", () => {
  it("every WorkspaceType is registered in workspaceRegistry", () => {
    const registered = new Set(getWorkspaceRegistry().map((e) => e.type));
    const missing = ALL_WORKSPACE_TYPES.filter(
      (t) => !PLACEHOLDER_KINDS.has(t) && !registered.has(t),
    );
    expect(missing).toEqual([]);
  });

  it("every non-placeholder WorkspaceType is in CREATE_REGISTRY", () => {
    const registryIds = new Set(CREATE_REGISTRY.map((s) => s.id));
    const missing = ALL_WORKSPACE_TYPES.filter((t) => {
      if (PLACEHOLDER_KINDS.has(t)) return false;
      if (SOURCE_BOUND_KINDS.has(t)) return false;
      if (PROJECT_TOOL_KINDS.has(t)) return false;
      const id = REGISTRY_ALIAS[t] ?? t;
      return !registryIds.has(id);
    });
    expect(missing).toEqual([]);
  });

  it("does not offer a separate Studio asset in either create surface", () => {
    expect(CREATE_REGISTRY.some((spec) => spec.id === "ontology")).toBe(false);
    expect(
      PROJECT_WORKSPACE_CREATE_SPECS.some((spec) => spec.id === "ontology"),
    ).toBe(false);
  });

  it("gallery workspace specs stay aligned with CREATE_REGISTRY actions", () => {
    // Upload and installing an app template are gallery actions, not
    // workspace kinds, so they have no CREATE_REGISTRY twin.
    const workspaceSpecs = PROJECT_WORKSPACE_CREATE_SPECS.filter(
      (spec) =>
        spec.action.mode !== "upload-files" &&
        spec.action.mode !== "install-app-template",
    );
    expect(workspaceSpecs.map((s) => s.id)).toEqual(
      CREATE_REGISTRY.map((s) => s.id),
    );
    for (const spec of workspaceSpecs) {
      const richSpec = CREATE_REGISTRY.find((s) => s.id === spec.id);
      expect(richSpec?.label).toStrictEqual(spec.label);
      expect(richSpec?.action).toBe(spec.action);
    }
  });

  it("leads the gallery create menu with one generic upload route", () => {
    expect(PROJECT_WORKSPACE_CREATE_SPECS[0]).toMatchObject({
      id: "upload",
      action: { mode: "upload-files" },
    });
    expect(
      PROJECT_WORKSPACE_CREATE_SPECS.some((spec) => spec.id === "datatable"),
    ).toBe(false);
    expect(CREATE_REGISTRY.some((spec) => spec.id === "upload")).toBe(false);
  });

  it("offers App from template right after App in the gallery create menu only", () => {
    const ids = PROJECT_WORKSPACE_CREATE_SPECS.map((spec) => spec.id);
    expect(ids.indexOf("app_template")).toBe(ids.indexOf("app") + 1);
    expect(
      PROJECT_WORKSPACE_CREATE_SPECS.find((spec) => spec.id === "app_template")
        ?.action,
    ).toEqual({ mode: "install-app-template" });
    expect(CREATE_REGISTRY.some((spec) => spec.id === "app_template")).toBe(
      false,
    );
  });

  it("models open one project-wide workspace in both create surfaces", async () => {
    const pickerSpec = CREATE_REGISTRY.find((spec) => spec.id === "model");
    const gallerySpec = PROJECT_WORKSPACE_CREATE_SPECS.find(
      (spec) => spec.id === "model",
    );

    expect(pickerSpec?.action.mode).toBe("open-model-studio");
    expect(pickerSpec?.picker?.workspaceType).toBe("model_studio");
    await expect(pickerSpec?.picker?.list("project-1")).resolves.toEqual([
      { id: "project-1", label: "Model Workspace" },
    ]);
    expect(pickerSpec?.picker?.openData("project-1")).toEqual({
      workspace_id: "project-1",
    });
    expect(gallerySpec?.action.mode).toBe("open-model-studio");
  });

  it("WorkspaceKind covers every gallery-visible WorkspaceType", () => {
    // ``WorkspaceKind`` (publishing/api.ts) is the polymorphism
    // discriminator the artifacts gallery + publishing code branches
    // on. It must include every ``WorkspaceType`` the user can see in
    // the gallery (placeholders excluded). A missing kind here causes
    // ``Record<WorkspaceKind, ...>`` exhaustiveness violations like the
    // ones that kept ``HUB_KIND_TO_WORKSPACE_TYPE``,
    // ``WORKSPACE_CRUD``, and ``KIND_ICON`` falling out of sync.
    const KIND_ALIAS: Partial<Record<WorkspaceTypeLiteral, WorkspaceKind>> = {};
    const expected = ALL_WORKSPACE_TYPES.filter(
      (t) => !PLACEHOLDER_KINDS.has(t),
    ).map((t) => KIND_ALIAS[t] ?? (t as WorkspaceKind));
    // Compile-time check: every expected entry must be assignable to
    // WorkspaceKind.
    const _check: ReadonlyArray<WorkspaceKind> = expected;
    void _check;
    // No runtime assertion — the compile-time check above is the
    // gate. We keep this ``it`` block so adding a new entry to
    // ``ALL_WORKSPACE_TYPES`` forces the contributor to consider
    // whether ``WorkspaceKind`` needs updating too.
    expect(expected.length).toBeGreaterThan(0);
  });

  it("every CREATE_REGISTRY entry maps to a real WorkspaceType", () => {
    const knownIds = new Set<string>([
      ...ALL_WORKSPACE_TYPES.filter((t) => !PLACEHOLDER_KINDS.has(t)),
      ...Object.values(REGISTRY_ALIAS),
      // Model assets stay ordinary assets; their create action opens the
      // project-wide Model Workspace tab.
      "model",
      // Transform creation has multiple entrypoints for one mounted
      // WorkspaceType: SQL and Python direct creation.
      "python_transform",
    ]);
    const stray = CREATE_REGISTRY.map((s) => s.id).filter(
      (id) => !knownIds.has(id),
    );
    expect(stray).toEqual([]);
  });

  it("every asset/workspace/publication kind has a central runtime logo", () => {
    expect(Object.keys(ASSET_KIND_LOGOS).sort()).toEqual(
      [...USER_FACING_ASSET_KINDS].sort(),
    );
    expect(Object.keys(WORKSPACE_KIND_LOGOS).sort()).toEqual(
      [...ALL_WORKSPACE_KINDS].sort(),
    );
    expect(Object.keys(PUBLICATION_SOURCE_LOGOS).sort()).toEqual(
      [...ALL_PUBLICATION_SOURCE_TYPES].sort(),
    );
  });
});
