// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { MemoryRouter, Route, Routes, useParams } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";

import { useAssetFetch } from "./useAssetFetch";
import { useCanonicalAssetRoute } from "./useCanonicalAssetRoute";

const network = vi.hoisted(() => ({ paths: [] as string[] }));
vi.mock("@/api/client", async (importActual) => ({
  ...(await importActual<typeof import("@/api/client")>()),
  // The network never answers: anything the page shows came from the seed.
  apiFetch: (path: string) => {
    network.paths.push(path);
    return new Promise(() => undefined);
  },
}));
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

const answered = { id: "survivor", canonical_name: "Survivor" };
const seen: string[] = [];
const entityPath = (assetId: string) => `/ontology/entities/${assetId}`;

function Page() {
  const { assetId } = useParams<{ assetId: string }>();
  const state = useAssetFetch<typeof answered>(entityPath(assetId!));
  seen.push(`${assetId}:${state.status}`);
  // The requested id is answered by its survivor, as a merged-away id is.
  const loaded = assetId === "merged" ? answered : undefined;
  useCanonicalAssetRoute(
    "entities",
    "p",
    assetId,
    loaded?.id,
    entityPath,
    loaded,
  );
  return null;
}

afterEach(() => {
  seen.length = 0;
  network.paths.length = 0;
  document.body.innerHTML = "";
});

it("paints the moved page from the answer that moved it", async () => {
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  await act(async () =>
    root.render(
      <MemoryRouter initialEntries={["/projects/p/entities/merged"]}>
        <Routes>
          <Route path="/projects/p/entities/:assetId" element={<Page />} />
        </Routes>
      </MemoryRouter>,
    ),
  );

  const survivorRenders = seen.filter((entry) => entry.startsWith("survivor:"));
  expect(survivorRenders[0]).toBe("survivor:ready");
  expect(survivorRenders).not.toContain("survivor:loading");
  // It still revalidates in the background.
  expect(network.paths).toContain("/ontology/entities/survivor");
  act(() => root.unmount());
});
