import { describe, expect, it, vi } from "vitest";

import { revealActiveTab } from "./assetInfoTabScroll";

describe("revealActiveTab", () => {
  it("anchors a replacement panel at the start of its scroll region", () => {
    const scrollIntoView = vi.fn();

    revealActiveTab({ scrollIntoView });

    expect(scrollIntoView).toHaveBeenCalledOnce();
    expect(scrollIntoView).toHaveBeenCalledWith({
      block: "start",
      inline: "nearest",
    });
  });

  it("does nothing before the tab section is mounted", () => {
    expect(() => revealActiveTab(null)).not.toThrow();
  });
});
