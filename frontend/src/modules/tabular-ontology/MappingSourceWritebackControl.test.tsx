// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { apiFetch } from "@/api/client";
import { ApiRequestError } from "@/api/response";
import { SourceWritebackPanel } from "./MappingSourceWritebackControl";
import type {
  SourceWritebackLedgerItem,
  SourceWritebackSettings,
  SourceWritebackState,
} from "./sourceWriteback";

vi.mock("@/api/client", () => ({ apiFetch: vi.fn() }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock("@/components/ui/dialog", () => ({
  DialogFooter: ({ children }: { children: React.ReactNode }) => (
    <div>{children}</div>
  ),
}));

const MAPPING = "6f1c2f0e-0000-4000-8000-0000000000aa";
const OWN_TABLE = "7a000000-0000-4000-8000-000000000001";
const SYNCED = "7a000000-0000-4000-8000-000000000002";
const BASE = `/ontology/tabular/mappings/${MAPPING}`;

function state(
  settings: Partial<SourceWritebackSettings> = {},
): SourceWritebackState {
  return {
    mapping_id: MAPPING,
    settings: { conflict: "refuse", properties: {}, ...settings },
    properties: [{ property: "pipeline_stage", column: "Stage" }],
    row_addressable_connector_types: ["google_drive"],
    open_count: 1,
  };
}

const OPEN: SourceWritebackLedgerItem = {
  id: "wb-1",
  created_at: "2026-12-10T15:00:00Z",
  entity_id: "e-1",
  property: "pipeline_stage",
  status: "not_written",
  reason: "The connection does not allow edits.",
  location: "Site Log / Repairs, cell F12",
  connector_type: "google_drive",
  read_value: "Watching",
  lodge_value: "Scoped",
  source_value: "Work Scoped",
  source_current_value: null,
  operation_run_id: null,
  resolved_at: null,
};

let routes: Record<string, (init?: RequestInit) => unknown>;

beforeEach(() => {
  routes = {
    [`GET ${BASE}/source-writeback`]: () => state(),
    [`GET ${BASE}/source-writebacks?open_only=true`]: () => ({
      items: [OPEN],
      limit: 200,
    }),
  };
  vi.mocked(apiFetch).mockImplementation(async (path, init) => {
    const handler = routes[`${init?.method ?? "GET"} ${path}`];
    if (!handler)
      throw new Error(`unexpected ${init?.method ?? "GET"} ${path}`);
    return handler(init) as never;
  });
});

afterEach(() => vi.mocked(apiFetch).mockReset());

async function render() {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  await act(async () =>
    root.render(
      <SourceWritebackPanel mappingId={MAPPING} datatableId={OWN_TABLE} />,
    ),
  );
  return {
    host,
    async unmount() {
      await act(async () => root.unmount());
      host.remove();
    },
  };
}

function byTestId<T extends HTMLElement>(host: HTMLElement, id: string): T {
  const element = host.querySelector<T>(`[data-testid="${id}"]`);
  if (!element) throw new Error(`${id} not rendered`);
  return element;
}

function setValue(
  element: HTMLInputElement | HTMLSelectElement,
  value: string,
) {
  const proto =
    element instanceof HTMLSelectElement
      ? HTMLSelectElement.prototype
      : HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(proto, "value")!.set!.call(element, value);
  element.dispatchEvent(
    new Event(element instanceof HTMLSelectElement ? "change" : "input", {
      bubbles: true,
    }),
  );
}

describe("the mapping's source write-back panel", () => {
  it("loads the policies, the mapped property, and the open edits", async () => {
    const view = await render();
    const conflict = byTestId<HTMLSelectElement>(
      view.host,
      "source-writeback-conflict",
    );
    expect(conflict.value).toBe("refuse");
    expect(conflict.textContent).toContain("Refuse and show both values");
    expect(view.host.textContent).toContain("Read from column Stage");
    expect(view.host.textContent).toContain("Not written to source (1)");
    const open = byTestId(view.host, "source-writeback-open-list");
    expect(open.textContent).toContain("pipeline_stage set to Scoped");
    expect(open.textContent).toContain("The connection does not allow edits.");
    expect(
      byTestId<HTMLButtonElement>(view.host, "source-writeback-save").disabled,
    ).toBe(true);
    await view.unmount();
  });

  it("saves an edited policy and value map, and nothing before Save", async () => {
    let saved: unknown = null;
    routes[`PUT ${BASE}/source-writeback`] = (init) => {
      saved = JSON.parse(String(init?.body));
      return state(saved as SourceWritebackSettings);
    };
    const view = await render();
    await act(async () =>
      setValue(byTestId(view.host, "source-writeback-conflict"), "lodge_wins"),
    );
    await act(async () =>
      byTestId(view.host, "source-writeback-add-pair-pipeline_stage").click(),
    );
    const [lodge, source] = Array.from(
      byTestId(
        view.host,
        "source-writeback-property-pipeline_stage",
      ).querySelectorAll("input"),
    );
    await act(async () => setValue(lodge, "Scoped"));
    await act(async () => setValue(source, "Work Scoped"));
    expect(saved).toBeNull();
    await act(async () => byTestId(view.host, "source-writeback-save").click());
    expect(saved).toEqual({
      conflict: "lodge_wins",
      properties: {
        pipeline_stage: {
          sources: [],
          inverse_values: { Scoped: "Work Scoped" },
        },
      },
    });
    expect(
      byTestId<HTMLButtonElement>(view.host, "source-writeback-save").disabled,
    ).toBe(true);
    await view.unmount();
  });

  it("refuses to save a Lodge value mapped twice", async () => {
    routes[`GET ${BASE}/source-writeback`] = () =>
      state({
        properties: {
          pipeline_stage: {
            sources: [],
            inverse_values: { Scoped: "Work Scoped" },
          },
        },
      });
    const view = await render();
    await act(async () =>
      byTestId(view.host, "source-writeback-add-pair-pipeline_stage").click(),
    );
    const inputs = byTestId(
      view.host,
      "source-writeback-property-pipeline_stage",
    ).querySelectorAll("input");
    await act(async () => setValue(inputs[2], "Scoped"));
    expect(view.host.textContent).toContain(
      'maps the Lodge value "Scoped" twice',
    );
    expect(
      byTestId<HTMLButtonElement>(view.host, "source-writeback-save").disabled,
    ).toBe(true);
    await view.unmount();
  });

  it("shows suggested pairs and confirms one into the draft without saving", async () => {
    routes[`GET ${BASE}/source-writeback/suggestions?property=pipeline_stage`] =
      () => ({
        property: "pipeline_stage",
        suggestions: [
          {
            datatable_id: SYNCED,
            table_name: "Site Log / Repairs",
            column: "Status",
            inverse_values: { Scoped: "Work Scoped" },
            observed: [
              {
                lodge_value: "Scoped",
                source_value: "Work Scoped",
                rows: 14,
              },
            ],
            agreement: 1,
          },
        ],
      });
    const view = await render();
    await act(async () =>
      byTestId(view.host, "source-writeback-suggest-pipeline_stage").click(),
    );
    const suggestions = byTestId(view.host, "source-writeback-suggestions");
    expect(suggestions.textContent).toContain(
      "Site Log / Repairs, column Status",
    );
    expect(suggestions.textContent).toContain(
      "Scoped in Lodge, Work Scoped in the source (14 rows)",
    );
    await act(async () =>
      byTestId(view.host, "source-writeback-use-suggestion").click(),
    );
    const property = byTestId(
      view.host,
      "source-writeback-property-pipeline_stage",
    );
    expect(property.textContent).toContain(
      "Site Log / Repairs, column Status",
    );
    const values = Array.from(property.querySelectorAll("input")).map(
      (input) => input.value,
    );
    expect(values).toEqual(["Scoped", "Work Scoped"]);
    expect(
      vi.mocked(apiFetch).mock.calls.some(([, init]) => init?.method === "PUT"),
    ).toBe(false);
    expect(
      byTestId<HTMLButtonElement>(view.host, "source-writeback-save").disabled,
    ).toBe(false);
    await view.unmount();
  });

  it("retries an open edit and reloads the list", async () => {
    let open = [OPEN];
    routes[`GET ${BASE}/source-writebacks?open_only=true`] = () => ({
      items: open,
      limit: 200,
    });
    routes["POST /ontology/tabular/source-writebacks/wb-1/retry"] = () => {
      open = [];
      return { source_writeback: [{ status: "written", locations: ["F12"] }] };
    };
    const view = await render();
    await act(async () =>
      byTestId(view.host, "source-writeback-retry-wb-1").click(),
    );
    expect(
      byTestId(view.host, "source-writeback-open-empty").textContent,
    ).toContain("Every edit has reached its source.");
    await view.unmount();
  });

  it("keeps earlier edits visible when loading the next page", async () => {
    routes[`GET ${BASE}/source-writebacks?open_only=true`] = () => ({
      items: [OPEN],
      has_more: true,
    });
    routes[`GET ${BASE}/source-writebacks?open_only=true&offset=1`] = () => ({
      items: [{ ...OPEN, id: "wb-2" }],
      has_more: false,
    });
    const view = await render();
    await act(async () => byTestId(view.host, "source-writeback-more").click());
    expect(byTestId(view.host, "source-writeback-retry-wb-1")).toBeTruthy();
    expect(byTestId(view.host, "source-writeback-retry-wb-2")).toBeTruthy();
    expect(
      view.host.querySelector('[data-testid="source-writeback-more"]'),
    ).toBeNull();
    await view.unmount();
  });

  it("reports a failed second write even when the first one succeeded", async () => {
    const { toast } = await import("sonner");
    routes["POST /ontology/tabular/source-writebacks/wb-1/retry"] = () => ({
      source_writeback: [
        { status: "written" },
        { status: "not_written", message: "Reconnect" },
      ],
    });
    const view = await render();
    await act(async () =>
      byTestId(view.host, "source-writeback-retry-wb-1").click(),
    );
    expect(toast.error).toHaveBeenCalledWith(
      "Still not written to the source: Reconnect",
    );
    await view.unmount();
  });

  it("names the conflict when a retry is refused", async () => {
    const { toast } = await import("sonner");
    routes["POST /ontology/tabular/source-writebacks/wb-1/retry"] = () => {
      throw new ApiRequestError({
        status: 409,
        message: "Refused",
        rawDetail: {
          message: "Refused",
          source_writeback: [
            {
              status: "conflict_refused",
              message: "The sheet now holds Signed.",
            },
          ],
        },
      });
    };
    const view = await render();
    await act(async () =>
      byTestId(view.host, "source-writeback-retry-wb-1").click(),
    );
    expect(toast.error).toHaveBeenCalledWith("The sheet now holds Signed.");
    await view.unmount();
  });
});
