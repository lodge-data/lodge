import { describe, expect, it, vi } from "vitest";
import { createNetworkReads } from "../../../../sdks/typescript/src/network";
import { queryParams } from "./appApiProxyBridge";
const id = "11111111-1111-4111-8111-111111111111";
describe("ontology graph read", () => {
  it("reads a bounded cohort from canonical graph with the requested layer", async () => {
    const get = vi.fn().mockResolvedValue({ nodes: [], edges: [], meta: {} });
    const sdk = createNetworkReads({ get, getBinary: vi.fn() }, "project");
    await sdk.getOntologyGraph({
      centerEntityIds: [id],
      layer: "all",
      hops: 3,
    });
    expect(get).toHaveBeenCalledWith("/network/graph", {
      project_id: "project",
      center_entity_id: [id],
      compact: true,
      include_totals: false,
      layer: "all",
      hops: 3,
      max_nodes: 5000,
      max_edges: 10000,
    });
    expect(
      queryParams("host-project", {
        project_id: "attacker-project",
        layer: "all",
      }).get("project_id"),
    ).toBe("host-project");
  });
  it("rejects unsupported layers, malformed IDs and excessive scope before transport", async () => {
    const get = vi.fn();
    const sdk = createNetworkReads({ get, getBinary: vi.fn() }, "project");
    await expect(
      sdk.getOntologyGraph({ centerEntityIds: ["invalid"] }),
    ).rejects.toThrow();
    await expect(
      sdk.getOntologyGraph({ centerEntityIds: [id], layer: "actor" as "all" }),
    ).rejects.toThrow();
    await expect(
      sdk.getOntologyGraph({ centerEntityIds: [id], hops: 4 }),
    ).rejects.toThrow();
    expect(get).not.toHaveBeenCalled();
  });
});

describe("typed ontology dependency reads", () => {
  it("passes bounded directional rules over a project-scoped read transport", async () => {
    const post = vi
      .fn()
      .mockResolvedValue({ nodes: [], edges: [], states: {}, complete: true });
    const sdk = createNetworkReads({ post, getBinary: vi.fn() }, "project");
    await sdk.getOntologyDependencies({
      entityIds: [id],
      rules: [
        {
          state: "root",
          relationshipType: "uses",
          direction: "inbound",
          nextState: "part",
        },
      ],
    });
    expect(post).toHaveBeenCalledWith(
      "/ontology/dependencies",
      { project_id: "project" },
      expect.objectContaining({
        entity_ids: [id],
        layer: "all",
        rules: [
          {
            state: "root",
            relationship_type: "uses",
            direction: "inbound",
            next_state: "part",
            entity_types: [],
          },
        ],
      }),
      { read: true },
    );
  });
  it("refuses malformed scope and incomplete traversal results", async () => {
    const post = vi
      .fn()
      .mockResolvedValue({ nodes: [], edges: [], complete: false });
    const sdk = createNetworkReads({ post, getBinary: vi.fn() }, "project");
    await expect(
      sdk.getOntologyDependencies({ entityIds: ["bad"], rules: [] }),
    ).rejects.toThrow();
    expect(post).not.toHaveBeenCalled();
    await expect(
      sdk.getOntologyDependencies({
        entityIds: [id],
        rules: [
          {
            state: "root",
            relationshipType: "uses",
            direction: "inbound",
            nextState: "part",
          },
        ],
      }),
    ).rejects.toThrow("Incomplete dependency result");
  });
});
