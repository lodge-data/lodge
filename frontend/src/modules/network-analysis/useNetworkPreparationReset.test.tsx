// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { apiReadScope } from "@/api/readScope";
import { NETWORK_PREPARATION_EVENT } from "@/api/networkPreparation";
import { useNetworkPreparationReset } from "./useNetworkPreparationReset";

it("clears old graph data once per new preparation and ignores facet pages and other scopes", async () => {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  const reset = vi.fn();
  function Probe() { useNetworkPreparationReset("p", reset); return null; }
  const root = createRoot(document.createElement("div"));
  const progress = (path: string, projectId = "p", scope = apiReadScope(), id = "job") => {
    window.dispatchEvent(new CustomEvent(NETWORK_PREPARATION_EVENT, { detail: {
      path, projectId, scope, request: { id, status: "running" },
    }}));
  };
  try {
    await act(async () => root.render(<Probe />));
    await act(async () => {
      progress("/embeds/token/graph/type-counts");
      progress("/network/graph", "other");
      progress("/network/graph", "p", -1);
    });
    expect(reset).not.toHaveBeenCalled();
    await act(async () => { progress("/network/graph?project_id=p"); progress("/network/graph"); });
    expect(reset).toHaveBeenCalledTimes(1);
    await act(async () => progress("/network/graph", "p", apiReadScope(), "new-job"));
    expect(reset).toHaveBeenCalledTimes(2);
  } finally { await act(async () => root.unmount()); }
});
