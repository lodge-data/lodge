import { describe, expect, it } from "vitest";
import { ApiRequestError } from "@/api/client";
import { appIdeSaveFailure, ideSessionExpiryDelay } from "./appIdeModel";

function apiError(status: number, code: string, message: string) {
  return new ApiRequestError({
    status,
    message,
    detail: message,
    rawDetail: { code, message },
  });
}

describe("app IDE session recovery", () => {
  it("computes deterministic session expiry delays", () => {
    expect(ideSessionExpiryDelay("2030-01-01T00:00:10.000Z", Date.parse("2030-01-01T00:00:00.000Z"))).toBe(10_000);
    expect(ideSessionExpiryDelay("2029-12-31T23:59:59.000Z", Date.parse("2030-01-01T00:00:00.000Z"))).toBe(0);
    expect(ideSessionExpiryDelay("invalid", 0)).toBe(0);
  });

  it.each([
    [404, "app_ide_session_missing", "session_missing", true],
    [410, "app_ide_session_expired", "expired", true],
    [409, "app_ide_revision_conflict", "conflict", false],
    [422, "app_ide_workspace_invalid", "invalid_workspace", false],
    [503, "app_ide_runtime_unavailable", "runtime_unavailable", false],
    [504, "app_ide_runtime_timeout", "runtime_unavailable", false],
  ] as const)(
    "maps %s %s to status-specific recovery",
    (status, code, kind, restartSession) => {
      expect(appIdeSaveFailure(apiError(status, code, "Specific failure"))).toEqual({
        kind,
        message: "Specific failure",
        restartSession,
      });
    },
  );
});
