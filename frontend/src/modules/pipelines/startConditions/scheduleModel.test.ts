import { describe, expect, it } from "vitest";
import { sourceText } from "@/lib/i18n";

import {
  normalizeStoredTimezone,
  timezoneOptions,
} from "./scheduleModel";

describe("normalizeStoredTimezone", () => {
  it("heals a legacy US abbreviation to its IANA zone", () => {
    // The exact case from the field: a trigger saved as freeform "CST" back
    // when Timezone was a text box must resolve to a real zone so it saves.
    expect(normalizeStoredTimezone("CST")).toBe("America/Chicago");
    expect(normalizeStoredTimezone("cst")).toBe("America/Chicago");
    expect(normalizeStoredTimezone("EST")).toBe("America/New_York");
    expect(normalizeStoredTimezone("PT")).toBe("America/Los_Angeles");
    expect(normalizeStoredTimezone("GMT")).toBe("UTC");
  });

  it("passes a valid IANA zone through unchanged", () => {
    expect(normalizeStoredTimezone("America/Chicago")).toBe("America/Chicago");
    expect(normalizeStoredTimezone("Europe/Paris")).toBe("Europe/Paris");
  });

  it("defaults empty to UTC and leaves an unknown value for the picker to flag", () => {
    expect(normalizeStoredTimezone("")).toBe("UTC");
    expect(normalizeStoredTimezone("Narnia/Cair_Paravel")).toBe(
      "Narnia/Cair_Paravel",
    );
  });
});

describe("timezoneOptions", () => {
  it("does not append a healed abbreviation - it already resolves to a listed zone", () => {
    const healed = normalizeStoredTimezone("CST");
    const options = timezoneOptions(healed);
    expect(options.some((o) => o.value === "America/Chicago")).toBe(true);
    expect(options.some((o) => o.legacy)).toBe(false);
  });

  it("appends and flags a genuinely invalid stored value", () => {
    const options = timezoneOptions("Narnia/Cair_Paravel");
    const extra = options.find((o) => o.value === "Narnia/Cair_Paravel");
    expect(extra?.legacy).toBe(true);
    expect(extra ? sourceText(extra.label) : "").toContain(
      "not a valid timezone",
    );
  });
});
