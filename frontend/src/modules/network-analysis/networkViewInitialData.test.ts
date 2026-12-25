import { describe, expect, it } from "vitest";
import { networkViewInitialData } from "./networkViewInitialData";

describe("networkViewInitialData", () => {
  it("keeps the geographic URL state when a workspace id is present", () => {
    const graphs = [{ kind: "ontology" as const, view: "geographic" as const }];

    expect(
      networkViewInitialData(
        graphs,
        "aaaaaaaa-0000-4000-8000-000000000007",
      ),
    ).toEqual({
      workspace_id: "aaaaaaaa-0000-4000-8000-000000000007",
      graphs,
    });
  });

  it("uses graph state alone before the workspace is created", () => {
    const graphs = [{ kind: "ontology" as const }];
    expect(networkViewInitialData(graphs, null)).toEqual({ graphs });
  });
});
