// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { setApiFetchTransport } from "@/api/client";
import type { CompletenessAsset } from "@/modules/admin/ontologyCompleteness/types";
import { AssetInspector } from "./AssetInspector";
vi.mock("@/components/ui/dialog", () => ({ DialogTitle: ({ children }: { children: React.ReactNode }) => <h2>{children}</h2>, DialogClose: ({children}: {children: React.ReactNode}) => children }));
(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
const host = document.createElement("div");
const root = createRoot(host);
const asset = {
  asset_id: "source", name: "Source", asset_kind: "document", status: "contract_incomplete",
  reason: "Configure matching", contract_reason: "Configure matching", contract_mode: "entities_only", contract_status: "incomplete",
  entity_count: 0, relationship_count: 0, failed_row_count: 0, resolution_modes: { long_type: "deterministic_only" }, entity_types: ["long_type"],
  tags: [], note: null, mappings: [],
} as unknown as CompletenessAsset;
afterEach(() => { act(() => root.render(null)); setApiFetchTransport(null); });
async function render(target = asset) {
  await act(async () => root.render(<AssetInspector asset={target} projectId="project" onAnnotationsChanged={() => {}} onViewEntities={() => {}} onViewRuns={() => {}} onConfigureContract={() => {}} onManageMappings={() => {}} />));
}
it("distinguishes pending, failed, and empty latest-run reads and deduplicates reasons", async () => {
  let finish: ((response: Response) => void) | undefined;
  setApiFetchTransport(() => new Promise<Response>((resolve) => { finish = resolve; }));
  await render();
  expect(host.textContent).toContain("Loading latest run");
  expect(host.textContent).not.toContain("No projection runs");
  expect(host.textContent?.match(/Configure matching/g)).toHaveLength(1);
  await act(async () => finish?.(Response.json({ items: [] })));
  expect(host.textContent).toContain("No projection runs");
  act(() => root.render(null));
  setApiFetchTransport(async () => { throw Error("History unavailable"); });
  await render();
  expect(host.textContent).toContain("History unavailable");
  expect(host.textContent).not.toContain("No projection runs");
});
it("reports extracted, bound, and dropped records from the completed run", async () => {
  setApiFetchTransport(async () => Response.json({ items: [{ status: "completed_with_errors", started_at: "2026-01-01T00:00:00Z", duration_seconds: 10, funnel: { records_extracted: 12, records_parsed: 10, entities_bound: 7, entities_unbound: 3, relations_extracted: 8, relations_parsed: 8, relations_dropped_unbound: 1, relations_dropped_unresolved: 2, edges_created: 5 } }] }));
  await render();
  expect(host.textContent).toContain("12extracted");
  expect(host.textContent).toContain("-2 parse fails");
  expect(host.textContent).toContain("-3 unbound");
  expect(host.textContent).toContain("7bound");
  expect(host.textContent).toContain("5edges");
  expect(host.textContent).not.toContain("-0 ");
});

it.each([["completed_with_errors", "bg-amber-500/12"], ["completed", "bg-emerald-500/12"]])("shows the %s run status accurately", async (status, tone) => {
 setApiFetchTransport(async () => Response.json({items: [{status, started_at: "2026-01-01T00:00:00Z", funnel: {}}]}));
 await render();
 const chip = [...host.querySelectorAll("span")].find(node => node.textContent === status.replaceAll("_", " "));
 expect(chip?.className).toContain(tone);
});
it.each([false, true])("ignores an earlier source's late response (reject=%s)", async (rejectOld) => {
 let resolveOld: ((response: Response) => void) | undefined;
 let failOld: ((error: Error) => void) | undefined;
 setApiFetchTransport(async (path) => {
  if (path.includes("source_asset_id=source&")) return new Promise<Response>((resolve, reject) => { resolveOld = resolve; failOld = reject; });
  return Response.json({items: [{status: "completed", started_at: "2026-01-01T00:00:00Z", funnel: {records_extracted: 17}}]});
 });
 await render();
 await render({...asset, asset_id: "second"});
 expect(host.textContent).toContain("17extracted");
 await act(async () => { if(rejectOld) failOld?.(Error("Stale failure")); else resolveOld?.(Response.json({items: []})); });
 expect(host.textContent).toContain("17extracted");
 expect(host.textContent).not.toContain("Stale failure");
});

it("shows each mapping's real error and opens the mapping editor in place", async () => {
  setApiFetchTransport(async () => Response.json({ items: [] }));
  const manage = vi.fn();
  const failed = {
    ...asset,
    asset_kind: "datatable",
    relationship_projectors: [],
    disabled_components: [],
    mapping_count: 1,
    status: "failed",
    reason: "Latest ontology materialization failed.",
    mappings: [
      {
        mapping_id: "m1",
        name: "Agreement (Acme representation agreements)",
        version: 1,
        status: "failed",
        reason: "Latest ontology materialization failed.",
        latest_error: "(psycopg2.errors.LockNotAvailable) canceling statement due to lock timeout\nCONTEXT: SQL function table_storage_lock",
      },
    ],
  } as unknown as CompletenessAsset;
  await act(async () =>
    root.render(
      <AssetInspector asset={failed} projectId="project" onAnnotationsChanged={() => {}} onViewEntities={() => {}} onViewRuns={() => {}} onConfigureContract={() => {}} onManageMappings={manage} />,
    ),
  );
  const list = host.querySelector('[data-testid="asset-mapping-list"]');
  // Raw driver text that slipped past the API is still never shown.
  expect(list?.textContent).toContain("Something went wrong. Please try again.");
  expect(list?.textContent).not.toContain("psycopg2");
  expect(list?.querySelector("details pre")).toBeNull();
  // The coverage section does not repeat the mapping's reason.
  expect(host.textContent?.match(/Latest ontology materialization failed\./g) ?? []).toHaveLength(0);
  const buttons = [...(list?.querySelectorAll("button") ?? [])];
  await act(async () => buttons.find((b) => b.textContent?.includes("Edit mappings"))!.click());
  await act(async () => buttons.find((b) => b.textContent?.includes("New mapping"))!.click());
  expect(manage.mock.calls.map((call) => call[1])).toEqual([false, true]);
});
