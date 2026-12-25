import { describe, expect, it } from "vitest";

import type { ModelComputeCapacity } from "./api";
import { modelComputeGap } from "./modelComputeGap";

function capacity(profiles: Array<{ provider: string; runners_online?: number | null }>): ModelComputeCapacity {
  return { profiles } as unknown as ModelComputeCapacity;
}

describe("modelComputeGap", () => {
  it("reports a project with no compute policy as not set up", () => {
    expect(modelComputeGap({ capacity: null, videoModel: null, canRun: false })).toBe("not_set_up");
    expect(modelComputeGap({ capacity: null, videoModel: true, canRun: false })).toBe("not_set_up");
  });

  it("does not offer GPU machines for a tabular model they cannot run", () => {
    expect(modelComputeGap({ capacity: null, videoModel: false, canRun: false })).toBe("no_matching_compute");
    expect(modelComputeGap({ capacity: capacity([]), videoModel: false, canRun: false })).toBe("no_matching_compute");
    expect(modelComputeGap({ capacity: capacity([]), videoModel: false, canRun: true })).toBeNull();
  });

  it("asks for a GPU group when a video model has none", () => {
    const azureOnly = capacity([{ provider: "azure_ml_serverless" }]);
    expect(modelComputeGap({ capacity: azureOnly, videoModel: true, canRun: true })).toBe("no_gpu_group");
  });

  it("warns that runs wait when no machine in any group is online", () => {
    const offline = capacity([{ provider: "self_hosted", runners_online: 0 }]);
    const online = capacity([
      { provider: "self_hosted", runners_online: 0 },
      { provider: "self_hosted", runners_online: 1 },
    ]);
    expect(modelComputeGap({ capacity: offline, videoModel: true, canRun: true })).toBe("no_gpu_online");
    expect(modelComputeGap({ capacity: online, videoModel: true, canRun: true })).toBeNull();
  });

  it("shows nothing at portfolio level once a policy exists", () => {
    expect(modelComputeGap({ capacity: capacity([]), videoModel: null, canRun: false })).toBeNull();
  });
});
