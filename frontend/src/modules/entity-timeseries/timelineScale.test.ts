import { describe, expect, it } from "vitest";

import {
  chooseTimeUnit,
  epochSecondsOf,
  formatAtUnit,
  MAX_TIMELINE_STEPS,
  observedLabelAtUnit,
  timelineScale,
  unitSeconds,
  type TimeUnit,
  calendarTicks,
} from "./timelineScale";

describe("chooseTimeUnit", () => {
  it.each([
    [30, "second"],
    [90, "second"],
    [3_600, "minute"],
    [3 * 86_400, "hour"],
    [120 * 86_400, "day"],
    [30 * 365 * 86_400, "month"],
    [400 * 365 * 86_400, "year"],
  ])("measures a %i second span in %ss", (span, expected) => {
    expect(chooseTimeUnit(span)).toBe(expected);
  });

  it("never returns a unit that would overflow the slider", () => {
    // The property that matters: whatever the span, the chosen unit yields a
    // step count a person can actually drag through.
    for (const span of [1, 45, 7_200, 86_400, 3.15e7, 3.15e9, 3.15e11]) {
      const unit = chooseTimeUnit(span);
      if (unit === "year") continue; // no coarser unit to escalate to
      expect(span / unitSeconds(unit)).toBeLessThanOrEqual(MAX_TIMELINE_STEPS);
    }
  });

  it("treats a degenerate span as the finest unit", () => {
    expect(chooseTimeUnit(0)).toBe("second");
    expect(chooseTimeUnit(Number.NaN)).toBe("second");
    expect(chooseTimeUnit(-5)).toBe("second");
  });
});

describe("timelineScale", () => {
  it("fits the domain to the observed interval", () => {
    const scale = timelineScale(1_000, 1_030);
    expect(scale.unit).toBe("second");
    expect(scale.startEpochSeconds).toBe(1_000);
    expect(scale.endEpochSeconds).toBe(1_030);
    expect(scale.granularity).toBe("raw");
  });

  it("gives a single instant a movable domain", () => {
    // Identical bounds made the old slider disable itself, which is
    // indistinguishable from a broken control.
    const scale = timelineScale(5_000, 5_000);
    expect(scale.endEpochSeconds).toBeGreaterThan(scale.startEpochSeconds);
    expect(scale.startEpochSeconds).toBe(5_000);
  });

  it("orders reversed bounds rather than producing a negative domain", () => {
    const scale = timelineScale(2_000, 1_000);
    expect(scale.startEpochSeconds).toBeLessThan(scale.endEpochSeconds);
  });

  it("maps each unit to the granularity the service buckets by", () => {
    // Beyond ~41 years the monthly step count overflows, so years take over.
    const year = timelineScale(0, 100 * 365 * 86_400);
    expect(year.unit).toBe("year");
    expect(year.granularity).toBe("year");
    const seconds = timelineScale(0, 30);
    expect(seconds.granularity).toBe("raw");
  });
});

describe("observedLabelAtUnit", () => {
  it("reads as current inside one step of the handle", () => {
    expect(observedLabelAtUnit(1_000, 1_000, "second")).toBe("Current");
  });

  it("names the instant it came from when it is further away", () => {
    const label = observedLabelAtUnit(1_000, 9_999, "second");
    expect(label).not.toBe("Current");
    expect(label).not.toBe("");
  });

  it("scales what counts as current to the unit", () => {
    // Half a day apart is "current" on a year timeline and not on a minute one.
    const halfDay = 43_200;
    const units: TimeUnit[] = ["minute", "year"];
    const [minute, year] = units.map((unit) =>
      observedLabelAtUnit(0, halfDay, unit),
    );
    expect(minute).not.toBe("Current");
    expect(year).toBe("Current");
  });
});

describe("epochSecondsOf", () => {
  it("reads an offset-less API timestamp as UTC, not as local time", () => {
    // The timeseries API sends UTC instants with no offset. Parsing these as
    // local slid every observation by the viewer's UTC offset, which is what
    // put the end of a half-hour timeline hours into the future.
    const bare = epochSecondsOf("2026-08-19T23:23:40.646000");
    const explicit = epochSecondsOf("2026-08-19T23:23:40.646000Z");
    expect(bare).toBe(explicit);
  });

  it("respects an explicit offset when one is given", () => {
    expect(epochSecondsOf("2026-08-19T23:23:40+00:00")).toBe(
      epochSecondsOf("2026-08-19T23:23:40Z"),
    );
    expect(epochSecondsOf("2026-08-19T18:23:40-05:00")).toBe(
      epochSecondsOf("2026-08-19T23:23:40Z"),
    );
  });

  it("returns null for what it cannot read", () => {
    expect(epochSecondsOf(null)).toBeNull();
    expect(epochSecondsOf("not-a-date")).toBeNull();
  });
});

describe("formatAtUnit year visibility", () => {
  // A one-second scale span (single-season athletes) renders every label at
  // sub-day units; without the year those labels are ambiguous across decades.
  it("includes the year at every unit", () => {
    const epoch = Date.UTC(2013, 5, 30, 19, 0, 0) / 1000;
    for (const unit of [
      "second",
      "minute",
      "hour",
      "day",
      "month",
      "year",
    ] as const) {
      expect(formatAtUnit(epoch, unit)).toMatch(/2013/);
    }
  });
});

describe("calendarTicks", () => {
  it("stays bounded on a non-finite or very long window", () => {
    expect(
      calendarTicks({ startEpochSeconds: 0, endEpochSeconds: Infinity }, 6)
        .epochs,
    ).toEqual([0]);
    const millennia = calendarTicks(
      { startEpochSeconds: -1e12, endEpochSeconds: 1e12 },
      6,
    ).epochs;
    expect(millennia.length).toBeLessThanOrEqual(13);
  });

  const year = (y: number) => Date.UTC(y, 0, 1) / 1_000;

  it("lands on round years across a long window", () => {
    const view = {
      startEpochSeconds: year(2011) + 86_400 * 300,
      endEpochSeconds: year(2026) + 86_400 * 200,
    };
    const { epochs, unit } = calendarTicks(view, 8);
    expect(unit).toBe("year");
    expect(epochs).toEqual(
      [2012, 2014, 2016, 2018, 2020, 2022, 2024, 2026].map(year),
    );
  });

  it("switches to months when zoomed into one year", () => {
    const view = { startEpochSeconds: year(2020), endEpochSeconds: year(2021) };
    const { epochs, unit } = calendarTicks(view, 6);
    expect(unit).toBe("month");
    expect(epochs.map((e) => new Date(e * 1_000).getUTCMonth())).toEqual([
      0, 3, 6, 9, 0,
    ]);
    expect(epochs.length).toBeLessThanOrEqual(6);
  });

  it("uses seconds for a one-minute window", () => {
    const view = { startEpochSeconds: 1_000, endEpochSeconds: 1_060 };
    const { epochs, unit } = calendarTicks(view, 5);
    expect(unit).toBe("second");
    expect(epochs.every((e) => e % 15 === 0)).toBe(true);
  });

  it("degenerates to a single instant rather than dividing by zero", () => {
    expect(
      calendarTicks({ startEpochSeconds: 7, endEpochSeconds: 7 }, 5).epochs,
    ).toEqual([7]);
  });
});
