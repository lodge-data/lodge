// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { apiFetch } from "@/api/client";
import { invalidateApiContext, invalidateApiReads } from "@/api/readScope";
import { useWorkspaceEntityFacets } from "./useWorkspaceEntityFacets";

vi.mock("@/api/client", () => ({ apiFetch: vi.fn() }));
let root: Root;
let current: ReturnType<typeof useWorkspaceEntityFacets>;
function Probe() {
  current = useWorkspaceEntityFacets("project", true, "");
  return null;
}
const response = (name: string) => ({
  entity_types: [{ name, count: 1 }],
  filterable_properties: [],
  filter_format: "",
});
const render = () => act(async () => root.render(<Probe />));
beforeEach(() => {
  (globalThis as Record<string, unknown>).IS_REACT_ACT_ENVIRONMENT = true;
  vi.clearAllMocks();
  root = createRoot(document.createElement("div"));
});
afterEach(async () => act(async () => root.unmount()));

it("invalidates cached type counts when the authorized read scope changes", async () => {
  let resolve!: (value: never) => void;
  vi.mocked(apiFetch)
    .mockResolvedValueOnce(response("Finance") as never)
    .mockImplementationOnce(
      () =>
        new Promise((done) => {
          resolve = done;
        }),
    );
  await render();
  expect(current.state).toMatchObject({
    status: "ready",
    facets: { entity_types: [{ name: "Finance" }] },
  });
  invalidateApiContext();
  await render();
  expect(current.state).toEqual({ status: "idle" });
  await act(async () => resolve(response("Operations") as never));
  expect(current.state).toMatchObject({
    status: "ready",
    facets: { entity_types: [{ name: "Operations" }] },
  });
});

it("does not publish a previous scope's late counts", async () => {
  let resolve!: (value: never) => void;
  vi.mocked(apiFetch)
    .mockImplementationOnce(
      () =>
        new Promise((done) => {
          resolve = done;
        }),
    )
    .mockResolvedValueOnce(response("Current") as never);
  await render();
  invalidateApiContext();
  await render();
  await act(async () => resolve(response("Previous") as never));
  expect(current.state).toMatchObject({
    status: "ready",
    facets: { entity_types: [{ name: "Current" }] },
  });
  expect(vi.mocked(apiFetch).mock.calls[0][1]?.signal?.aborted).toBe(true);
});

it("keeps loaded type counts when an unrelated write invalidates reads", async () => {
  vi.mocked(apiFetch).mockResolvedValueOnce(response("Finance") as never);
  await render();
  invalidateApiReads();
  await render();
  expect(current.state).toMatchObject({
    status: "ready",
    facets: { entity_types: [{ name: "Finance" }] },
  });
  expect(apiFetch).toHaveBeenCalledTimes(1);
});
