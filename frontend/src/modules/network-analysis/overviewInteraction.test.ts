import { describe, expect, it } from "vitest";
import { ApiRequestError } from "@/api/response";
import type { PackedNetworkBinaryGraph } from "./network-binary-format";
import { MAX_INTERACTION_RETRIES, upgradeOverviewToInteractive, type OverviewUpgrade } from "./overviewInteraction";

function graph(tag: string, interactionReady: boolean, signature: string): PackedNetworkBinaryGraph {
  return {
    nodeCount: 2,
    edgeCount: 0,
    meta: {
      total_entities: 2, total_relationships: 0, returned_nodes: 2, returned_edges: 0, communities_detected: 1,
      type_counts: {}, relationship_type_counts: {},
      graph_projection: { status: "fresh", signature, current_signature: signature },
    },
    entityTypes: [],
    relationshipTypes: [],
    interactionReady,
    coordinateSpace: "projection",
    arrays: {} as PackedNetworkBinaryGraph["arrays"],
    nodeIdAt: (i) => (interactionReady ? `${tag}-${i}` : `__overview:${i}`),
    nodeIndexOf: (id) => (interactionReady ? Number(id.split("-").pop()) : undefined),
    nodeLabelAt: (i) => (interactionReady ? `${tag} label ${i}` : `__overview:${i}`),
    entityTypeAt: () => "part",
    edgeIdAt: (i) => String(i),
  };
}

const preparing = () =>
  new ApiRequestError({
    status: 202,
    message: "network binary graph projection is being prepared",
    rawDetail: { message: "network binary graph projection is being prepared", graph_projection: { status: "stale" } },
  });

/** Runs the upgrade to completion, executing scheduled retries immediately. */
async function run(
  responses: Record<"ids" | "window", (() => PackedNetworkBinaryGraph)[]>,
  isCurrent = () => true,
  overview = graph("overview", false, "build-a"),
) {
  const calls: string[] = [];
  const applied: { graph: PackedNetworkBinaryGraph; replacedOverview: boolean }[] = [];
  const delays: number[] = [];
  let failed = false;
  const pending: (() => void)[] = [];
  const u: OverviewUpgrade = {
    overview,
    fetchArtifact: async (kind) => {
      calls.push(kind);
      const next = responses[kind].shift();
      if (!next) throw new Error(`unexpected ${kind} request`);
      return next();
    },
    isCurrent,
    apply: (g, replacedOverview) => applied.push({ graph: g, replacedOverview }),
    fail: () => { failed = true; },
    schedule: (retry, delayMs) => { delays.push(delayMs); pending.push(retry); },
  };
  await upgradeOverviewToInteractive(u);
  while (pending.length) { pending.shift()!(); await new Promise((r) => setTimeout(r, 0)); }
  return { calls, applied, delays, failed };
}

describe("upgradeOverviewToInteractive", () => {
  it("merges the id map when it matches the overview's build", async () => {
    const r = await run({ ids: [() => graph("ids", true, "build-a")], window: [] });
    expect(r.applied).toHaveLength(1);
    expect(r.applied[0].graph.interactionReady).toBe(true);
    expect(r.applied[0].graph.nodeLabelAt(1)).toBe("ids label 1");
    expect(r.applied[0].replacedOverview).toBe(false);
  });

  it("keeps retrying while the server is still preparing the id map (the 202 that used to strand the pane)", async () => {
    const r = await run({
      ids: [() => { throw preparing(); }, () => { throw preparing(); }, () => graph("ids", true, "build-a")],
      window: [],
    });
    expect(r.calls).toEqual(["ids", "ids", "ids"]);
    expect(r.applied[0].graph.interactionReady).toBe(true);
    expect(r.failed).toBe(false);
  });

  it("loads the regular window when the id map belongs to another build", async () => {
    const r = await run({ ids: [() => graph("ids", true, "build-b")], window: [() => graph("window", true, "build-b")] });
    expect(r.calls).toEqual(["ids", "window"]);
    expect(r.applied[0].graph.nodeLabelAt(0)).toBe("window label 0");
    expect(r.applied[0].replacedOverview).toBe(true);
  });

  it("reports a persistent failure instead of staying silently non-interactive", async () => {
    const fail = () => { throw new Error("network down"); };
    const r = await run({ ids: Array.from({ length: MAX_INTERACTION_RETRIES + 1 }, () => fail), window: [] });
    expect(r.applied).toHaveLength(0);
    expect(r.failed).toBe(true);
    expect(r.delays).toEqual([1000, 2000, 4000, 8000]);
  });

  it("does nothing once a newer load has replaced the overview", async () => {
    const r = await run({ ids: [() => graph("ids", true, "build-a")], window: [] }, () => false);
    expect(r.applied).toHaveLength(0);
    expect(r.failed).toBe(false);
  });

  it("gives a window packed without names the id map's names, joined by entity id", async () => {
    // The window holds 2 nodes; the id map holds 3, in another order.
    const nameless: PackedNetworkBinaryGraph = {
      ...graph("window", true, "build-a"),
      hasNodeLabels: false,
      nodeIdAt: (i) => ["e-b", "e-a"][i] ?? "",
      nodeLabelAt: (i) => ["e-b", "e-a"][i] ?? "",
    };
    const ids: PackedNetworkBinaryGraph = {
      ...graph("ids", true, "build-a"),
      nodeCount: 3,
      nodeIdAt: (i) => ["e-a", "e-c", "e-b"][i] ?? "",
      nodeIndexOf: (id) => ({ "e-a": 0, "e-c": 1, "e-b": 2 } as Record<string, number>)[id],
      nodeLabelAt: (i) => ["Steel plate", "Housing", "Bracket"][i] ?? "",
    };
    const r = await run({ ids: [() => ids], window: [] }, () => true, nameless);
    expect(r.calls).toEqual(["ids"]);
    expect(r.applied[0].graph.hasNodeLabels).toBe(true);
    expect(r.applied[0].graph.nodeLabelAt(0)).toBe("Bracket");
    expect(r.applied[0].graph.nodeLabelAt(1)).toBe("Steel plate");
    expect(r.applied[0].replacedOverview).toBe(false);
  });

  it("names the fallback window too when it was packed without names", async () => {
    const namelessWindow: PackedNetworkBinaryGraph = { ...graph("window", true, "build-b"), hasNodeLabels: false, nodeLabelAt: (i) => `window-${i}` };
    const r = await run({ ids: [() => graph("ids", true, "build-b")], window: [() => namelessWindow] });
    expect(r.calls).toEqual(["ids", "window"]);
    expect(r.applied[0].graph.nodeLabelAt(1)).toBe("ids label 1");
  });
});
