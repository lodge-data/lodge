// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { setApiFetchTransport } from "@/api/client";
import { MERGE_PROPOSALS_RETRY_MS } from "./schemaApi";
import { PropertiesPanel } from "./SchemaPropertiesPanel";

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

const definition = {
  id: "def-city",
  name: "city",
  display_name: null,
  value_type: "string",
  enum_values: [],
  aliases: [],
  value_aliases: {},
  description: null,
};
const proposal = {
  property_name: "city",
  values: [
    { value: "St. Paul", count: 2 },
    { value: "St Paul", count: 1 },
  ],
  suggested_canonical: "St. Paul",
  reason: "punctuation_variants",
};

let root: Root;
let host: HTMLDivElement;
let proposalAnswers: Response[];
let proposalRequests: number;

beforeEach(() => {
  vi.useFakeTimers();
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  proposalRequests = 0;
  setApiFetchTransport(async (path) => {
    if (path.includes("/admin/ontology/property-definitions")) {
      return Response.json([definition]);
    }
    if (path.includes("/ontology/entities/facets")) {
      return Response.json({ filterable_properties: [{
        key: "city", count: 3,
        top_values: [{ value: "St. Paul", count: 2 }, { value: "St Paul", count: 1 }],
      }] });
    }
    if (path.includes("/property-values/merge-proposals")) {
      proposalRequests += 1;
      return proposalAnswers.shift() ?? Response.json([proposal]);
    }
    throw new Error(`unexpected request ${path}`);
  });
});

afterEach(() => {
  act(() => root.unmount());
  host.remove();
  setApiFetchTransport(null);
  vi.useRealTimers();
});

/** Let pending requests resolve without moving the clock. */
async function settle() {
  for (let round = 0; round < 5; round += 1) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
  }
}

it("shows suggestions as computing, then asks again until they are ready", async () => {
  const onBrowseRecords = vi.fn();
  proposalAnswers = [
    Response.json(
      { detail: "Merge suggestions are still being computed." },
      { status: 503, headers: { "Retry-After": "15" } },
    ),
  ];

  await act(async () => root.render(
    <PropertiesPanel projectId="project" onBrowseRecords={onBrowseRecords} />,
  ));
  await settle();

  expect(host.textContent).toContain("Computing…");
  expect(host.textContent).toContain("Suggestion preview: up to 50,000 distinct values.");
  const browse = Array.from(host.querySelectorAll("button")).find(
    (button) => button.textContent === "Browse source items",
  );
  await act(async () => browse?.click());
  expect(onBrowseRecords).toHaveBeenCalledOnce();
  expect(host.textContent).not.toContain("Unable to load");
  expect(proposalRequests).toBe(1);

  await act(async () => {
    await vi.advanceTimersByTimeAsync(MERGE_PROPOSALS_RETRY_MS);
  });
  await settle();

  expect(proposalRequests).toBe(2);
  expect(host.textContent).not.toContain("Computing…");
  expect(host.textContent).toContain("1 suggested");
});


it("shows actual facet counts and values from the server wire format", async () => {
  proposalAnswers = [Response.json([proposal])];
  await act(async () => root.render(
    <PropertiesPanel projectId="project" onBrowseRecords={vi.fn()} />,
  ));
  await settle();
  const row = host.querySelector("tbody tr");
  expect(row?.textContent).toContain("3");
  await act(async () => row?.dispatchEvent(new MouseEvent("click", { bubbles: true })));
  const dialog = document.querySelector('[role="dialog"]');
  expect(dialog?.textContent).toContain("Top values (2)");
  expect(dialog?.textContent).toContain("St. Paul");
  expect(dialog?.textContent).toContain("St Paul");
});
