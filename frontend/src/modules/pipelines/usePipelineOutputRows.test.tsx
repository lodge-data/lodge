// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { usePipelineOutputRows } from "./usePipelineOutputRows";
const fetchRows = vi.hoisted(() => vi.fn());
vi.mock("./managedPipelineRunsApi", () => ({
  fetchPipelineOutputJsonRows: fetchRows,
}));
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

it("loads real row arrays and explains a wrong output response without calling filter on it", async () => {
  const host = document.createElement("div");
  const root = createRoot(host);
  function Harness({ index }: { index: number }) {
    const state = usePipelineOutputRows(
      true,
      true,
      "run",
      "ingest",
      index,
      String(index),
    );
    return (
      <output>
        {state?.error ?? state?.rows?.map((row) => row.team).join(",")}
      </output>
    );
  }
  try {
    fetchRows.mockResolvedValueOnce([{ team: "Home" }]);
    await act(async () => root.render(<Harness index={1} />));
    expect(host.textContent).toBe("Home");
    fetchRows.mockResolvedValueOnce({ asset_kind: "ingestion_job" });
    await act(async () => root.render(<Harness index={0} />));
    expect(host.textContent).toContain("did not return table rows");
    expect(host.textContent).not.toContain("filter");
  } finally {
    await act(async () => root.unmount());
  }
});
