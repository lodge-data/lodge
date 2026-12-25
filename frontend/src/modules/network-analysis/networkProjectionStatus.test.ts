import { describe, expect, it } from "vitest";
import { ApiRequestError } from "@/api/client";
import { preparingProjectionMeta } from "./networkProjectionStatus";

const graphProjection = {
  status: "missing" as const,
  can_recompute: false,
};

function preparingError(message: string, status = 202) {
  return new ApiRequestError({
    status,
    message,
    rawDetail: {
      message,
      graph_projection: graphProjection,
    },
  });
}

describe("preparingProjectionMeta", () => {
  it.each([
    "network binary graph projection is being prepared",
    "network binary graph window is being prepared",
  ])("recognizes the non-error preparation response: %s", (message) => {
    expect(preparingProjectionMeta(preparingError(message))).toMatchObject({
      graph_projection: graphProjection,
      returned_nodes: 0,
      returned_edges: 0,
    });
  });

  it("does not hide an unrelated conflict", () => {
    expect(
      preparingProjectionMeta(
        preparingError("network projection could not be built", 409),
      ),
    ).toBeNull();
  });
});
