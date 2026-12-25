import { describe, expect, it } from "vitest";
import { classifyReferrer, classifyViewport } from "./usePublicGraphTelemetry";

describe("public graph telemetry privacy classes", () => {
  it("reduces referrers to an allowlisted source category", () => {
    expect(classifyReferrer("")).toBe("direct");
    expect(
      classifyReferrer("https://joinlodge.com/datasets/supply-chain"),
    ).toBe("joinlodge");
    expect(classifyReferrer("https://news.joinlodge.com/post")).toBe(
      "joinlodge",
    );
    expect(classifyReferrer("https://lodgelabs.ai/templates/")).toBe(
      "joinlodge",
    );
    expect(classifyReferrer("https://docs.lodgelabs.ai/connect")).toBe(
      "joinlodge",
    );
    expect(classifyReferrer("https://www.reddit.com/r/datasets/123")).toBe(
      "reddit",
    );
    expect(classifyReferrer("https://github.com/company/repo")).toBe("github");
    expect(
      classifyReferrer("https://customer.example/private/supplier-name"),
    ).toBe("other");
    expect(classifyReferrer("not a url")).toBe("other");
  });

  it("stores only coarse viewport classes", () => {
    expect(classifyViewport(375)).toBe("compact");
    expect(classifyViewport(900)).toBe("standard");
    expect(classifyViewport(1440)).toBe("wide");
  });
});
