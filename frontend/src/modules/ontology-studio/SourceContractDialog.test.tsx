// @vitest-environment jsdom
import { act, type ReactNode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { setApiFetchTransport } from "@/api/client";
import type {
  CompletenessAsset,
  CompletenessContractPolicy,
} from "@/modules/admin/ontologyCompleteness/types";
import { SourceContractDialog } from "./SourceContractDialog";
const notices = vi.hoisted(() => ({
  success: vi.fn(),
  warning: vi.fn(),
  error: vi.fn(),
}));
vi.mock("sonner", () => ({ toast: notices }));
vi.mock("@/providers/ConfirmProvider", () => ({
  useConfirm: () => async () => true,
}));
vi.mock("@/modules/admin/ontologyCompleteness/contractApi", () => ({
  ensureGlobalRelationshipProjector: async () => {},
}));
vi.mock("@/components/workbench/ConfigurationWalkthrough", () => ({
  ConfigurationWalkthrough: (p: {
    open: boolean;
    title: ReactNode;
    children: ReactNode;
    step: number;
    busy: boolean;
    error?: string;
    onContinue: () => void;
    onSubmit: () => void;
  }) =>
    p.open ? (
      <section>
        <h1>{p.title}</h1>
        {p.error ? <p role="alert">{p.error}</p> : null}
        {p.children}
        {p.step < 2 ? (
          <button onClick={p.onContinue}>Next</button>
        ) : (
          <button disabled={p.busy} onClick={p.onSubmit}>
            Save
          </button>
        )}
      </section>
    ) : null,
}));
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let host: HTMLDivElement, root: Root;
let status: string, missing: string[], mode: string, reason: string;
let pending: ((response: Response) => void) | null;
let delayed: boolean, broken: boolean, unbounded: boolean;
let writes: Record<string, unknown>[], requests: string[];
const close = vi.fn(),
  saved = vi.fn(),
  configure = vi.fn();
const source = {
  asset_id: "source-a",
  asset_kind: "document",
  name: "Source A",
  tags: [],
  note: null,
  mappings: [],
} as unknown as CompletenessAsset;
function contractPolicy(
  overrides: Partial<CompletenessContractPolicy> = {},
): CompletenessContractPolicy {
  return {
    policy_id: "policy",
    inherited: false,
    entity_type_scope: unbounded ? "unbounded" : "selected",
    relationship_type_scope: "selected",
    allowed_entity_types: unbounded ? [] : ["type_a", "type_b"],
    allowed_relationship_types: [],
    tabular_entity_projection_mode: "mapping",
    ...overrides,
  };
}
function sourceAsset(overrides: Partial<CompletenessAsset> = {}) {
  return {
    ...source,
    contract_mode: mode,
    contract_policy: contractPolicy(),
    ...overrides,
  } as CompletenessAsset;
}
function checkedAsset() {
  return {
    ...source,
    contract_status: status,
    contract_reason: reason,
    missing_contract_items: missing,
  };
}
beforeEach(() => {
  vi.clearAllMocks();
  status = "contract_incomplete";
  missing = ["entity_resolution:type_b"];
  mode = "entities_only";
  reason = "No entity resolution contract is configured for type_b.";
  delayed = false;
  broken = false;
  unbounded = false;
  pending = null;
  writes = [];
  requests = [];
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  setApiFetchTransport(async (path, init) => {
    requests.push(`${init?.method ?? "GET"} ${path}`);
    if (path.includes("projection-policies")) {
      if (
        init?.method === "PUT" ||
        init?.method === "PATCH" ||
        init?.method === "POST"
      ) {
        writes.push(JSON.parse(String(init.body)));
        return Response.json({ id: "policy" });
      }
      return Response.json({
        policies: [
          {
            id: "policy",
            enabled: mode !== "disabled",
            metadata_json: {
              ontology_contract_mode: mode,
              entity_type_scope: unbounded ? "unbounded" : "selected",
              allowed_entity_types: unbounded ? [] : ["type_a", "type_b"],
              relationship_type_scope: "selected",
              allowed_relationship_types: [],
            },
          },
        ],
      });
    }
    if (path.includes("entity-resolution-contracts"))
      return Response.json([
        { entity_type_name: "type_a", enabled: true, version: 1 },
        { entity_type_name: "type_b", enabled: false, version: 2 },
      ]);
    if (path.includes("/admin/entity-types"))
      return Response.json(
        ["a", "b"].map((v) => ({
          name: `type_${v}`,
          display_name: `Type ${v.toUpperCase()}`,
          properties: [],
        })),
      );
    if (path.includes("relationship-types")) return Response.json([]);
    if (path.includes("completeness")) {
      if (broken) throw Error("Readiness unavailable");
      if (delayed)
        return new Promise<Response>((resolve) => {
          pending = resolve;
        });
      return Response.json({ assets: [checkedAsset()] });
    }
    throw Error(`Unexpected request ${path}`);
  });
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  setApiFetchTransport(null);
});
async function render(target = sourceAsset()) {
  await act(async () =>
    root.render(
      <SourceContractDialog
        projectId="project"
        target={target}
        onClose={close}
        onSaved={saved}
        onConfigureMatching={configure}
      />,
    ),
  );
}
async function click(text: string) {
  const button = [...host.querySelectorAll("button")].find(
    (v) => v.textContent === text,
  );
  expect(button).toBeDefined();
  await act(async () => button!.click());
}
function checkedMode() {
  return [...host.querySelectorAll<HTMLInputElement>('input[type="radio"]')]
    .find((input) => input.checked)
    ?.closest("label")?.textContent;
}
async function review() {
  await render();
  await click("Next");
  await click("Next");
}
it("shows missing matching before save and keeps saved incomplete settings open", async () => {
  await review();
  expect(
    host.querySelector('[aria-label="Save and configure matching for Type B"]'),
  ).not.toBeNull();
  expect(
    host.querySelector('[aria-label="Save and configure matching for Type A"]'),
  ).toBeNull();
  await click("Save");
  expect(writes).toHaveLength(1);
  expect(saved).toHaveBeenCalledOnce();
  expect(close).not.toHaveBeenCalled();
  expect(host.textContent).toContain(
    "Extraction settings saved. Setup is still incomplete.",
  );
  expect(notices.success).not.toHaveBeenCalled();
  expect(notices.warning).toHaveBeenCalledOnce();
  expect(
    requests.some(
      (p) => p.startsWith("POST") && p.includes("entity-resolution-contracts"),
    ),
  ).toBe(false);
});
it("uses authoritative readiness rather than a client's stale missing-rule estimate", async () => {
  await review();
  status = "ready";
  missing = [];
  await click("Save");
  expect(close).toHaveBeenCalledOnce();
  expect(notices.success).toHaveBeenCalledWith("Extraction contract ready");
});
it("persists the selected extraction scope before navigating to matching", async () => {
  await review();
  const button = host.querySelector<HTMLButtonElement>(
    '[aria-label="Save and configure matching for Type B"]',
  )!;
  await act(async () => button.click());
  expect(writes[0]).toMatchObject({
    source_asset_id: "source-a",
    metadata_json: {
      allowed_entity_types: ["type_a", "type_b"],
      entity_type_scope: "selected",
    },
  });
  expect(close).toHaveBeenCalledOnce();
  expect(configure).toHaveBeenCalledWith("type_b");
});
it("keeps the editor open and distinguishes a saved write from failed readiness verification", async () => {
  await review();
  broken = true;
  await click("Save");
  expect(host.textContent).toContain(
    "Settings were saved, but readiness could not be confirmed: Readiness unavailable",
  );
  expect(saved).toHaveBeenCalledOnce();
  expect(close).not.toHaveBeenCalled();
  expect(notices.success).not.toHaveBeenCalled();
});
it("preserves other backend blockers instead of treating matching as the whole contract", async () => {
  await review();
  missing = ["entity_extraction_config"];
  reason = "Active extraction model unavailable";
  await click("Save");
  expect(host.textContent).toContain(reason);
  expect(
    host.querySelector('[aria-label="Save and configure matching for Type B"]'),
  ).toBeNull();
  expect(close).not.toHaveBeenCalled();
});
it("routes unbounded extraction to the any-type matching policy", async () => {
  unbounded = true;
  missing = ["entity_resolution:*"];
  await review();
  const button = host.querySelector<HTMLButtonElement>(
    '[aria-label="Save and configure matching for Any object type"]',
  )!;
  expect(button).not.toBeNull();
  await act(async () => button.click());
  expect(configure).toHaveBeenCalledWith("*");
  expect(writes[0]).toMatchObject({
    metadata_json: { entity_type_scope: "unbounded", allowed_entity_types: [] },
  });
});
it("closes a validated disabled contract without requiring matching", async () => {
  mode = "disabled";
  status = "disabled";
  missing = [];
  await review();
  await click("Save");
  expect(close).toHaveBeenCalledOnce();
  expect(notices.success).toHaveBeenCalledWith("Extraction disabled");
});
it("ignores an old source's late readiness response after switching sources", async () => {
  await review();
  delayed = true;
  await click("Save");
  expect(pending).not.toBeNull();
  await render(sourceAsset({ asset_id: "source-b", name: "Source B" }));
  await act(async () =>
    pending?.(
      Response.json({
        assets: [{ ...checkedAsset(), contract_status: "ready" }],
      }),
    ),
  );
  expect(close).not.toHaveBeenCalled();
  expect(saved).not.toHaveBeenCalled();
  expect(notices.success).not.toHaveBeenCalled();
  expect(host.textContent).toContain("Source B");
});
it("opens a table without a policy row on the contract the backend compiled", async () => {
  await render(
    sourceAsset({
      asset_kind: "datatable",
      contract_mode: "entities_and_relationships",
      contract_policy: contractPolicy({
        policy_id: null,
        entity_type_scope: "unbounded",
        relationship_type_scope: "unbounded",
        allowed_entity_types: [],
      }),
    }),
  );
  expect(checkedMode()).toContain("Items and links");
  expect(requests.some((p) => p.includes("projection-policies"))).toBe(false);
  await click("Next");
  await click("Next");
  expect(host.textContent).not.toContain("Disabled");
  expect(host.textContent?.match(/Allow any kind/g)).toHaveLength(2);
});
it("opens an inherited shared contract with its scope and says saving creates an override", async () => {
  await render(
    sourceAsset({
      contract_mode: "entities_only",
      contract_policy: contractPolicy({
        inherited: true,
        allowed_entity_types: ["type_a"],
      }),
    }),
  );
  expect(checkedMode()).toContain("Items only");
  expect(host.textContent).toContain(
    "This source uses a shared contract. Saving here creates a contract for this source only.",
  );
  await click("Next");
  await click("Next");
  expect(host.textContent).toContain("type_a");
  expect(host.textContent).not.toContain("type_b");
});
it("opens a disabled contract as disabled", async () => {
  await render(sourceAsset({ contract_mode: "disabled" }));
  expect(checkedMode()).toContain("Disabled");
  expect(host.textContent).not.toContain("shared contract");
});
it("names the active mappings a table will run and shows its tags and note", async () => {
  await render(
    sourceAsset({
      asset_kind: "datatable",
      tags: [{ label: "feeds transform", color: "#2563eb" }],
      note: "Raw roster tab feeding the entities table.",
      mappings: [
        {
          mapping_id: "m1",
          name: "Person (Acme athletes master)",
          version: 2,
          status: "stale",
          reason: "Latest materialization did not consume the table's live transaction.",
          latest_error: null,
        },
      ],
    }),
  );
  expect(host.querySelector('[data-label="feeds transform"]')).not.toBeNull();
  expect(host.querySelector('[data-testid="asset-note-hover"]')).not.toBeNull();
  const list = host.querySelector('[data-testid="asset-mapping-list"]');
  expect(list?.textContent).toContain("Person (Acme athletes master)");
  expect(list?.textContent).toContain("v2");
  // The dialog only names what runs; editing mappings lives in the inspector.
  expect(list?.querySelector("a, button")).toBeNull();
  expect(list?.textContent).not.toContain("did not consume");
  await click("Next");
  await click("Next");
  expect(host.textContent).toContain("Person (Acme athletes master) (v2)");
});
it("says when a table has no active mapping to use", async () => {
  await render(sourceAsset({ asset_kind: "datatable" }));
  expect(
    host.querySelector('[data-testid="asset-mapping-list"]')?.textContent,
  ).toContain("No active mapping");
  await click("Next");
  await click("Next");
  expect(host.textContent).toContain("Active table mapping (none yet)");
});
