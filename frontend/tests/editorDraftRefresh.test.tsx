// @vitest-environment jsdom
import { act, createElement, type ComponentType, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/components/workbench/ConfigurationWalkthrough", () => ({
  ConfigurationWalkthrough: ({ step, children, onContinue }: { step: number; children: ReactNode; onContinue: () => void }) => (
    <section data-step={step}>{children}<button data-continue onClick={onContinue}>Continue</button></section>
  ),
  ConfigurationFieldLabel: ({ label }: { label: ReactNode }) => <span>{label}</span>,
}));
const scoring = vi.hoisted(() => ({
  hold: false,
  pending: [] as Array<{ resolve: (value: unknown) => void; reject: (error: Error) => void }>,
}));
vi.mock("@/api/client", () => ({ apiFetch: vi.fn(async (path: string) => {
  if (!path.includes("scoring-options")) return [];
  if (scoring.hold) return new Promise((resolve, reject) => scoring.pending.push({ resolve, reject }));
  return { configured_models: [], identifier_namespaces: [], formula_available: true };
}) }));
vi.mock("@/components/ui/multi-select-popover", () => ({
  MultiSelectPopover: ({ options }: { options: unknown[] }) => <div data-options={JSON.stringify(options)} />,
}));

import { SourceContractWalkthrough } from "@/modules/ontology-studio/SourceContractWalkthrough";
import { ActionSetupDialog } from "@/modules/ontology-studio/ActionSetupDialog";
import { RuleSetupDialog } from "@/modules/ontology-studio/RuleSetupDialog";
import { ResolutionSetupDialog } from "@/modules/ontology-studio/ResolutionSetupDialog";
import { ObjectCreationDialog } from "@/modules/operations/ObjectCreationDialog";
import { ModelCardRevisionDialog } from "@/modules/models/ModelCardRevisionDialog";
import { PublicAppAccessWalkthrough } from "@/modules/app-workspace/PublicAppAccessWalkthrough";
import { DEFAULT_CONTRACT_DRAFT } from "@/modules/admin/ontologyCompleteness/helpers";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
const noop = () => {};
const type = { id: "type-one", name: "item", display_name: "Item", stratum: "operational", properties: [], operational_config: { enabled: true, states: [{ name: "new" }] } };
const action = { id: "action-one", name: "act", display_name: "Act", target_entity_type: "item", allowed_source_states: ["new"], resulting_state: "done", parameter_schema: {}, effect_schema: {}, approval_policy: {}, adapter_config: {} };
const card = { project_id: "project-one", model_id: "model-one", model_version_id: "version-one", review_status: "draft", risk_rating: "low", summary: "Original", intended_uses: [], out_of_scope_uses: [], limitations: [], ethical_considerations: [], owners: [], review_notes: "", tags: [], documentation_markdown: "" };
const common = { open: true, projectId: "project-one", busy: false, onOpenChange: noop, onSave: noop, onSaved: noop, onComplete: noop, onCreated: noop };
const scenarios = [
  { name: "source contract", component: SourceContractWalkthrough, props: { ...common, sourceName: "Source", sourceKind: "document", source: { mappings: [], tags: [], note: null }, draft: DEFAULT_CONTRACT_DRAFT, entityTypes: [], relationshipTypes: [] } },
  { name: "action setup", component: ActionSetupDialog, props: { ...common, entityTypes: [type], action, onConfigureType: noop } },
  { name: "rule setup", component: RuleSetupDialog, props: { ...common, entityTypes: [type], actions: [action], rule: null } },
  { name: "resolution setup", component: ResolutionSetupDialog, props: { ...common, mode: "edit", entityTypeName: "item", entityTypeLabel: "Item", propertyNames: [], binaryFormulaSupported: true, contract: null } },
  { name: "object creation", component: ObjectCreationDialog, props: { ...common, types: [type], initialType: "item" } },
  { name: "model card", component: ModelCardRevisionDialog, props: { ...common, card } },
  { name: "app access", component: PublicAppAccessWalkthrough, props: { ...common, title: "App access", kind: "hosted", initial: { mode: "link", sign_in: null }, testPath: "/apps/one/access/test", onSubmit: noop, submitLabel: "Save" } },
];
const host = document.createElement("div");
document.body.append(host);
const root = createRoot(host);
afterEach(async () => {
  await act(async () => root.render(null));
  scoring.hold = false;
  scoring.pending = [];
});

describe("configuration refresh", () => {
  it.each(scenarios)("keeps the active step in $name when the parent refreshes", async ({ component, props }) => {
    const Component = component as unknown as ComponentType<Record<string, unknown>>;
    await act(async () => root.render(createElement(Component, props)));
    await act(async () => (host.querySelector("[data-continue]") as HTMLButtonElement).click());
    const step = host.querySelector("section")?.getAttribute("data-step");
    expect(Number(step)).toBeGreaterThan(0);
    const refreshed = { ...JSON.parse(JSON.stringify(props)), onOpenChange: noop, onSave: noop, onSaved: noop, onComplete: noop, onCreated: noop, onSubmit: noop, onConfigureType: noop };
    await act(async () => root.render(createElement(Component, refreshed)));
    expect(host.querySelector("section")?.getAttribute("data-step")).toBe(step);
    await act(async () => root.render(createElement(Component, { ...refreshed, open: false })));
    await act(async () => root.render(createElement(Component, refreshed)));
    // Editing an existing action starts at its identity step; every other flow starts at zero.
    expect(host.querySelector("section")?.getAttribute("data-step")).toBe(component === ActionSetupDialog ? "1" : "0");
  });
});


describe("resolution session cancellation", () => {
  it.each(["resolve", "reject"])("ignores a late %s from a previous entity type", async (outcome) => {
    scoring.hold = true;
    const props = { ...common, mode: "edit" as const, entityTypeName: "first", entityTypeLabel: "First", propertyNames: [], binaryFormulaSupported: true, contract: null };
    await act(async () => root.render(<ResolutionSetupDialog {...props} />));
    await act(async () => root.render(<ResolutionSetupDialog {...props} entityTypeName="second" entityTypeLabel="Second" />));
    expect(scoring.pending).toHaveLength(2);
    await act(async () => scoring.pending[1].resolve({ configured_models: [], identifier_namespaces: ["fresh_identifier"], formula_available: true }));
    await act(async () => (host.querySelector("[data-continue]") as HTMLButtonElement).click());
    expect(host.innerHTML).toContain("fresh_identifier");
    await act(async () => {
      if (outcome === "reject") scoring.pending[0].reject(new Error("Old request failed"));
      else scoring.pending[0].resolve({ configured_models: [], identifier_namespaces: ["stale_identifier"], formula_available: true });
    });
    expect(host.innerHTML).toContain("fresh_identifier");
    expect(host.innerHTML).not.toContain("stale_identifier");
  });
});
