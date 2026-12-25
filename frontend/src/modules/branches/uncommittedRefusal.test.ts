import { describe, expect, it } from "vitest";
import { ApiRequestError } from "@/api/response";
import { uncommittedCount } from "./useBranchReview";

function refusal(status: number, rawDetail: unknown) {
  return new ApiRequestError({ status, message: "refused", rawDetail });
}

describe("uncommittedCount", () => {
  it("reads the count from a merge refused for uncommitted changes", () => {
    const error = refusal(409, {
      code: "uncommitted_changes",
      message: "33,181 change(s) are not committed",
      uncommitted: 33181,
    });

    expect(uncommittedCount(error)).toBe(33181);
  });

  it("ignores every other refusal, so nothing else is retried", () => {
    expect(uncommittedCount(refusal(409, "branch checks failed"))).toBeUndefined();
    expect(
      uncommittedCount(refusal(403, { code: "uncommitted_changes", uncommitted: 3 })),
    ).toBeUndefined();
    expect(uncommittedCount(new Error("network"))).toBeUndefined();
  });
});
