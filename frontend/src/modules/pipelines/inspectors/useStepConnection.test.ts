import { describe, expect, it } from "vitest";

import type { ManagedPipelineNodeRead } from "../api";
import { stepConnectionRequirement } from "./useStepConnection";

function node(config: Record<string, unknown>): ManagedPipelineNodeRead {
  return { node_key: "write", node_type: "connector_write", config } as ManagedPipelineNodeRead;
}

describe("connected-app write step connection", () => {
  it("asks for the provider's write grant for the configured record type", () => {
    expect(
      stepConnectionRequirement(
        node({ connector_type: "quickbooks", record_type: "Vendor", operation: "update" }),
      ),
    ).toEqual({
      connector_type: "quickbooks",
      actions: ["quickbooks.Vendor.update"],
      background: false,
    });
  });

  it("defaults to create and needs no grant until a record type is chosen", () => {
    expect(
      stepConnectionRequirement(node({ connector_type: "hubspot", record_type: "Contact" }))
        ?.actions,
    ).toEqual(["hubspot.Contact.create"]);
    expect(stepConnectionRequirement(node({ connector_type: "quickbooks" }))).toBeNull();
  });
});
