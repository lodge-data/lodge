// @vitest-environment jsdom
import { act, useEffect, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";

import { EntityInfoPage } from "./EntityInfoPage";

const reads = vi.hoisted(() => ({
  entity: { status: "loading" } as Record<string, unknown>,
  commonMounts: [] as Array<string | undefined>,
}));

vi.mock("@/modules/asset-info/useAssetFetch", () => ({
  useAssetFetch: (path: string | null) =>
    path?.includes("/timeseries")
      ? { status: "ready", data: [] }
      : reads.entity,
}));
vi.mock("@/modules/asset-info/useCanonicalAssetRoute", () => ({
  useCanonicalAssetRoute: () => undefined,
}));
vi.mock("@/modules/lineage/useAssetCitations", () => ({
  useAssetCitations: () => ({ citations: [] }),
}));
vi.mock("@/modules/asset-info/AssetInfoLayout", () => ({
  AssetInfoLayout: ({
    children,
    loading,
  }: {
    children: ReactNode;
    loading?: unknown;
  }) => <main data-loading={loading ? "yes" : "no"}>{children}</main>,
  AssetInfoSectionSkeleton: () => <div data-testid="section-skeleton" />,
  AssetInfoToolSkeleton: () => null,
  ErrorView: () => null,
}));
vi.mock("@/modules/asset-info/AssetInfoCommonSections", () => ({
  AssetInfoCommonSections: ({ assetId }: { assetId?: string }) => {
    useEffect(() => {
      reads.commonMounts.push(assetId);
    }, [assetId]);
    return <div data-testid="common-sections" />;
  },
}));
vi.mock("@/modules/asset-info/AssetInfoTabs", () => ({
  AssetInfoTabs: () => <div data-testid="drilldown-tabs" />,
}));
vi.mock("@/modules/network-analysis/EntityMediaSection", () => ({
  EntityMediaSection: () => null,
}));
vi.mock("./entity-info/EntityProfileSummary", () => ({
  EntityProfileSummary: () => <div data-testid="profile-summary" />,
}));
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

let root: ReturnType<typeof createRoot> | undefined;

function page() {
  return (
    <MemoryRouter initialEntries={["/projects/project-one/entities/team-one"]}>
      <Routes>
        <Route
          path="/projects/:projectId/entities/:assetId"
          element={<EntityInfoPage />}
        />
      </Routes>
    </MemoryRouter>
  );
}

afterEach(() => {
  act(() => root?.unmount());
  root = undefined;
  reads.entity = { status: "loading" };
  reads.commonMounts = [];
  document.body.innerHTML = "";
});

it("starts the id-only section reads while the record loads and keeps them mounted", async () => {
  const host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () => root!.render(page()));

  expect(host.querySelector("main")?.dataset.loading).toBe("yes");
  expect(host.querySelector('[data-testid="common-sections"]')).not.toBeNull();
  expect(reads.commonMounts).toEqual(["team-one"]);

  reads.entity = {
    status: "ready",
    refetch: vi.fn(),
    data: {
      id: "team-one",
      canonical_name: "Team One",
      entity_type: "team",
      properties: {},
      relationships: [],
      mention_count: 0,
    },
  };
  await act(async () => root!.render(page()));

  expect(host.querySelector("main")?.dataset.loading).toBe("no");
  expect(host.querySelector('[data-testid="profile-summary"]')).not.toBeNull();
  // Same instance across the load: the reads it started are not repeated.
  expect(reads.commonMounts).toEqual(["team-one"]);
});
