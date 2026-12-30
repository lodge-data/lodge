// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";

import { useBuildMap, type BuildMap } from "./useBuildMap";

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

vi.mock("@/api/client", () => ({
  apiFetch: vi.fn((path: string) =>
    Promise.resolve(
      path.startsWith("/admin/entity-types")
        ? [{ name: "team", display_name: "Team", created_at: "2026-12-30" }]
        : { entity_types: [{ name: "team", count: 806 }] },
    ),
  ),
}));
vi.mock("@/modules/pipelines/connectorAdminApi", () => ({
  listRelationshipTypes: vi.fn(() => Promise.resolve([])),
}));
vi.mock("@/modules/transforms/api", () => ({
  fetchProjectConnectors: vi.fn(() => Promise.resolve([])),
}));
vi.mock("@/modules/workspace/api", () => ({
  fetchProjectWorkspace: vi.fn(() => Promise.resolve({ assets: [] })),
}));

it("clears the cards when the person goes back a step, and shows them again on return", async () => {
  let map: BuildMap | undefined;
  function Page({ live }: { live: boolean }) {
    map = useBuildMap("p1", live);
    return null;
  }
  const root = createRoot(document.createElement("div"));
  const show = (live: boolean) => act(async () => root.render(<Page live={live} />));

  await show(true);
  expect(map?.counts).toEqual({ team: 806 });
  await show(false);
  expect(map?.objects).toEqual([]);
  expect(map?.counts).toEqual({});
  await show(true);
  expect(map?.objects).toHaveLength(1);
  await act(async () => root.unmount());
});
