import { describe, expect, it } from "vitest";

import { translateRichMessage } from "./catalog";

describe("translateRichMessage", () => {
  it("keeps typographic quotes as text instead of rendering HTML entities", () => {
    expect(
      translateRichMessage(
        {},
        {},
        "Move “{value0}”",
        "Move “{value0}”",
        { value0: "Bookkeeping" },
        "en",
      ),
    ).toBe("Move “Bookkeeping”");
  });
});
