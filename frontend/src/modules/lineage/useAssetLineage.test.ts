// @vitest-environment jsdom
import { act, createElement } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ apiFetch: vi.fn() }));

vi.mock("@/api/client", () => ({
  apiFetch: mocks.apiFetch,
  readIdentityKey: (path: string) => path,
}));

import { invalidateApiReads } from "@/api/readScope";
import { useAssetLineage, type LineageLoadState } from "./useAssetLineage";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;
let latest: LineageLoadState | null = null;

function Probe({ depth }: { depth: number }) {
  latest = useAssetLineage("entity", "e1", depth);
  return null;
}

async function render(depth: number) {
  await act(async () => {
    root!.render(createElement(Probe, { depth }));
  });
}

beforeEach(() => {
  invalidateApiReads();
  mocks.apiFetch.mockReset();
  mocks.apiFetch.mockImplementation(async (path: string) => ({ path, nodes: [], edges: [] }));
  root = createRoot(document.createElement("div"));
});

afterEach(() => {
  act(() => root?.unmount());
  root = null;
  latest = null;
});

describe("useAssetLineage", () => {
  it("reads the full upstream chain once, whatever the hop count", async () => {
    await render(2);
    await render(8);

    const paths = mocks.apiFetch.mock.calls.map(([path]) => path as string);
    expect(paths.filter((path) => path.includes("direction=upstream"))).toEqual([
      "/assets/entity/e1/lineage?direction=upstream&full=true",
    ]);
    expect(paths.filter((path) => path.includes("direction=downstream"))).toEqual([
      expect.stringContaining("depth=2"),
      expect.stringContaining("depth=8"),
    ]);
    expect(latest?.status).toBe("ready");
    if (latest?.status === "ready") {
      expect((latest.downstream as unknown as { path: string }).path).toContain("depth=8");
    }
  });
});
