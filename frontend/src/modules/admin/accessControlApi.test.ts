import { describe, expect, it } from "vitest";

import { accessControlRequest } from "./accessControlApi";

describe("accessControlRequest", () => {
  it("binds system-admin requests to the selected tenant", () => {
    const request = accessControlRequest("tenant-1", {
      method: "POST",
      headers: { "X-Existing": "kept" },
    });

    expect(request.method).toBe("POST");
    expect(request.headers).toEqual({
      "x-existing": "kept",
      "X-Tenant-Id": "tenant-1",
    });
  });

  it("leaves tenant-admin requests unchanged", () => {
    const request = { method: "DELETE" };
    expect(accessControlRequest(null, request)).toBe(request);
  });
});
