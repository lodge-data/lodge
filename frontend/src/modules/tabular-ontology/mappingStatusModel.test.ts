import { describe, expect, it } from "vitest";
import { ApiRequestError } from "@/api/response";
import {
  isMappingReadPermissionDenied,
  mappingStatusBannerKind,
} from "./mappingStatusModel";

describe("isMappingReadPermissionDenied", () => {
  it("is true for a 403 from the mappings list endpoint", () => {
    const err = new ApiRequestError({
      status: 403,
      message: "This action requires the tenant.ontology.manage capability",
    });
    expect(isMappingReadPermissionDenied(err)).toBe(true);
  });

  it("is true for the 404 a project-capability denial returns", () => {
    const err = new ApiRequestError({ status: 404, message: "Project not found" });
    expect(isMappingReadPermissionDenied(err)).toBe(true);
  });

  it("is false for other API errors", () => {
    const err = new ApiRequestError({ status: 500, message: "boom" });
    expect(isMappingReadPermissionDenied(err)).toBe(false);
  });

  it("is false for a plain Error or unknown throw", () => {
    expect(isMappingReadPermissionDenied(new Error("network down"))).toBe(
      false,
    );
    expect(isMappingReadPermissionDenied("nope")).toBe(false);
  });
});

describe("mappingStatusBannerKind", () => {
  it("shows the unknown banner when read access was denied, never a false 'no active mapping'", () => {
    // Even with a stale/zeroed activeMappingCount, permission-denied wins:
    // we cannot claim there is no active mapping when we simply couldn't read it.
    expect(mappingStatusBannerKind(true, 0)).toBe("unknown");
    expect(mappingStatusBannerKind(true, 3)).toBe("unknown");
  });

  it("shows none-active only when status is actually known and zero", () => {
    expect(mappingStatusBannerKind(false, 0)).toBe("none-active");
  });

  it("shows active when at least one mapping is active", () => {
    expect(mappingStatusBannerKind(false, 1)).toBe("active");
    expect(mappingStatusBannerKind(false, 4)).toBe("active");
  });
});
