import { describe, expect, it } from "vitest";
import { ApiRequestError, extractErrorMessage } from "./response";

describe("error display", () => {
  it("hides server stack paths in API messages while preserving structured data", () => {
    const detail = 'Traceback (most recent call last):\n  File "/app/backend/private.py", line 42';
    const error = new ApiRequestError({ status: 500, message: detail, detail, rawDetail: { code: "failed" } });
    expect(error.message).not.toContain("private.py");
    expect(error.detail).toContain("Something went wrong");
    expect(error.rawDetail).toEqual({ code: "failed" });
    expect(extractErrorMessage(new Error(detail), "fallback")).not.toContain("private.py");
  });

  it("keeps actionable file errors", () => {
    const error = new ApiRequestError({ status: 400, message: "video.mov: The selected Drive folder is unavailable" });
    expect(error.message).toContain("video.mov");
  });
});
